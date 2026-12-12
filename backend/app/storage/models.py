"""Relational schema.

Two groups of tables live in the same SQLite file:

* ``synth_*``  the synthetic hospital. It stands in for an EHR and is NOT part
  of the gateway. The gateway only ever reaches it through a SourceAdapter.
* everything else  the gateway's own evidence, dependency and lifecycle state.

Evidence snapshots are write-once: nothing in this codebase updates their
projection, hash or raw payload after insert. Mutable bookkeeping (what is the
latest state we successfully retrieved, when did we last check) lives in
``source_heads`` so that snapshots can stay immutable.
"""
from __future__ import annotations

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

ID = String(64)


# --------------------------------------------------------------------------- workspace
class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(ID, primary_key=True)
    scenario_id: Mapped[str] = mapped_column(String(64))
    source_mode: Mapped[str] = mapped_column(String(32))  # "synthetic"
    tenant_key: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[str] = mapped_column(String(40))
    reset_generation: Mapped[int] = mapped_column(Integer, default=0)


# --------------------------------------------------------------------------- synthetic hospital
class SynthResource(Base):
    """One row per version of a FHIR-shaped resource in the simulated hospital."""

    __tablename__ = "synth_resources"
    __table_args__ = (UniqueConstraint("workspace_id", "resource_type", "resource_id", "version"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    resource_type: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    resource: Mapped[dict] = mapped_column(JSON)
    last_updated: Mapped[str] = mapped_column(String(40))


class SynthFault(Base):
    """Controlled failure injection for the simulator (never set by the gateway)."""

    __tablename__ = "synth_faults"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    target: Mapped[str] = mapped_column(String(140))  # "Observation/OBS-17" or "*"
    fault: Mapped[str] = mapped_column(String(32))  # unavailable | wrong_subject


# --------------------------------------------------------------------------- runs (automatic capture)
class Run(Base):
    """A server-issued execution scope. Every read made under it is captured."""

    __tablename__ = "runs"

    run_id: Mapped[str] = mapped_column(ID, primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    agent_id: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(64))
    runner: Mapped[str] = mapped_column(String(32))  # llm | fixture | external
    patient_id: Mapped[str] = mapped_column(String(64))
    encounter_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16))  # OPEN | CLOSED
    started_at: Mapped[str] = mapped_column(String(40))
    closed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    artifact_id: Mapped[str | None] = mapped_column(ID, nullable=True)


