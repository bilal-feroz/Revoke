"""Scenario service: the demo workspace, allowlisted source changes, and the console's state view.

Everything the console shows is read from the database here. Nothing is
computed in the browser and nothing is invented.
"""
from __future__ import annotations

from sqlalchemy import delete, func, select

from ..adapters.synthetic import load_event_catalog, load_seed
from ..storage.models import (
    Artifact,
    AuditEvent,
    Delivery,
    Dependency,
    EvidenceSnapshot,
    Impact,
    McpCall,
    Notice,
    Notification,
    QuerySnapshot,
    Review,
    Run,
    RunCapture,
    SourceEvent,
    SourceHead,
    SynthFault,
    SynthResource,
    ValidationRecord,
    Workspace,
)
from . import artifacts, changes, reviews
from . import projection as proj
from .context import Ctx, now_iso
from .errors import DomainError
from .gateway import Gateway

DEMO_WORKSPACE = "ws_demo"
TENANT = "demo-tenant"
DEMO_PATIENT = "SYN-104"
DEMO_ENCOUNTER = "ENC-9001"

# Deletion order respects foreign keys.
_WORKSPACE_TABLES = (
    Notice, Impact, Review, Delivery, ValidationRecord, Dependency, Artifact, SourceEvent,
    Notification, QuerySnapshot, SourceHead, EvidenceSnapshot, AuditEvent, McpCall, SynthFault, SynthResource,
)


def ensure_workspace(gw: Gateway, workspace_id: str = DEMO_WORKSPACE, scenario_id: str = "chart-changed-after-draft") -> None:
    session = gw.Session()
    try:
        if session.get(Workspace, workspace_id) is None:
            session.add(
                Workspace(
                    id=workspace_id, scenario_id=scenario_id, source_mode="synthetic",
                    tenant_key=TENANT, created_at=now_iso(), reset_generation=0,
                )
            )
            session.flush()
            gw.hospital(session, workspace_id).seed()
        session.commit()
    finally:
        session.close()


def reset_workspace(gw: Gateway, workspace_id: str) -> dict:
    """Wipe and reseed one workspace. Other workspaces are untouched."""
    session = gw.Session()
    try:
        workspace = session.get(Workspace, workspace_id)
        if workspace is None:
            raise DomainError("WORKSPACE_NOT_FOUND")
        run_ids = select(Run.run_id).where(Run.workspace_id == workspace_id)
        session.execute(delete(RunCapture).where(RunCapture.run_id.in_(run_ids)))
        for table in _WORKSPACE_TABLES:
            session.execute(delete(table).where(table.workspace_id == workspace_id))
        session.execute(delete(Run).where(Run.workspace_id == workspace_id))
        workspace.reset_generation += 1
        session.flush()
        gw.hospital(session, workspace_id).seed()
        session.add(
            AuditEvent(
                workspace_id=workspace_id, trace_id="reset", event_type="WORKSPACE_RESET", object_ref=workspace_id,
                actor_id="demo-operator", timestamp=now_iso(), meta={"reset_generation": workspace.reset_generation},
            )
        )
        session.commit()
        gw.reset_stats(workspace_id)
        return {"workspace_id": workspace_id, "reset_generation": workspace.reset_generation}
    finally:
        session.close()


def catalog(gw: Gateway) -> dict:
    data = load_event_catalog(gw.settings.fixtures_dir)
    return {
        "events": [{"key": k, "label": v["label"], "description": v["description"]} for k, v in data["events"].items()],
        "faults": [{"key": k, **v} for k, v in data["faults"].items()],
    }


