"""REST API for the control console.

It is a doorway into the same domain services the MCP server uses; it holds no
rules of its own. Reads are open. Anything that changes state needs a console
session, and review decisions need that session to hold the simulated reviewer
role. Human approval lives here and nowhere else: there is no MCP tool for it.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..adapters.oracle import ORACLE_OPEN_ROOT, check_oracle_sandbox
from ..agents.driver import run_agent
from ..agents.roles import ROLES, role_catalog
from ..config import Settings
from ..domain import artifacts, changes, delivery, evidence, receipts, reviews, scenario, validation
from ..domain import projection as proj
from ..domain.context import now_iso
from ..domain.errors import DomainError
from ..domain.gateway import Gateway
from ..mcp.server import TOOL_NAMES
from ..storage.models import Artifact, AuditEvent, BenchmarkRun, IntegrationCheck, Review

WS = scenario.DEMO_WORKSPACE
REVIEWER_ID = "dr-r-example"

_STATUS = {
    "WORKSPACE_NOT_FOUND": 404, "ARTIFACT_NOT_FOUND": 404, "RESOURCE_NOT_FOUND": 404, "REVIEW_NOT_FOUND": 404,
    "RUN_NOT_FOUND": 404, "INVALID_INPUT": 422, "UNSUPPORTED_RESOURCE": 422, "NOT_AUTHORIZED": 401,
    "RATE_LIMITED": 429, "SOURCE_UNAVAILABLE": 503, "DELIVERY_DENIED": 409, "CONFLICT": 409, "RUN_CLOSED": 409,
    "STALE_EVIDENCE_CANNOT_BE_APPROVED": 409, "CYCLE": 409,
}


def error_response(exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=_STATUS.get(exc.code, 400), content={"ok": False, "error": exc.to_dict()})


@dataclass
class RateLimiter:
    """Sliding-window limiter for calls that cost something (agent runs, outbound checks)."""

    limit: int
    window_seconds: float
    stamps: list[float] = field(default_factory=list)

    def take(self) -> None:
        now = time.monotonic()
        self.stamps = [s for s in self.stamps if now - s < self.window_seconds]
        if len(self.stamps) >= self.limit:
            raise DomainError("RATE_LIMITED", detail={"limit": self.limit, "window_seconds": self.window_seconds})
        self.stamps.append(now)


SESSION_TTL_SECONDS = 24 * 3600
STREAM_SECONDS_WHEN_HOSTED = 50


class SessionTokens:
    """Console sessions as signed tokens.

    Nothing is kept in memory, so any instance holding the same secret can check a token. The role is part
    of the token: taking the reviewer role returns a new token instead of changing the old one.
    """

    def __init__(self, secret: bytes):
        self._key = hmac.new(secret, b"revoke console session v1", hashlib.sha256).digest()

    def _sign(self, body: str) -> str:
        digest = hmac.new(self._key, body.encode("ascii", "replace"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def issue(self, role: str) -> str:
        claims = {"role": role, "iat": int(time.time()), "nonce": secrets.token_urlsafe(9)}
        body = base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
        return f"{body}.{self._sign(body)}"

    def read(self, token: str) -> dict | None:
        body, _, signature = token.partition(".")
        if not body or not signature or len(token) > 400:
            return None
        if not hmac.compare_digest(signature.encode("utf-8"), self._sign(body).encode("ascii")):
            return None
        try:
            claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            fresh = time.time() - float(claims["iat"]) <= SESSION_TTL_SECONDS
        except (ValueError, KeyError, TypeError, binascii.Error):
            return None
        return claims if fresh and claims.get("role") in ("operator", "reviewer") else None


@dataclass
class AppState:
    gw: Gateway
    settings: Settings
    # Returns an MCP server for the demo agents to reach in-process. None means "use the HTTP endpoint".
    agent_server: Callable[[], Any] | None = None
    instance_id: str = field(default_factory=lambda: secrets.token_hex(4))
    started_at: str = field(default_factory=now_iso)
    agent_limiter: RateLimiter = field(default_factory=lambda: RateLimiter(40, 60))
    outbound_limiter: RateLimiter = field(default_factory=lambda: RateLimiter(6, 60))
    benchmark_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class SessionBody(BaseModel):
    demo_token: str | None = Field(default=None, max_length=200)


class RunAgentBody(BaseModel):
    role: str = Field(max_length=64)
    mode: Literal["fixture", "llm"] = "fixture"


class ModeBody(BaseModel):
    mode: Literal["fixture", "llm"] = "fixture"


class EventBody(BaseModel):
    notify: bool = True


class FaultBody(BaseModel):
    enabled: bool


class ValidateBody(BaseModel):
    requested_use: Literal["review_preview", "export", "deliver"] = "export"
    refresh: bool = True


class DeliverBody(BaseModel):
    channel: Literal["synthetic_outbox", "local_export"] = "synthetic_outbox"
    recipient_role: str = Field(default="ward-clinician", max_length=64)


class DecisionBody(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=1000)


class NoteBody(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class ReceiptBody(BaseModel):
    delivery_id: str = Field(max_length=64)
    receipt: str = Field(max_length=120)
    content_sha256: str | None = Field(default=None, max_length=64)


class SignedReceiptBody(BaseModel):
    body: dict
    providerSignature: str = Field(max_length=200)  # noqa: N815 - Wellknown's field name


class NotificationBody(BaseModel):
    notification_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(min_length=1, max_length=64)
    resource_id: str = Field(min_length=1, max_length=64)
    version_hint: str | None = Field(default=None, max_length=64)
    emitted_at: str | None = Field(default=None, max_length=40)


class BenchmarkBody(BaseModel):
    runner: Literal["local", "sandcovery"] = "local"


def build_wellknown_router(gw: Gateway, settings: Settings) -> APIRouter:
    """Files other services fetch from this origin. Registered before the console's catch-all route."""
    router = APIRouter(include_in_schema=False)

    @router.get(receipts.KEYS_PATH)
    async def receipt_keys() -> JSONResponse:
        return JSONResponse(gw.signer.keys_document(), headers={"access-control-allow-origin": "*", "cache-control": "public, max-age=300"})

    @router.get("/.well-known/wellknown-verify.txt")
    async def wellknown_verify() -> PlainTextResponse:
        if not settings.wellknown_verify:
            return PlainTextResponse("Not found.\n", status_code=404)
        return PlainTextResponse(settings.wellknown_verify + "\n")

    def origin(request: Request) -> str:
        if not settings.hosted:
            return f"http://{settings.host}:{settings.port}"
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        scheme = (request.headers.get("x-forwarded-proto") or "https").split(",")[0].strip()
        return f"{scheme}://{host}"

    open_json = {"access-control-allow-origin": "*", "cache-control": "public, max-age=300"}

    @router.get("/mcp/server.json")
    async def mcp_server_card(request: Request) -> JSONResponse:
        """An MCP server card (the MCP registry's server.json shape) for crawlers and registries."""
        base = origin(request)
        return JSONResponse({
            "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
            "name": "io.github.bilal-feroz/revoke",
            "description": "Evidence integrity gateway for clinical AI agents: refuses delivery when a draft's source records change. Synthetic data only.",
            "version": "0.1.0",
            "websiteUrl": base,
            "repository": {"url": "https://github.com/bilal-feroz/Revoke", "source": "github"},
            "remotes": [{"type": "streamable-http", "url": f"{base}/mcp"}],
            "tools": list(TOOL_NAMES),
            "_meta": {"io.github.bilal-feroz/revoke": {
                "wellknownRecord": settings.wellknown_record_url,
                "receiptKeys": f"{base}{receipts.KEYS_PATH}",
                "ard": f"{base}/.well-known/ard.json",
            }},
        }, headers=open_json)

    def catalog(request: Request) -> JSONResponse:
        base = origin(request)
        host = base.split("://", 1)[-1]
        return JSONResponse({
            "specVersion": "0.91",
            "host": {"displayName": "REVOKE", "identifier": host, "documentationUrl": "https://github.com/bilal-feroz/Revoke"},
            "entries": [{
                "identifier": f"urn:air:{host}:server:revoke",
                "displayName": "REVOKE",
                "type": "application/mcp-server-card+json",
                "url": f"{base}/mcp/server.json",
                "description": ("Remote MCP server (Streamable HTTP) between clinical AI agents and the records they read. "
                                "Records what each draft rests on, refuses delivery when a source changes, and needs a "
                                "person to approve each revision. Synthetic data only."),
                "tags": ["healthcare", "evidence", "provenance", "human-in-the-loop", "mcp"],
                "capabilities": ["read_evidence", "register_artifact", "validate_artifact", "request_delivery", "get_impacts"],
                "representativeQueries": [
                    "stop an agent's clinical draft from going out after a lab result is corrected",
                    "which drafts relied on this allergy record",
                ],
                "version": "0.1.0",
                "metadata": {"wellknownRecord": settings.wellknown_record_url, "receiptKeys": f"{base}{receipts.KEYS_PATH}",
                             "pricing": "free", "data": "synthetic only"},
            }],
        }, headers=open_json)

    @router.get("/.well-known/ard.json")
    async def ard(request: Request) -> JSONResponse:
        return catalog(request)

    @router.get("/.well-known/ai-catalog.json")
    async def ai_catalog(request: Request) -> JSONResponse:
        return catalog(request)

    @router.get("/robots.txt")
    async def robots(request: Request) -> PlainTextResponse:
        return PlainTextResponse(f"User-agent: *\nAllow: /\nAgentmap: {origin(request)}/.well-known/ard.json\n")

    return router