class RunCapture(Base):
    """The read ledger: what a run actually retrieved through the gateway."""

    __tablename__ = "run_captures"
    __table_args__ = (UniqueConstraint("run_id", "kind", "ref_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ID, ForeignKey("runs.run_id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # evidence | query | artifact
    ref_id: Mapped[str] = mapped_column(ID)
    captured_at: Mapped[str] = mapped_column(String(40))


# --------------------------------------------------------------------------- evidence
class EvidenceSnapshot(Base):
    __tablename__ = "evidence_snapshots"
    __table_args__ = (Index("ix_evidence_identity", "workspace_id", "resource_type", "resource_id"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    evidence_id: Mapped[str] = mapped_column(ID, unique=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"))
    tenant_key: Mapped[str] = mapped_column(String(64))
    source_system: Mapped[str] = mapped_column(String(64))
    patient_id: Mapped[str] = mapped_column(String(64))
    encounter_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_type: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str] = mapped_column(String(64))
    source_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_last_updated: Mapped[str | None] = mapped_column(String(40), nullable=True)
    fetched_at: Mapped[str] = mapped_column(String(40))
    projection: Mapped[dict] = mapped_column(JSON)
    projection_sha256: Mapped[str] = mapped_column(String(64))
    raw: Mapped[dict] = mapped_column(JSON)
    source_locator: Mapped[str] = mapped_column(String(300))
    # CURRENT | SUPERSEDED | WITHDRAWN  (gateway lifecycle, separate from the FHIR status)
    status: Mapped[str] = mapped_column(String(16))


class SourceHead(Base):
    """Pointer to the latest successfully retrieved state of one source identity."""

    __tablename__ = "source_heads"
    __table_args__ = (
        UniqueConstraint("workspace_id", "tenant_key", "source_system", "resource_type", "resource_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    source_system: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str] = mapped_column(String(64))
    patient_id: Mapped[str] = mapped_column(String(64))
    current_evidence_id: Mapped[str] = mapped_column(ID)
    last_checked_at: Mapped[str] = mapped_column(String(40))
    last_seen_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    availability: Mapped[str] = mapped_column(String(24))  # OK | UNAVAILABLE | SCOPE_UNVERIFIABLE


class QuerySnapshot(Base):
    """The result set of a clinical data query, so additions and removals are detectable."""

    __tablename__ = "query_snapshots"
    __table_args__ = (Index("ix_query_scope", "workspace_id", "patient_id", "resource_type"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    query_id: Mapped[str] = mapped_column(ID, unique=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"))
    patient_id: Mapped[str] = mapped_column(String(64))
    encounter_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_type: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict] = mapped_column(JSON)
    params_key: Mapped[str] = mapped_column(String(400))
    members: Mapped[list] = mapped_column(JSON)  # [{resource_id, projection_sha256, evidence_id}]
    result_sha256: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[str] = mapped_column(String(40))
    last_checked_at: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16))  # CURRENT | SUPERSEDED


# --------------------------------------------------------------------------- artifacts
class Artifact(Base):
    __tablename__ = "artifacts"
    __table_args__ = (UniqueConstraint("workspace_id", "idempotency_key"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    artifact_id: Mapped[str] = mapped_column(ID, unique=True)
    logical_artifact_id: Mapped[str] = mapped_column(ID, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    patient_id: Mapped[str] = mapped_column(String(64))
    encounter_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(ID)
    generator: Mapped[str] = mapped_column(String(32))  # llm | fixture | external
    artifact_type: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[str] = mapped_column(String(40))
    evidence_state: Mapped[str] = mapped_column(String(16))  # CURRENT | STALE | UNVERIFIED | SUPERSEDED
    review_state: Mapped[str] = mapped_column(String(20))  # DRAFT | REVIEW_REQUIRED | APPROVED | REJECTED
    delivery_state: Mapped[str] = mapped_column(String(16))  # NOT_DELIVERED | DELIVERED | ACTED_UPON
    supersedes_artifact_id: Mapped[str | None] = mapped_column(ID, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(100))


class Dependency(Base):
    __tablename__ = "dependencies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    artifact_id: Mapped[str] = mapped_column(ID, ForeignKey("artifacts.artifact_id"), index=True)
    dependency_type: Mapped[str] = mapped_column(String(16))  # EVIDENCE | QUERY | ARTIFACT
    evidence_id: Mapped[str | None] = mapped_column(ID, ForeignKey("evidence_snapshots.evidence_id"), nullable=True, index=True)
    query_id: Mapped[str | None] = mapped_column(ID, ForeignKey("query_snapshots.query_id"), nullable=True, index=True)
    upstream_artifact_id: Mapped[str | None] = mapped_column(ID, ForeignKey("artifacts.artifact_id"), nullable=True, index=True)
    origin: Mapped[str] = mapped_column(String(16))  # AUTO_CAPTURED | DECLARED
    created_at: Mapped[str] = mapped_column(String(40))


# --------------------------------------------------------------------------- change detection
class SourceEvent(Base):
    __tablename__ = "source_events"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(ID, unique=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    source_system: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str] = mapped_column(String(64))
    patient_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    old_evidence_id: Mapped[str | None] = mapped_column(ID, nullable=True)
    new_evidence_id: Mapped[str | None] = mapped_column(ID, nullable=True)
    # CORRECTED | AMENDED | MODIFIED | WITHDRAWN | FIRST_SEEN | QUERY_RESULT_CHANGED | UNAVAILABLE | SCOPE_UNVERIFIABLE
    change_kind: Mapped[str] = mapped_column(String(32))
    cause: Mapped[str] = mapped_column(String(24))  # notification | sweep | agent_read | validation
    notification_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    occurred_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ingested_at: Mapped[str] = mapped_column(String(40))
    detection_ms: Mapped[float | None] = mapped_column(nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class Notification(Base):
    """Dedupe ledger for change notifications delivered by hospital event infrastructure."""

    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("workspace_id", "notification_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"))
    notification_id: Mapped[str] = mapped_column(String(100))
    received_at: Mapped[str] = mapped_column(String(40))
    outcome: Mapped[dict] = mapped_column(JSON, default=dict)


class Impact(Base):
    __tablename__ = "impacts"
    __table_args__ = (UniqueConstraint("source_event_id", "artifact_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    impact_id: Mapped[str] = mapped_column(ID, unique=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    # NULL when the cause is a supersession by a replacement revision rather than a source event.
    source_event_id: Mapped[str | None] = mapped_column(ID, ForeignKey("source_events.event_id"), index=True, nullable=True)
    artifact_id: Mapped[str] = mapped_column(ID, ForeignKey("artifacts.artifact_id"), index=True)
    reason_code: Mapped[str] = mapped_column(String(40))
    old_ref: Mapped[str | None] = mapped_column(ID, nullable=True)
    new_ref: Mapped[str | None] = mapped_column(ID, nullable=True)
    path: Mapped[list] = mapped_column(JSON, default=list)  # dependency path from the source to the artifact
    delivery_state_at_impact: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[str] = mapped_column(String(40))


# --------------------------------------------------------------------------- human review and delivery
class Review(Base):
    __tablename__ = "reviews"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[str] = mapped_column(ID, unique=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    artifact_id: Mapped[str] = mapped_column(ID, ForeignKey("artifacts.artifact_id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # IMPACT_REVIEW | REPLACEMENT_APPROVAL | DRAFT_APPROVAL
    assigned_role: Mapped[str] = mapped_column(String(40))
    state: Mapped[str] = mapped_column(String(12))  # OPEN | CLOSED
    disposition: Mapped[str | None] = mapped_column(String(24), nullable=True)  # APPROVED | REJECTED | REPLACED
    reviewer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40))
    reviewed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)


class Delivery(Base):
    """A release of an artifact through the gate. The receipt is what a sink should demand."""

    __tablename__ = "deliveries"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    delivery_id: Mapped[str] = mapped_column(ID, unique=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    artifact_id: Mapped[str] = mapped_column(ID, ForeignKey("artifacts.artifact_id"), index=True)
    channel: Mapped[str] = mapped_column(String(32))
    recipient_role: Mapped[str] = mapped_column(String(40))
    content_sha256: Mapped[str] = mapped_column(String(64))
    receipt: Mapped[str] = mapped_column(String(100))
    delivered_at: Mapped[str] = mapped_column(String(40))
    acted_upon_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    acted_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    acted_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class Notice(Base):
    """Post-delivery follow-up: a recipient notice, or an escalation once the output was acted upon."""

    __tablename__ = "notices"
    __table_args__ = (UniqueConstraint("delivery_id", "source_event_id"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    notice_id: Mapped[str] = mapped_column(ID, unique=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    delivery_id: Mapped[str] = mapped_column(ID, ForeignKey("deliveries.delivery_id"))
    artifact_id: Mapped[str] = mapped_column(ID, ForeignKey("artifacts.artifact_id"), index=True)
    source_event_id: Mapped[str | None] = mapped_column(ID, ForeignKey("source_events.event_id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(24))  # RECIPIENT_NOTICE | ESCALATION
    assigned_role: Mapped[str] = mapped_column(String(40))
    state: Mapped[str] = mapped_column(String(16))  # OPEN | ACKNOWLEDGED
    created_at: Mapped[str] = mapped_column(String(40))
    acknowledged_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class ValidationRecord(Base):
    __tablename__ = "validations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ID, ForeignKey("workspaces.id"), index=True)
    artifact_id: Mapped[str] = mapped_column(ID, index=True)
    requested_use: Mapped[str] = mapped_column(String(24))
    permitted: Mapped[bool] = mapped_column(Boolean)
    evidence_state: Mapped[str] = mapped_column(String(16))
    review_state: Mapped[str] = mapped_column(String(20))
    reason_codes: Mapped[list] = mapped_column(JSON, default=list)
    source_requests: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[float] = mapped_column(default=0.0)
    checked_at: Mapped[str] = mapped_column(String(40))
    trace_id: Mapped[str] = mapped_column(String(64))


# --------------------------------------------------------------------------- traceability
class AuditEvent(Base):
    """Append-only application log. Aids traceability; it is not a certified immutable ledger."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ID, index=True)
    trace_id: Mapped[str] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(48))
    object_ref: Mapped[str | None] = mapped_column(String(140), nullable=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    timestamp: Mapped[str] = mapped_column(String(40))
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class McpCall(Base):
    """What actually crossed the MCP boundary: tool, arguments, envelope, timing."""

    __tablename__ = "mcp_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    trace_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str | None] = mapped_column(ID, nullable=True)
    tool: Mapped[str] = mapped_column(String(64))
    arguments: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    ok: Mapped[bool] = mapped_column(Boolean)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    duration_ms: Mapped[float] = mapped_column(default=0.0)
    timestamp: Mapped[str] = mapped_column(String(40))


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"

    run_id: Mapped[str] = mapped_column(ID, primary_key=True)
    runner: Mapped[str] = mapped_column(String(24))  # local | sandcovery
    status: Mapped[str] = mapped_column(String(16))  # RUNNING | COMPLETED | FAILED
    started_at: Mapped[str] = mapped_column(String(40))
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    results: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class IntegrationCheck(Base):
    __tablename__ = "integration_checks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(24))  # oracle | sandcovery
    ok: Mapped[bool] = mapped_column(Boolean)
    checked_at: Mapped[str] = mapped_column(String(40))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