def apply_source_event(gw: Gateway, workspace_id: str, event_key: str, *, notify: bool = True, actor: str = "demo-operator") -> dict:
    """Change the synthetic chart, then (optionally) deliver the hospital's change notifications.

    Two separate transactions on purpose: the hospital commits its change first, exactly as a
    real source would, and only then does the gateway hear about it.
    """
    events = load_event_catalog(gw.settings.fixtures_dir)["events"]
    if event_key not in events:
        raise DomainError("INVALID_INPUT", "Unknown source event key.", detail={"allowed": sorted(events)})
    with gw.ctx(workspace_id, actor) as ctx:
        notifications = ctx.adapter.apply_event(event_key)
        ctx.audit("SYNTHETIC_SOURCE_CHANGED", event_key, records=[f"{n['resource_type']}/{n['resource_id']}" for n in notifications],
                  notified=notify, note="manual event injection in the simulator")
    outcomes = []
    if notify:
        for notification in notifications:
            with gw.ctx(workspace_id, "hospital-event-feed") as ctx:
                outcomes.append(changes.ingest_notification(ctx, notification))
    return {
        "event_key": event_key,
        "label": events[event_key]["label"],
        "source_changes": notifications,
        "notified": notify,
        "outcomes": outcomes,
        "note": None if notify else "The chart changed silently. The gateway will find out at the next sweep, read or gate check.",
    }


def set_fault(gw: Gateway, workspace_id: str, fault_key: str, enabled: bool, actor: str = "demo-operator") -> dict:
    faults = load_event_catalog(gw.settings.fixtures_dir)["faults"]
    if fault_key not in faults:
        raise DomainError("INVALID_INPUT", "Unknown fault key.", detail={"allowed": sorted(faults)})
    spec = faults[fault_key]
    with gw.ctx(workspace_id, actor) as ctx:
        ctx.adapter.set_fault(spec["target"], spec["fault"], enabled)
        ctx.audit("SYNTHETIC_FAULT_SET", fault_key, enabled=enabled, target=spec["target"], fault=spec["fault"])
        return {"fault_key": fault_key, "enabled": enabled, "active_faults": ctx.adapter.active_faults()}


# --------------------------------------------------------------------------- console state
def _artifact_view(ctx: Ctx, artifact: Artifact) -> dict:
    _state, reasons = artifacts.stored_state(ctx, artifact)
    return {
        **artifacts.artifact_summary(ctx, artifact),
        "agent_id": artifact.agent_id,
        "generator": artifact.generator,
        "run_id": artifact.run_id,
        "patient_id": artifact.patient_id,
        "encounter_id": artifact.encounter_id,
        "content": artifact.content,
        "reason_codes": reasons,
    }


