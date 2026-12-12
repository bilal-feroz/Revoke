"""Review service: human decisions on exact immutable revisions.

Approval is never exposed to agents. It is reached only through the console's
REST API by a session holding the simulated reviewer role.
"""
from __future__ import annotations

from sqlalchemy import select

from ..storage.models import Artifact, EvidenceSnapshot, Impact, QuerySnapshot, Review, SourceEvent
from . import artifacts, changes, evidence, validation
from . import projection as proj
from .context import Ctx, check_id, new_id, now_iso
from .errors import DomainError


def get_or_create_review(ctx: Ctx, artifact: Artifact) -> Review:
    review = ctx.s.scalars(
        select(Review).where(Review.artifact_id == artifact.artifact_id, Review.state == "OPEN").order_by(Review.seq).limit(1)
    ).first()
    if review is None:
        kind = "IMPACT_REVIEW" if artifact.evidence_state in ("STALE", "UNVERIFIED") else "DRAFT_APPROVAL"
        review = Review(
            review_id=new_id("rev"), workspace_id=ctx.ws, artifact_id=artifact.artifact_id, kind=kind,
            assigned_role="clinical-reviewer", state="OPEN", created_at=now_iso(),
        )
        ctx.s.add(review)
        if artifact.review_state == "DRAFT":
            artifact.review_state = "REVIEW_REQUIRED"
        ctx.audit("REVIEW_OPENED", artifact.artifact_id, review_id=review.review_id, kind=kind)
        ctx.s.flush()
    return review


def decide(ctx: Ctx, review_id: str, decision: str, reviewer_id: str, note: str | None = None) -> dict:
    check_id(review_id, "review_id")
    if decision not in ("approve", "reject"):
        raise DomainError("INVALID_INPUT", "decision must be approve or reject.", detail={"field": "decision"})
    review = ctx.s.scalars(select(Review).where(Review.review_id == review_id, Review.workspace_id == ctx.ws)).first()
    if review is None:
        raise DomainError("REVIEW_NOT_FOUND")
    if review.state != "OPEN":
        raise DomainError("CONFLICT", "This review is already closed.", detail={"disposition": review.disposition})
    artifact = changes.get_artifact(ctx, review.artifact_id)

    if decision == "approve":
        # Approval is bound to evidence that is current right now, re-checked against the source.
        result = validation.validate_artifact(ctx, artifact.artifact_id, "review_preview", refresh=True)
        if result["evidence_state"] != "CURRENT":
            raise DomainError(
                "STALE_EVIDENCE_CANNOT_BE_APPROVED",
                detail={"evidence_state": result["evidence_state"], "reason_codes": result["reason_codes"]},
                persist=True,
            )
        artifact.review_state = "APPROVED"
        review.disposition = "APPROVED"
    else:
        artifact.review_state = "REJECTED"
        review.disposition = "REJECTED"
    review.state = "CLOSED"
    review.reviewer_id = reviewer_id[:64]
    review.note = (note or "")[:1000] or None
    review.reviewed_at = now_iso()
    ctx.audit(f"REVIEW_{review.disposition}", artifact.artifact_id, review_id=review.review_id, reviewer_id=review.reviewer_id)
    ctx.s.flush()
    return {
        "review_id": review.review_id,
        "artifact_id": artifact.artifact_id,
        "revision": artifact.revision,
        "disposition": review.disposition,
        "review_state": artifact.review_state,
        "evidence_state": artifact.evidence_state,
        "reviewed_at": review.reviewed_at,
    }


