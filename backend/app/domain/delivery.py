"""Delivery service: the enforcement point, and the ledger of what already left.

``deliver`` is the only way content leaves through the gateway. It validates
with a full refresh in the same transaction and returns an HMAC receipt. A
delivery sink that demands a valid receipt, and checks it again before acting,
cannot be handed stale work by an agent that skipped the gate. Each delivery
also gets a public receipt (``receipts``), signed with Ed25519 in Wellknown's
task receipt format, that anyone can check without asking REVOKE.

That is also the boundary: a sink that does not demand a receipt is outside
this control. MCP on its own cannot stop an agent from bypassing it; the agent
host and the sink have to enforce it.

Three situations follow a source change:
* not delivered   the gate blocks it;
* delivered       the recipient role gets a notice and acknowledgement is tracked;
* acted upon      an escalation is raised to the clinical review process.
REVOKE cannot undo a clinical action. It can make sure the affected output is
not silently forgotten.
"""
from __future__ import annotations

import base64
import hashlib
import hmac

from sqlalchemy import select

from ..storage.models import Delivery, Notice
from . import changes, receipts, validation
from .context import Ctx, check_id, new_id, now_iso
from .errors import DomainError

CHANNELS = ("synthetic_outbox", "local_export")


def _sign(secret: bytes, delivery_id: str, artifact_id: str, content_sha256: str, delivered_at: str) -> str:
    message = f"{delivery_id}.{artifact_id}.{content_sha256}.{delivered_at}".encode("utf-8")
    digest = hmac.new(secret, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def deliver(ctx: Ctx, artifact_id: str, channel: str = "synthetic_outbox", recipient_role: str = "ward-clinician") -> dict:
    if channel not in CHANNELS:
        raise DomainError("INVALID_INPUT", f"channel must be one of {CHANNELS}.", detail={"field": "channel"})
    check_id(recipient_role, "recipient_role")
    result = validation.validate_artifact(ctx, artifact_id, "deliver", refresh=True)
    if not result["permitted"]:
        # The refusal and anything the refresh discovered are real. Keep them.
        raise DomainError("DELIVERY_DENIED", detail={"validation": result}, persist=True)

    artifact = changes.get_artifact(ctx, artifact_id)
    delivered_at = now_iso()
    delivery_id = new_id("dlv")
    receipt = _sign(ctx.receipt_secret, delivery_id, artifact.artifact_id, artifact.content_sha256, delivered_at)
    row = Delivery(
        delivery_id=delivery_id,
        workspace_id=ctx.ws,
        artifact_id=artifact.artifact_id,
        channel=channel,
        recipient_role=recipient_role,
        content_sha256=artifact.content_sha256,
        receipt=receipt,
        delivered_at=delivered_at,
    )
    ctx.s.add(row)
    if artifact.delivery_state == "NOT_DELIVERED":
        artifact.delivery_state = "DELIVERED"
    ctx.audit("ARTIFACT_DELIVERED", artifact.artifact_id, delivery_id=delivery_id, channel=channel, recipient_role=recipient_role)
    ctx.s.flush()
    return {
        "delivery_id": delivery_id,
        "artifact_id": artifact.artifact_id,
        "revision": artifact.revision,
        "channel": channel,
        "recipient_role": recipient_role,
        "delivered_at": delivered_at,
        "content_sha256": artifact.content_sha256,
        "receipt": receipt,
        "signed_receipt": receipts.for_delivery(ctx.signer, row) if ctx.signer else None,
        "content": artifact.content,
        "validation": result,
        "note": "Synthetic delivery only. Nothing was written to an EHR and no message was sent.",
    }


def get_delivery(ctx: Ctx, delivery_id: str) -> Delivery:
    check_id(delivery_id, "delivery_id")
    row = ctx.s.scalars(select(Delivery).where(Delivery.delivery_id == delivery_id, Delivery.workspace_id == ctx.ws)).first()
    if row is None:
        raise DomainError("CONFLICT", "No such delivery in this workspace.")
    return row


def signed_receipt(ctx: Ctx, delivery_id: str) -> dict:
    """The public receipt for one delivery: the same bytes every time, checkable by anyone."""
    if ctx.signer is None:
        raise DomainError("CONFLICT", "This context cannot sign receipts.")
    return receipts.for_delivery(ctx.signer, get_delivery(ctx, delivery_id))


def check_receipt(ctx: Ctx, delivery_id: str, receipt: str, content_sha256: str | None = None) -> dict:
    """What a sink calls before accepting, and again before acting on, delivered content."""
    delivery = get_delivery(ctx, delivery_id)
    artifact = changes.get_artifact(ctx, delivery.artifact_id)
    expected = _sign(ctx.receipt_secret, delivery.delivery_id, delivery.artifact_id, delivery.content_sha256, delivery.delivered_at)
    signature_ok = hmac.compare_digest(expected, str(receipt or ""))
    content_ok = content_sha256 is None or hmac.compare_digest(delivery.content_sha256, str(content_sha256))
    revoked = artifact.evidence_state != "CURRENT"
    open_notices = ctx.s.scalars(
        select(Notice).where(Notice.delivery_id == delivery.delivery_id, Notice.state == "OPEN").order_by(Notice.seq)
    ).all()
    return {
        "delivery_id": delivery.delivery_id,
        "artifact_id": delivery.artifact_id,
        "signature_valid": signature_ok,
        "content_matches": content_ok,
        "evidence_state_now": artifact.evidence_state,
        "review_state_now": artifact.review_state,
        "revoked": revoked,
        "accept": signature_ok and content_ok and not revoked,
        "open_notice_ids": [n.notice_id for n in open_notices],
        "checked_at": now_iso(),
    }


def record_acted_upon(ctx: Ctx, delivery_id: str, actor: str, note: str | None = None) -> dict:
    """The receiving system reports that someone acted on the delivered content."""
    delivery = get_delivery(ctx, delivery_id)
    artifact = changes.get_artifact(ctx, delivery.artifact_id)
    if delivery.acted_upon_at is None:
        delivery.acted_upon_at = now_iso()
        delivery.acted_by = actor[:64]
        delivery.acted_note = (note or "")[:500] or None
        artifact.delivery_state = "ACTED_UPON"
        ctx.audit("DELIVERY_ACTED_UPON", artifact.artifact_id, delivery_id=delivery.delivery_id)
        # If the evidence already moved, an open recipient notice is no longer enough.
        for notice in ctx.s.scalars(
            select(Notice).where(Notice.delivery_id == delivery.delivery_id, Notice.state == "OPEN", Notice.kind == "RECIPIENT_NOTICE")
            .order_by(Notice.seq)
        ).all():
            notice.kind = "ESCALATION"
            notice.assigned_role = changes.ESCALATION_ROLE
            ctx.audit("ESCALATION_RAISED", artifact.artifact_id, delivery_id=delivery.delivery_id, reason="acted upon after evidence changed")
        ctx.s.flush()
    return {
        "delivery_id": delivery.delivery_id,
        "artifact_id": artifact.artifact_id,
        "delivery_state": artifact.delivery_state,
        "acted_upon_at": delivery.acted_upon_at,
    }


def acknowledge_notice(ctx: Ctx, notice_id: str, actor: str, note: str | None = None) -> dict:
    check_id(notice_id, "notice_id")
    notice = ctx.s.scalars(select(Notice).where(Notice.notice_id == notice_id, Notice.workspace_id == ctx.ws)).first()
    if notice is None:
        raise DomainError("CONFLICT", "No such notice in this workspace.")
    if notice.state == "OPEN":
        notice.state = "ACKNOWLEDGED"
        notice.acknowledged_at = now_iso()
        notice.acknowledged_by = actor[:64]
        notice.note = (note or "")[:500] or None
        ctx.audit("NOTICE_ACKNOWLEDGED", notice.artifact_id, notice_id=notice.notice_id, kind=notice.kind)
        ctx.s.flush()
    return {
        "notice_id": notice.notice_id,
        "kind": notice.kind,
        "state": notice.state,
        "acknowledged_at": notice.acknowledged_at,
        "acknowledged_by": notice.acknowledged_by,
    }