def metrics(ctx: Ctx) -> dict:
    s, ws = ctx.s, ctx.ws

    def count(stmt) -> int:  # noqa: ANN001
        return int(s.scalar(stmt) or 0)

    by_state = dict(
        s.execute(select(Artifact.evidence_state, func.count()).where(Artifact.workspace_id == ws).group_by(Artifact.evidence_state)).all()
    )
    gated = (ValidationRecord.workspace_id == ws) & ValidationRecord.requested_use.in_(("export", "deliver"))
    not_current = ValidationRecord.evidence_state != "CURRENT"
    stale_attempts = count(select(func.count()).select_from(ValidationRecord).where(gated & not_current))
    stale_refused = count(select(func.count()).select_from(ValidationRecord).where(gated & not_current & ValidationRecord.permitted.is_(False)))
    detection = [
        d for (d,) in s.execute(
            select(SourceEvent.detection_ms).where(SourceEvent.workspace_id == ws, SourceEvent.detection_ms.is_not(None))
        ).all()
    ]
    return {
        "artifacts_total": sum(by_state.values()),
        "artifacts_by_evidence_state": {k: by_state.get(k, 0) for k in ("CURRENT", "STALE", "UNVERIFIED", "SUPERSEDED")},
        "open_reviews": count(select(func.count()).select_from(Review).where(Review.workspace_id == ws, Review.state == "OPEN")),
        "open_notices": count(select(func.count()).select_from(Notice).where(Notice.workspace_id == ws, Notice.state == "OPEN")),
        "deliveries": count(select(func.count()).select_from(Delivery).where(Delivery.workspace_id == ws)),
        "source_events": count(select(func.count()).select_from(SourceEvent).where(SourceEvent.workspace_id == ws)),
        "gate_checks": count(select(func.count()).select_from(ValidationRecord).where(gated)),
        "stale_delivery_attempts": stale_attempts,
        "stale_delivery_attempts_refused": stale_refused,
        "mcp_calls": count(select(func.count()).select_from(McpCall).where(McpCall.workspace_id == ws)),
        "source_requests": ctx.adapter.stats.total,
        "source_requests_scope": "since this server process started or the workspace was reset",
        "detection_ms_median": sorted(detection)[len(detection) // 2] if detection else None,
        "detection_samples": len(detection),
    }


def state_view(ctx: Ctx, audit_limit: int = 80, call_limit: int = 60) -> dict:
    s, ws = ctx.s, ctx.ws
    seed = load_seed(ctx.adapter.fixtures_dir)

    heads = {(h.resource_type, h.resource_id): h for h in s.scalars(select(SourceHead).where(SourceHead.workspace_id == ws)).all()}
    version_counts = dict(
        ((t, i), n) for t, i, n in s.execute(
            select(SynthResource.resource_type, SynthResource.resource_id, func.count())
            .where(SynthResource.workspace_id == ws)
            .group_by(SynthResource.resource_type, SynthResource.resource_id)
        ).all()
    )
    sources = []
    for resource in ctx.adapter.inventory():
        rtype, rid = resource["resourceType"], resource["id"]
        if rtype not in proj.SUPPORTED_EVIDENCE_TYPES:
            continue
        projection = proj.project(resource)
        head = heads.get((rtype, rid))
        sources.append(
            {
                "ref": f"{rtype}/{rid}",
                "resource_type": rtype,
                "resource_id": rid,
                "patient_id": proj.subject_patient_id(projection),
                "version": resource["meta"]["versionId"],
                "last_updated": resource["meta"]["lastUpdated"],
                "versions": version_counts.get((rtype, rid), 1),
                "fields": proj.summarize(projection),
                "tracked": head is not None,
                "current_evidence_id": head.current_evidence_id if head else None,
                "availability": head.availability if head else None,
                "last_checked_at": head.last_checked_at if head else None,
            }
        )

    snapshots = s.scalars(select(EvidenceSnapshot).where(EvidenceSnapshot.workspace_id == ws).order_by(EvidenceSnapshot.seq)).all()
    queries = s.scalars(select(QuerySnapshot).where(QuerySnapshot.workspace_id == ws).order_by(QuerySnapshot.seq)).all()
    artifact_rows = s.scalars(select(Artifact).where(Artifact.workspace_id == ws).order_by(Artifact.seq)).all()
    dependencies = s.scalars(select(Dependency).where(Dependency.workspace_id == ws).order_by(Dependency.id)).all()

    edges = []
    for snapshot in snapshots:
        edges.append({"id": f"s-{snapshot.evidence_id}", "from": f"{snapshot.resource_type}/{snapshot.resource_id}",
                      "to": snapshot.evidence_id, "kind": "SNAPSHOT_OF"})
    for dep in dependencies:
        edges.append({"id": f"d-{dep.id}", "from": dep.evidence_id or dep.query_id or dep.upstream_artifact_id,
                      "to": dep.artifact_id, "kind": dep.dependency_type, "origin": dep.origin})

    events = s.scalars(select(SourceEvent).where(SourceEvent.workspace_id == ws).order_by(SourceEvent.seq.desc()).limit(40)).all()
    impacts = s.scalars(select(Impact).where(Impact.workspace_id == ws).order_by(Impact.id)).all()
    review_rows = s.scalars(select(Review).where(Review.workspace_id == ws).order_by(Review.seq.desc())).all()
    notices = s.scalars(select(Notice).where(Notice.workspace_id == ws).order_by(Notice.seq.desc())).all()
    deliveries = s.scalars(select(Delivery).where(Delivery.workspace_id == ws).order_by(Delivery.seq.desc())).all()
    audit = s.scalars(select(AuditEvent).where(AuditEvent.workspace_id == ws).order_by(AuditEvent.id.desc()).limit(audit_limit)).all()
    calls = s.scalars(select(McpCall).where(McpCall.workspace_id == ws).order_by(McpCall.id.desc()).limit(call_limit)).all()
    runs = s.scalars(select(Run).where(Run.workspace_id == ws).order_by(Run.started_at.desc()).limit(30)).all()

    return {
        "workspace": {
            "id": ctx.workspace.id,
            "label": "Synthetic demo",
            "scenario_id": ctx.workspace.scenario_id,
            "source_mode": ctx.workspace.source_mode,
            "source_system": ctx.adapter.source_system,
            "hospital_name": seed["hospital_name"],
            "reset_generation": ctx.workspace.reset_generation,
            "patient_id": DEMO_PATIENT,
            "encounter_id": DEMO_ENCOUNTER,
            "server_time": now_iso(),
        },
        "sources": sources,
        "evidence": [reviews.snapshot_view(ctx, snap, include_projection=True) for snap in snapshots],
        "queries": [reviews.query_view(q) for q in queries],
        "artifacts": [_artifact_view(ctx, a) for a in artifact_rows],
        "edges": edges,
        "source_events": [
            {
                "event_id": e.event_id, "resource": f"{e.resource_type}/{e.resource_id}", "change_kind": e.change_kind,
                "cause": e.cause, "old_evidence_id": e.old_evidence_id, "new_evidence_id": e.new_evidence_id,
                "occurred_at": e.occurred_at, "ingested_at": e.ingested_at, "detection_ms": e.detection_ms,
                "detail": e.detail,
            }
            for e in events
        ],
        "impacts": [
            {"impact_id": i.impact_id, "artifact_id": i.artifact_id, "source_event_id": i.source_event_id,
             "reason_code": i.reason_code, "old_ref": i.old_ref, "new_ref": i.new_ref, "path": i.path,
             "delivery_state_at_impact": i.delivery_state_at_impact, "created_at": i.created_at}
            for i in impacts
        ],
        "reviews": [reviews.review_view(r) for r in review_rows],
        "notices": [
            {"notice_id": n.notice_id, "delivery_id": n.delivery_id, "artifact_id": n.artifact_id,
             "source_event_id": n.source_event_id, "kind": n.kind, "assigned_role": n.assigned_role, "state": n.state,
             "created_at": n.created_at, "acknowledged_at": n.acknowledged_at, "acknowledged_by": n.acknowledged_by, "note": n.note}
            for n in notices
        ],
        "deliveries": [
            {"delivery_id": d.delivery_id, "artifact_id": d.artifact_id, "channel": d.channel,
             "recipient_role": d.recipient_role, "delivered_at": d.delivered_at, "receipt": d.receipt,
             "content_sha256": d.content_sha256, "acted_upon_at": d.acted_upon_at, "acted_by": d.acted_by}
            for d in deliveries
        ],
        "runs": [
            {"run_id": r.run_id, "agent_id": r.agent_id, "purpose": r.purpose, "runner": r.runner, "status": r.status,
             "started_at": r.started_at, "closed_at": r.closed_at, "artifact_id": r.artifact_id}
            for r in runs
        ],
        "audit": [
            {"id": a.id, "trace_id": a.trace_id, "event_type": a.event_type, "object_ref": a.object_ref,
             "actor_id": a.actor_id, "timestamp": a.timestamp, "meta": a.meta}
            for a in audit
        ],
        "mcp_calls": [
            {"id": c.id, "trace_id": c.trace_id, "run_id": c.run_id, "tool": c.tool, "arguments": c.arguments,
             "result": c.result, "ok": c.ok, "error_code": c.error_code, "duration_ms": c.duration_ms, "timestamp": c.timestamp}
            for c in calls
        ],
        "faults": ctx.adapter.active_faults(),
        "metrics": metrics(ctx),
    }