# --------------------------------------------------------------------------- impacts and packets
def impact_view(ctx: Ctx, impact: Impact) -> dict:
    """One impact with the precise source difference that caused it."""
    event = None
    if impact.source_event_id:
        event = ctx.s.scalars(select(SourceEvent).where(SourceEvent.event_id == impact.source_event_id)).first()
    view = {
        "impact_id": impact.impact_id,
        "artifact_id": impact.artifact_id,
        "reason_code": impact.reason_code,
        "source_event_id": impact.source_event_id,
        "old_ref": impact.old_ref,
        "new_ref": impact.new_ref,
        "dependency_path": impact.path,
        "delivery_state_at_impact": impact.delivery_state_at_impact,
        "created_at": impact.created_at,
        "source": None,
        "diff": [],
        "query_change": None,
    }
    if event is not None:
        view["source"] = {
            "resource": f"{event.resource_type}/{event.resource_id}",
            "change_kind": event.change_kind,
            "cause": event.cause,
            "occurred_at": event.occurred_at,
            "ingested_at": event.ingested_at,
            "detection_ms": event.detection_ms,
        }
    if impact.reason_code in ("EVIDENCE_SUPERSEDED", "EVIDENCE_WITHDRAWN") and impact.old_ref:
        old = changes.get_snapshot(ctx, impact.old_ref)
        new = changes.get_snapshot(ctx, impact.new_ref) if impact.new_ref else None
        if old is not None:
            view["diff"] = proj.diff_projections(old.projection, new.projection if new else None)
            view["old_evidence"] = evidence.evidence_handle(ctx, old)
            view["new_evidence"] = evidence.evidence_handle(ctx, new) if new else None
    elif impact.reason_code == "QUERY_RESULT_SET_CHANGED" and impact.old_ref:
        view["query_change"] = query_diff(ctx, impact.old_ref, impact.new_ref)
    return view


def query_diff(ctx: Ctx, old_query_id: str, new_query_id: str | None) -> dict | None:
    old = evidence.query_by_id(ctx, old_query_id)
    new = evidence.query_by_id(ctx, new_query_id) if new_query_id else None
    if old is None:
        return None
    before = {m["resource_id"]: m for m in old.members}
    after = {m["resource_id"]: m for m in (new.members if new else [])}

    def describe(member: dict) -> dict:
        snapshot = changes.get_snapshot(ctx, member["evidence_id"])
        return {
            "resource_id": member["resource_id"],
            "evidence_id": member["evidence_id"],
            "fields": proj.summarize(snapshot.projection) if snapshot else {},
        }

    return {
        "resource_type": old.resource_type,
        "params": old.params,
        "old_query_id": old.query_id,
        "new_query_id": new.query_id if new else None,
        "old_count": len(before),
        "new_count": len(after),
        "added": [describe(after[k]) for k in sorted(set(after) - set(before))],
        "removed": [describe(before[k]) for k in sorted(set(before) - set(after))],
        "modified": [
            describe(after[k]) for k in sorted(set(before) & set(after))
            if before[k]["projection_sha256"] != after[k]["projection_sha256"]
        ],
    }


def get_impacts(ctx: Ctx, *, source_event_id: str | None = None, artifact_id: str | None = None) -> dict:
    if bool(source_event_id) == bool(artifact_id):
        raise DomainError("INVALID_INPUT", "Provide exactly one of source_event_id or artifact_id.")
    stmt = select(Impact).where(Impact.workspace_id == ctx.ws).order_by(Impact.id)
    if source_event_id:
        check_id(source_event_id, "source_event_id")
        stmt = stmt.where(Impact.source_event_id == source_event_id)
    else:
        check_id(artifact_id, "artifact_id")
        if changes.get_artifact(ctx, artifact_id) is None:
            raise DomainError("ARTIFACT_NOT_FOUND")
        stmt = stmt.where(Impact.artifact_id == artifact_id)
    impacts = ctx.s.scalars(stmt).all()
    views = []
    for impact in impacts:
        view = impact_view(ctx, impact)
        artifact = changes.get_artifact(ctx, impact.artifact_id)
        view["artifact"] = artifacts.artifact_summary(ctx, artifact) if artifact else None
        views.append(view)
    return {
        "impacts": views,
        "affected_artifact_ids": list(dict.fromkeys(i.artifact_id for i in impacts)),
        "coverage": "Only artifacts registered with this gateway are known. Outputs produced outside it are not listed.",
    }