def build_router(state: AppState) -> APIRouter:
    gw, settings = state.gw, state.settings
    router = APIRouter(prefix="/api")

    # ------------------------------------------------------------------ sessions
    tokens = SessionTokens(settings.receipt_secret)

    def session_of(request: Request) -> dict:
        claims = tokens.read(request.headers.get("x-revoke-session", ""))
        if claims is None:
            raise DomainError("NOT_AUTHORIZED", "A console session is required for this action.")
        return {"reviewer": claims["role"] == "reviewer"}

    def store_id() -> str:
        """Names the store this answer came from. It changes only when the workspace could be a different one."""
        return "shared" if gw.shared_store else state.instance_id

    def agent_target() -> Any:
        return state.agent_server() if state.agent_server else settings.mcp_url

    def public_mcp_url(request: Request) -> str:
        if not settings.hosted:
            return settings.mcp_url
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        scheme = (request.headers.get("x-forwarded-proto") or "https").split(",")[0].strip()
        return f"{scheme}://{host}/mcp"

    def reviewer_of(request: Request) -> dict:
        session = session_of(request)
        if not session.get("reviewer"):
            raise DomainError("NOT_AUTHORIZED", "Only the simulated reviewer role can record a review decision.")
        return session

    @router.post("/session")
    async def create_session(body: SessionBody) -> dict:
        if settings.demo_token and not secrets.compare_digest(body.demo_token or "", settings.demo_token):
            raise DomainError("NOT_AUTHORIZED", "This demo instance needs an access token.")
        return {"token": tokens.issue("operator"), "role": "operator"}

    @router.post("/session/reviewer")
    async def assume_reviewer(_: dict = Depends(session_of)) -> dict:
        """Returns a new token that carries the reviewer role. The caller's old token stays an operator."""
        return {"token": tokens.issue("reviewer"), "role": "reviewer", "reviewer_id": REVIEWER_ID,
                "note": "Simulated clinician reviewer for the synthetic demo. Not a real identity."}

    # ------------------------------------------------------------------ health and runtime
    @router.get("/health")
    async def health() -> dict:
        from importlib.metadata import version

        return {"ok": True, "service": "revoke", "version": "0.1.0", "time": now_iso(),
                "mcp_sdk": version("mcp"), "source_mode": "synthetic"}

    @router.get("/runtime")
    async def runtime(request: Request) -> dict:
        from ..benchmarks import sandcovery

        hosted = settings.hosted
        return {
            "workspace_id": WS,
            "mcp": {"transport": "streamable-http", "url": public_mcp_url(request), "tools": list(TOOL_NAMES),
                    "stdio_command": "python -m app.mcp.stdio", "sessions": "stateless" if hosted else "stateful"},
            "hosting": {
                "mode": "serverless" if hosted else "local",
                "instance": state.instance_id,
                "started_at": state.started_at,
                "agent_transport": "in-process" if state.agent_server else "streamable-http",
                "storage": ("Postgres, shared by every server instance" if gw.shared_store
                            else "SQLite in the instance's temporary directory" if hosted else "SQLite file"),
                "shared_store": gw.shared_store,
                "note": (None if not hosted
                         else "Hosted demo. Everyone with the link works in the same synthetic workspace, so someone else "
                              "may change or reset it while you watch." if gw.shared_store
                         else "Hosted demo with no shared database. Each server instance keeps its own workspace, so what you "
                              "see can change or start again when the host sends you to another instance."),
            },
            "agent": {"llm_configured": settings.llm_configured, "llm_model": settings.llm_model,
                      "fixture_runner": True, "roles": role_catalog()},
            "access": {"demo_token_required": bool(settings.demo_token)},
            "oracle": {"service_root": ORACLE_OPEN_ROOT, "mode": "read-only public sandbox"},
            "sandcovery": sandcovery.status(settings),
            "receipts": {"format": receipts.FORMAT, "key_id": gw.signer.key_id, "public_key": gw.signer.public_key,
                         "keys_url": receipts.KEYS_PATH, "wellknown_verify_url": receipts.WELLKNOWN_VERIFY_URL},
            "wellknown": {"agent_id": settings.wellknown_agent_id, "record_url": settings.wellknown_record_url,
                          "api": f"https://wellknown.network/api/v1/agents/{settings.wellknown_agent_id}"},
            "catalog": scenario.catalog(gw),
        }

    # ------------------------------------------------------------------ demo workspace
    @router.get("/demo/state")
    async def demo_state() -> dict:
        with gw.ctx(WS, "console") as ctx:
            view = scenario.state_view(ctx)
        view["instance"] = store_id()
        return view

    @router.post("/demo/reset")
    async def demo_reset(_: dict = Depends(session_of)) -> dict:
        return scenario.reset_workspace(gw, WS)

    def _upstream_for(role_key: str) -> str | None:
        """Latest revision with current evidence of the draft this role builds on, if any."""
        builds_on = ROLES[role_key].builds_on
        if not builds_on:
            return None
        with gw.ctx(WS, "console") as ctx:
            row = ctx.s.scalars(
                select(Artifact)
                .where(Artifact.workspace_id == WS, Artifact.artifact_type == ROLES[builds_on].artifact_type,
                       Artifact.evidence_state == "CURRENT")
                .order_by(Artifact.seq.desc()).limit(1)
            ).first()
            return row.artifact_id if row else None

    @router.post("/demo/run-agent")
    async def demo_run_agent(body: RunAgentBody, _: dict = Depends(session_of)) -> dict:
        if body.role not in ROLES:
            raise DomainError("INVALID_INPUT", "Unknown role.", detail={"allowed": sorted(ROLES)})
        if body.mode == "llm" and not settings.llm_configured:
            raise DomainError("INVALID_INPUT", "No Claude API credentials are configured on the server. "
                                               "Use the fixture runner, or set ANTHROPIC_API_KEY and restart.")
        state.agent_limiter.take()
        return await run_agent(
            settings, agent_target(), body.role, mode=body.mode, workspace_id=WS,
            patient_id=scenario.DEMO_PATIENT, encounter_id=scenario.DEMO_ENCOUNTER,
            upstream_artifact_id=_upstream_for(body.role),
        )

    @router.post("/demo/events/{event_key}")
    async def demo_event(event_key: str, body: EventBody | None = None, _: dict = Depends(session_of)) -> dict:
        return scenario.apply_source_event(gw, WS, event_key, notify=(body.notify if body else True))

    @router.post("/demo/faults/{fault_key}")
    async def demo_fault(fault_key: str, body: FaultBody, _: dict = Depends(session_of)) -> dict:
        return scenario.set_fault(gw, WS, fault_key, body.enabled)

    @router.post("/demo/sweep")
    async def demo_sweep(_: dict = Depends(session_of)) -> dict:
        with gw.ctx(WS, "polling-sweep") as ctx:
            return changes.sweep(ctx)

    @router.post("/ingest/notifications")
    async def ingest(body: NotificationBody, _: dict = Depends(session_of)) -> dict:
        """Where hospital event infrastructure (an interface engine, a FHIR Subscription
        channel, a message bus consumer) would post change notifications."""
        with gw.ctx(WS, "hospital-event-feed") as ctx:
            return changes.ingest_notification(ctx, body.model_dump())

    # ------------------------------------------------------------------ evidence
    @router.get("/evidence/{evidence_id}")
    async def get_evidence(evidence_id: str) -> dict:
        with gw.ctx(WS, "console") as ctx:
            snapshot = changes.get_snapshot(ctx, evidence_id)
            if snapshot is None:
                raise DomainError("RESOURCE_NOT_FOUND", "No such evidence snapshot.")
            return reviews.snapshot_view(ctx, snapshot, include_projection=True)

    @router.get("/evidence/{evidence_id}/diff")
    async def evidence_diff(evidence_id: str, against: str | None = None) -> dict:
        with gw.ctx(WS, "console") as ctx:
            old = changes.get_snapshot(ctx, evidence_id)
            if old is None:
                raise DomainError("RESOURCE_NOT_FOUND", "No such evidence snapshot.")
            if against:
                new = changes.get_snapshot(ctx, against)
            else:
                head = changes.get_head(ctx, old.resource_type, old.resource_id)
                new = changes.get_snapshot(ctx, head.current_evidence_id) if head else None
            if new is None:
                raise DomainError("RESOURCE_NOT_FOUND", "No snapshot to compare against.")
            return {
                "old": reviews.snapshot_view(ctx, old),
                "new": reviews.snapshot_view(ctx, new),
                "identical": old.projection_sha256 == new.projection_sha256,
                "diff": proj.diff_projections(old.projection, new.projection),
            }

    # ------------------------------------------------------------------ artifacts
    def _artifact_or_404(ctx, artifact_id: str) -> Artifact:  # noqa: ANN001
        artifact = changes.get_artifact(ctx, artifact_id)
        if artifact is None:
            raise DomainError("ARTIFACT_NOT_FOUND")
        return artifact

    @router.get("/artifacts/{artifact_id}")
    async def get_artifact(artifact_id: str) -> dict:
        with gw.ctx(WS, "console") as ctx:
            return scenario._artifact_view(ctx, _artifact_or_404(ctx, artifact_id))

    @router.get("/artifacts/{artifact_id}/graph")
    async def artifact_graph(artifact_id: str) -> dict:
        with gw.ctx(WS, "console") as ctx:
            artifact = _artifact_or_404(ctx, artifact_id)
            deps = artifacts.closure(ctx, artifact)
            evidence_ids = list(dict.fromkeys(e for _o, e in deps["evidence"]))
            return {
                "artifact_id": artifact.artifact_id,
                "direct": artifacts.artifact_summary(ctx, artifact)["dependencies"],
                "closure": {
                    "evidence": [{"owner": o, "evidence_id": e} for o, e in deps["evidence"]],
                    "queries": [{"owner": o, "query_id": q} for o, q in deps["queries"]],
                    "upstream_artifacts": [a.artifact_id for a in deps["upstream"]],
                },
                "sources": artifacts.source_refs_for(ctx, evidence_ids),
            }

    @router.post("/artifacts/{artifact_id}/validate")
    async def validate(artifact_id: str, body: ValidateBody, _: dict = Depends(session_of)) -> dict:
        with gw.ctx(WS, "console-operator") as ctx:
            return validation.validate_artifact(ctx, artifact_id, body.requested_use, refresh=body.refresh)

    @router.post("/artifacts/{artifact_id}/deliver")
    async def deliver(artifact_id: str, body: DeliverBody, _: dict = Depends(session_of)) -> dict:
        with gw.ctx(WS, "console-operator") as ctx:
            return delivery.deliver(ctx, artifact_id, body.channel, body.recipient_role)

    @router.post("/artifacts/{artifact_id}/review-packet")
    async def review_packet(artifact_id: str, _: dict = Depends(session_of)) -> dict:
        with gw.ctx(WS, "console-operator") as ctx:
            return reviews.review_packet(ctx, artifact_id)

    @router.post("/artifacts/{artifact_id}/regenerate")
    async def regenerate(artifact_id: str, body: ModeBody, _: dict = Depends(session_of)) -> dict:
        """Runs the real agent again. It must read fresh evidence and register a replacement itself."""
        with gw.ctx(WS, "console") as ctx:
            artifact = _artifact_or_404(ctx, artifact_id)
            role_key = next((k for k, r in ROLES.items() if r.artifact_type == artifact.artifact_type), None)
            patient_id, encounter_id = artifact.patient_id, artifact.encounter_id
        if role_key is None:
            raise DomainError("INVALID_INPUT", "No demo role produces this artifact type, so it cannot be regenerated here.")
        if body.mode == "llm" and not settings.llm_configured:
            raise DomainError("INVALID_INPUT", "No Claude API credentials are configured on the server.")
        state.agent_limiter.take()
        return await run_agent(
            settings, agent_target(), role_key, mode=body.mode, workspace_id=WS, patient_id=patient_id,
            encounter_id=encounter_id, upstream_artifact_id=_upstream_for(role_key), prior_artifact_id=artifact_id,
        )

    @router.get("/impacts")
    async def impacts(artifact_id: str | None = None, source_event_id: str | None = None) -> dict:
        with gw.ctx(WS, "console") as ctx:
            return reviews.get_impacts(ctx, source_event_id=source_event_id, artifact_id=artifact_id)

    # ------------------------------------------------------------------ reviews
    @router.get("/reviews")
    async def list_reviews() -> dict:
        with gw.ctx(WS, "console") as ctx:
            rows = ctx.s.scalars(select(Review).where(Review.workspace_id == WS).order_by(Review.seq.desc())).all()
            return {"reviews": [reviews.review_view(r) for r in rows]}

    @router.post("/reviews/{review_id}/decision")
    async def decide(review_id: str, body: DecisionBody, _: dict = Depends(reviewer_of)) -> dict:
        with gw.ctx(WS, f"reviewer:{REVIEWER_ID}") as ctx:
            return reviews.decide(ctx, review_id, body.decision, REVIEWER_ID, body.note)

    # ------------------------------------------------------------------ delivery follow-up
    @router.post("/deliveries/{delivery_id}/acted-upon")
    async def acted_upon(delivery_id: str, body: NoteBody, _: dict = Depends(session_of)) -> dict:
        with gw.ctx(WS, "receiving-system") as ctx:
            return delivery.record_acted_upon(ctx, delivery_id, "receiving-system", body.note)

    @router.post("/notices/{notice_id}/acknowledge")
    async def acknowledge(notice_id: str, body: NoteBody, _: dict = Depends(reviewer_of)) -> dict:
        with gw.ctx(WS, f"reviewer:{REVIEWER_ID}") as ctx:
            return delivery.acknowledge_notice(ctx, notice_id, REVIEWER_ID, body.note)

    @router.get("/deliveries/{delivery_id}/signed-receipt")
    async def signed_receipt(delivery_id: str) -> dict:
        """The public receipt for a delivery, in Wellknown's signed task receipt format."""
        with gw.ctx(WS, "receipt-reader") as ctx:
            return delivery.signed_receipt(ctx, delivery_id)

    @router.post("/receipts/verify")
    async def verify_receipt(body: SignedReceiptBody) -> dict:
        """Stateless: does this signature match this body under REVOKE's current public key?"""
        return {
            "hash": receipts.body_hash(body.body),
            "signature_valid": gw.signer.verify(body.body, body.providerSignature),
            "key_id": gw.signer.key_id,
            "provider_matches": (body.body.get("provider") or {}).get("agentId") == gw.signer.agent_id,
        }

    @router.post("/gate/check-receipt")
    async def check_receipt(body: ReceiptBody) -> dict:
        """What a delivery sink calls before accepting content, and again before acting on it."""
        with gw.ctx(WS, "delivery-sink") as ctx:
            return delivery.check_receipt(ctx, body.delivery_id, body.receipt, body.content_sha256)

    # ------------------------------------------------------------------ event log
    def _events_after(after: int, limit: int = 200) -> list[dict]:
        session = gw.Session()
        try:
            rows = session.scalars(
                select(AuditEvent).where(AuditEvent.workspace_id == WS, AuditEvent.id > after).order_by(AuditEvent.id).limit(limit)
            ).all()
            return [
                {"id": r.id, "trace_id": r.trace_id, "event_type": r.event_type, "object_ref": r.object_ref,
                 "actor_id": r.actor_id, "timestamp": r.timestamp, "meta": r.meta}
                for r in rows
            ]
        finally:
            session.rollback()
            session.close()

    def _last_event_id() -> int:
        session = gw.Session()
        try:
            return int(session.scalar(select(func.max(AuditEvent.id)).where(AuditEvent.workspace_id == WS)) or 0)
        finally:
            session.rollback()
            session.close()

    @router.get("/events")
    async def events(after: int = 0) -> dict:
        return {"events": _events_after(max(after, 0)), "last_id": _last_event_id(), "instance": store_id()}

    @router.get("/events/stream")
    async def events_stream(request: Request) -> StreamingResponse:
        """Server-sent events. Each message is the id of the newest persisted event."""

        async def stream():
            last = -1
            idle = 0.0
            # A serverless host bills for every second a stream stays open, so it ends early there; the console polls instead.
            deadline = time.monotonic() + STREAM_SECONDS_WHEN_HOSTED if settings.hosted else None
            while not await request.is_disconnected() and (deadline is None or time.monotonic() < deadline):
                current = _last_event_id()
                if current != last:
                    last = current
                    idle = 0.0
                    yield f"data: {json.dumps({'last_id': current})}\n\n"
                elif idle >= 15:
                    idle = 0.0
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.6)
                idle += 0.6

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ------------------------------------------------------------------ integrations
    def _latest_check(kind: str) -> dict | None:
        session = gw.Session()
        try:
            row = session.scalars(
                select(IntegrationCheck).where(IntegrationCheck.kind == kind).order_by(IntegrationCheck.id.desc()).limit(1)
            ).first()
            return {"ok": row.ok, "checked_at": row.checked_at, "detail": row.detail} if row else None
        finally:
            session.rollback()
            session.close()

    @router.get("/integrations")
    async def integrations() -> dict:
        from ..benchmarks import sandcovery

        return {"oracle": {"service_root": ORACLE_OPEN_ROOT, "last_check": _latest_check("oracle")},
                "sandcovery": sandcovery.status(settings)}

    @router.post("/integrations/oracle/check")
    async def oracle_check(_: dict = Depends(session_of)) -> dict:
        state.outbound_limiter.take()
        report = await check_oracle_sandbox()
        checked_at = now_iso()
        session = gw.Session()
        try:
            session.add(IntegrationCheck(kind="oracle", ok=report["ok"], checked_at=checked_at, detail=report))
            session.commit()
        finally:
            session.close()
        return {**report, "checked_at": checked_at}

    # ------------------------------------------------------------------ benchmarks
    def _benchmark_view(row: BenchmarkRun, *, full: bool) -> dict:
        view = {"run_id": row.run_id, "runner": row.runner, "status": row.status, "started_at": row.started_at,
                "finished_at": row.finished_at, "error": row.error}
        if full:
            view["results"] = row.results
        else:
            view["summary"] = (row.results or {}).get("summary")
        return view

    @router.get("/benchmarks")
    async def list_benchmarks() -> dict:
        session = gw.Session()
        try:
            rows = session.scalars(select(BenchmarkRun).order_by(BenchmarkRun.started_at.desc()).limit(20)).all()
            return {"runs": [_benchmark_view(r, full=False) for r in rows]}
        finally:
            session.rollback()
            session.close()

    @router.get("/benchmarks/{run_id}")
    async def get_benchmark(run_id: str) -> dict:
        session = gw.Session()
        try:
            row = session.get(BenchmarkRun, run_id)
            if row is None:
                raise DomainError("RESOURCE_NOT_FOUND", "No such benchmark run.")
            return _benchmark_view(row, full=True)
        finally:
            session.rollback()
            session.close()

    @router.post("/benchmarks/run")
    async def run_benchmark(body: BenchmarkBody, _: dict = Depends(session_of)) -> dict:
        from ..benchmarks import runner, sandcovery

        if state.benchmark_lock.locked():
            raise DomainError("CONFLICT", "A benchmark run is already in progress.")
        async with state.benchmark_lock:
            state.outbound_limiter.take()
            run_id = f"bench_{secrets.token_hex(6)}"
            started = now_iso()
            session = gw.Session()
            session.add(BenchmarkRun(run_id=run_id, runner=body.runner, status="RUNNING", started_at=started, results={}))
            session.commit()
            session.close()
            error, results = None, {}
            try:
                if body.runner == "sandcovery":
                    results = await sandcovery.run(settings, run_id)
                else:
                    results = await anyio.to_thread.run_sync(runner.run_suite, settings, run_id)
            except sandcovery.SandcoveryError as exc:
                error = str(exc)
            except Exception as exc:  # a failed benchmark must be reported, not hidden
                error = f"{type(exc).__name__}: {exc}"
            session = gw.Session()
            row = session.get(BenchmarkRun, run_id)
            row.status = "FAILED" if error else "COMPLETED"
            row.finished_at = now_iso()
            row.results = results
            row.error = error
            session.commit()
            view = _benchmark_view(row, full=True)
            session.close()
            return view

    return router