def review_packet(ctx: Ctx, artifact_id: str) -> dict:
    """Everything a reviewer needs for one artifact. Creates the local review record if absent.

    Local only: nothing is written to an EHR, nothing is ordered, nobody is notified.
    """
    check_id(artifact_id, "artifact_id")
    artifact = changes.get_artifact(ctx, artifact_id)
    if artifact is None:
        raise DomainError("ARTIFACT_NOT_FOUND")
    review = None
    if artifact.evidence_state != "SUPERSEDED" and artifact.review_state != "APPROVED":
        review = get_or_create_review(ctx, artifact)
    if review is None:
        review = ctx.s.scalars(
            select(Review).where(Review.artifact_id == artifact.artifact_id).order_by(Review.seq.desc()).limit(1)
        ).first()

    impacts = ctx.s.scalars(select(Impact).where(Impact.artifact_id == artifact.artifact_id).order_by(Impact.id)).all()
    deps = artifacts.dependencies_of(ctx, artifact.artifact_id)
    evidence_refs, query_refs, upstream_refs = [], [], []
    for dep in deps:
        if dep.dependency_type == "EVIDENCE":
            snapshot = changes.get_snapshot(ctx, dep.evidence_id)
            if snapshot:
                evidence_refs.append({**evidence.evidence_handle(ctx, snapshot), "origin": dep.origin})
        elif dep.dependency_type == "QUERY":
            query = evidence.query_by_id(ctx, dep.query_id)
            if query:
                query_refs.append(query_view(query))
        else:
            parent = changes.get_artifact(ctx, dep.upstream_artifact_id)
            if parent:
                upstream_refs.append(artifacts.artifact_summary(ctx, parent))

    replacement = ctx.s.scalars(
        select(Artifact).where(Artifact.workspace_id == ctx.ws, Artifact.supersedes_artifact_id == artifact.artifact_id)
        .order_by(Artifact.seq).limit(1)
    ).first()
    state, reasons = artifacts.stored_state(ctx, artifact)
    return {
        "artifact": {
            **artifacts.artifact_summary(ctx, artifact),
            "agent_id": artifact.agent_id,
            "generator": artifact.generator,
            "patient_id": artifact.patient_id,
            "encounter_id": artifact.encounter_id,
            "content": artifact.content,
            "content_label": "CURRENT_DRAFT" if state == "CURRENT" else f"{state}_HISTORICAL_CONTENT",
        },
        "review": review_view(review) if review else None,
        "reason_codes": reasons,
        "impacts": [impact_view(ctx, i) for i in impacts],
        "evidence": evidence_refs,
        "queries": query_refs,
        "upstream_artifacts": upstream_refs,
        "replacement": artifacts.artifact_summary(ctx, replacement) if replacement else None,
        "can_approve": state == "CURRENT" and review is not None and review.state == "OPEN",
        "approve_blocked_reason": None if state == "CURRENT" else (
            "Evidence is not current. Approval cannot make stale evidence current; regenerate and review the new revision."
        ),
        "side_effects": "None. This packet is a local record; no EHR write, order or notification occurs.",
    }


def review_view(review: Review) -> dict:
    return {
        "review_id": review.review_id,
        "artifact_id": review.artifact_id,
        "kind": review.kind,
        "assigned_role": review.assigned_role,
        "state": review.state,
        "disposition": review.disposition,
        "reviewer_id": review.reviewer_id,
        "note": review.note,
        "created_at": review.created_at,
        "reviewed_at": review.reviewed_at,
    }


def query_view(query: QuerySnapshot) -> dict:
    return {
        "query_id": query.query_id,
        "resource_type": query.resource_type,
        "params": query.params,
        "patient_id": query.patient_id,
        "encounter_id": query.encounter_id,
        "result_count": len(query.members),
        "members": query.members,
        "result_set_hash": query.result_sha256,
        "status": query.status,
        "fetched_at": query.fetched_at,
        "last_checked_at": query.last_checked_at,
    }


def snapshot_view(ctx: Ctx, snapshot: EvidenceSnapshot, *, include_projection: bool = False) -> dict:
    view = evidence.evidence_handle(ctx, snapshot)
    if include_projection:
        view["projection"] = snapshot.projection
    return view
