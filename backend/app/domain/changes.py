"""Change service: observe sources, re-evaluate queries, propagate impact.

Every path that touches a clinical source funnels through ``observe``:
change notifications from hospital event infrastructure, the polling sweep,
agent reads and gate-time validation. They therefore all detect changes the
same way: re-fetch the source, project it, compare hashes with the latest
state we successfully retrieved.

A notification's payload is never trusted. It only tells us which record to
re-fetch. That is also what makes duplicate and out-of-order notifications
harmless: an old notification just triggers a re-fetch that finds nothing new.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from sqlalchemy import select

from ..adapters.base import SourceNotFound, SourceUnavailable
from ..storage.models import (
    Artifact,
    Delivery,
    Dependency,
    EvidenceSnapshot,
    Impact,
    Notice,
    Notification,
    QuerySnapshot,
    Review,
    SourceEvent,
    SourceHead,
)
from . import projection as proj
from .context import Ctx, new_id, now_iso

ESCALATION_ROLE = "clinical-safety-review"


@dataclass
class Observed:
    ok: bool
    snapshot: EvidenceSnapshot | None = None
    event: SourceEvent | None = None
    changed: bool = False
    failure: str | None = None  # SOURCE_UNAVAILABLE | RESOURCE_NOT_FOUND | SCOPE_UNVERIFIABLE | SCOPE_MISMATCH
    impacted: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- lookups
def get_head(ctx: Ctx, resource_type: str, resource_id: str) -> SourceHead | None:
    return ctx.s.scalars(
        select(SourceHead).where(
            SourceHead.workspace_id == ctx.ws,
            SourceHead.tenant_key == ctx.tenant,
            SourceHead.source_system == ctx.adapter.source_system,
            SourceHead.resource_type == resource_type,
            SourceHead.resource_id == resource_id,
        )
    ).first()


def get_snapshot(ctx: Ctx, evidence_id: str) -> EvidenceSnapshot | None:
    return ctx.s.scalars(
        select(EvidenceSnapshot).where(
            EvidenceSnapshot.evidence_id == evidence_id, EvidenceSnapshot.workspace_id == ctx.ws
        )
    ).first()


def get_artifact(ctx: Ctx, artifact_id: str) -> Artifact | None:
    return ctx.s.scalars(
        select(Artifact).where(Artifact.artifact_id == artifact_id, Artifact.workspace_id == ctx.ws)
    ).first()


def _as_int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- impact propagation
def _open_review(ctx: Ctx, artifact_id: str) -> Review | None:
    return ctx.s.scalars(
        select(Review).where(Review.artifact_id == artifact_id, Review.state == "OPEN").order_by(Review.seq).limit(1)
    ).first()


def _apply_impact(
    ctx: Ctx,
    event: SourceEvent | None,
    artifact: Artifact,
    reason: str,
    old_ref: str | None,
    new_ref: str | None,
    path: list,
) -> bool:
    """Record one impact. Returns False when this (event, artifact) pair was already recorded."""
    if event is not None:
        duplicate = ctx.s.scalars(
            select(Impact).where(Impact.source_event_id == event.event_id, Impact.artifact_id == artifact.artifact_id)
        ).first()
        if duplicate is not None:
            return False

    ctx.s.add(
        Impact(
            impact_id=new_id("imp"),
            workspace_id=ctx.ws,
            source_event_id=event.event_id if event else None,
            artifact_id=artifact.artifact_id,
            reason_code=reason,
            old_ref=old_ref,
            new_ref=new_ref,
            path=path,
            delivery_state_at_impact=artifact.delivery_state,
            created_at=now_iso(),
        )
    )

    # A superseded revision stays superseded; everything else becomes stale.
    if artifact.evidence_state != "SUPERSEDED":
        artifact.evidence_state = "STALE"
        if artifact.review_state == "APPROVED":
            artifact.review_state = "REVIEW_REQUIRED"
            ctx.audit("APPROVAL_INVALIDATED", artifact.artifact_id, reason=reason)
        elif artifact.review_state == "DRAFT":
            artifact.review_state = "REVIEW_REQUIRED"
        # One open review per artifact, however many events hit it.
        if artifact.review_state != "REJECTED" and _open_review(ctx, artifact.artifact_id) is None:
            ctx.s.add(
                Review(
                    review_id=new_id("rev"),
                    workspace_id=ctx.ws,
                    artifact_id=artifact.artifact_id,
                    kind="IMPACT_REVIEW",
                    assigned_role="clinical-reviewer",
                    state="OPEN",
                    created_at=now_iso(),
                )
            )

    # Copies that already left the gateway cannot be recalled. Make sure they are not forgotten.
    deliveries = ctx.s.scalars(select(Delivery).where(Delivery.artifact_id == artifact.artifact_id).order_by(Delivery.seq)).all()
    for delivery in deliveries:
        event_id = event.event_id if event else None
        existing = ctx.s.scalars(
            select(Notice).where(Notice.delivery_id == delivery.delivery_id, Notice.source_event_id == event_id)
        ).first()
        if existing is not None:
            continue
        acted = delivery.acted_upon_at is not None
        ctx.s.add(
            Notice(
                notice_id=new_id("ntc"),
                workspace_id=ctx.ws,
                delivery_id=delivery.delivery_id,
                artifact_id=artifact.artifact_id,
                source_event_id=event_id,
                kind="ESCALATION" if acted else "RECIPIENT_NOTICE",
                assigned_role=ESCALATION_ROLE if acted else delivery.recipient_role,
                state="OPEN",
                created_at=now_iso(),
            )
        )
        ctx.audit(
            "ESCALATION_RAISED" if acted else "RECIPIENT_NOTICE_RAISED",
            artifact.artifact_id,
            delivery_id=delivery.delivery_id,
            reason=reason,
        )

    ctx.audit("ARTIFACT_INVALIDATED", artifact.artifact_id, reason=reason, old_ref=old_ref, new_ref=new_ref)
    ctx.s.flush()
    return True


def propagate(ctx: Ctx, event: SourceEvent | None, seeds: list[tuple]) -> list[str]:
    """Breadth-first walk of reverse dependency edges. Cycle-safe and duplicate-free.

    ``seeds`` are (artifact, reason, old_ref, new_ref, path) tuples for the directly
    affected artifacts. Returns the ids of every artifact newly impacted.
    """
    impacted: list[str] = []
    visited: set[str] = set()
    queue = list(seeds)
    while queue:
        artifact, reason, old_ref, new_ref, path = queue.pop(0)
        if artifact.artifact_id in visited:
            continue
        visited.add(artifact.artifact_id)
        if _apply_impact(ctx, event, artifact, reason, old_ref, new_ref, path):
            impacted.append(artifact.artifact_id)
        downstream = ctx.s.scalars(
            select(Dependency).where(
                Dependency.workspace_id == ctx.ws, Dependency.upstream_artifact_id == artifact.artifact_id
            ).order_by(Dependency.id)
        ).all()
        for edge in downstream:
            child = get_artifact(ctx, edge.artifact_id)
            if child is not None and child.artifact_id not in visited:
                queue.append(
                    (child, "UPSTREAM_ARTIFACT_STALE", artifact.artifact_id, None, path + [child.artifact_id])
                )
    return impacted


def _artifacts_depending_on_evidence(ctx: Ctx, evidence_id: str) -> list[Artifact]:
    ids = ctx.s.scalars(
        select(Dependency.artifact_id).where(Dependency.workspace_id == ctx.ws, Dependency.evidence_id == evidence_id)
        .order_by(Dependency.id)
    ).all()
    return [a for a in (get_artifact(ctx, i) for i in dict.fromkeys(ids)) if a is not None]


def _artifacts_depending_on_query(ctx: Ctx, query_id: str) -> list[Artifact]:
    ids = ctx.s.scalars(
        select(Dependency.artifact_id).where(Dependency.workspace_id == ctx.ws, Dependency.query_id == query_id)
        .order_by(Dependency.id)
    ).all()
    return [a for a in (get_artifact(ctx, i) for i in dict.fromkeys(ids)) if a is not None]


def _new_event(ctx: Ctx, *, resource_type: str, resource_id: str, patient_id: str | None, change_kind: str,
               cause: str, old_id: str | None = None, new_id_: str | None = None,
               notification_id: str | None = None, occurred_at: str | None = None, detail: dict | None = None) -> SourceEvent:
    event = SourceEvent(
        event_id=new_id("evt"),
        workspace_id=ctx.ws,
        tenant_key=ctx.tenant,
        source_system=ctx.adapter.source_system,
        resource_type=resource_type,
        resource_id=resource_id,
        patient_id=patient_id,
        old_evidence_id=old_id,
        new_evidence_id=new_id_,
        change_kind=change_kind,
        cause=cause,
        notification_id=notification_id,
        occurred_at=occurred_at,
        ingested_at=now_iso(),
        detail=detail or {},
    )
    ctx.s.add(event)
    ctx.s.flush()
    return event


def _finish_event(ctx: Ctx, event: SourceEvent, impacted: list[str], t0: float | None, extra: dict | None = None) -> None:
    detail = dict(event.detail or {})
    merged = list(dict.fromkeys(list(detail.get("impacted_artifact_ids", [])) + impacted))
    detail["impacted_artifact_ids"] = merged
    if extra:
        detail.update(extra)
    event.detail = detail
    if t0 is not None:
        event.detection_ms = round((time.perf_counter() - t0) * 1000, 3)
    ctx.audit(
        "SOURCE_CHANGE_DETECTED",
        f"{event.resource_type}/{event.resource_id}",
        event_id=event.event_id,
        change_kind=event.change_kind,
        cause=event.cause,
        impacted_artifact_count=len(merged),
    )


# --------------------------------------------------------------------------- unverifiable sources
def mark_source_unverifiable(ctx: Ctx, head: SourceHead, failure: str, cause: str) -> list[str]:
    """A tracked source could not be read or its subject changed. Dependents fail closed."""
    already = head.availability == failure
    head.availability = failure
    head.last_checked_at = now_iso()
    affected: list[str] = []
    queue = _artifacts_depending_on_evidence(ctx, head.current_evidence_id)
    visited: set[str] = set()
    while queue:
        artifact = queue.pop(0)
        if artifact.artifact_id in visited:
            continue
        visited.add(artifact.artifact_id)
        if artifact.evidence_state == "CURRENT":
            artifact.evidence_state = "UNVERIFIED"
            affected.append(artifact.artifact_id)
            ctx.audit("ARTIFACT_UNVERIFIED", artifact.artifact_id, reason=failure)
        for edge in ctx.s.scalars(
            select(Dependency).where(Dependency.workspace_id == ctx.ws, Dependency.upstream_artifact_id == artifact.artifact_id)
            .order_by(Dependency.id)
        ).all():
            child = get_artifact(ctx, edge.artifact_id)
            if child is not None:
                queue.append(child)
    if not already:
        _new_event(
            ctx,
            resource_type=head.resource_type,
            resource_id=head.resource_id,
            patient_id=head.patient_id,
            change_kind="UNAVAILABLE" if failure != "SCOPE_UNVERIFIABLE" else "SCOPE_UNVERIFIABLE",
            cause=cause,
            old_id=head.current_evidence_id,
            detail={"failure": failure, "unverified_artifact_ids": affected},
        )
        ctx.audit("SOURCE_UNVERIFIABLE", f"{head.resource_type}/{head.resource_id}", failure=failure, cause=cause)
    ctx.s.flush()
    return affected


# --------------------------------------------------------------------------- observing one source record
def ingest_resource(
    ctx: Ctx,
    resource: dict,
    resource_type: str,
    resource_id: str,
    cause: str,
    *,
    expected_patient: str | None = None,
    notification_id: str | None = None,
    t0: float | None = None,
    skip_requery: bool = False,
) -> Observed:
    """Compare a freshly fetched resource with the latest known state and record what changed."""
    head = get_head(ctx, resource_type, resource_id)

    # The source must return the record we asked for.
    if not isinstance(resource, dict) or resource.get("resourceType") != resource_type or resource.get("id") != resource_id:
        return Observed(ok=False, failure="SCOPE_UNVERIFIABLE", detail={"why": "source returned a different record"})
    try:
        projection = proj.project(resource)
    except proj.ProjectionError as exc:
        return Observed(ok=False, failure="SCOPE_UNVERIFIABLE", detail={"why": str(exc)})

    patient_id = proj.subject_patient_id(projection)
    if patient_id is None:
        return Observed(ok=False, failure="SCOPE_UNVERIFIABLE", detail={"why": "record has no verifiable patient subject"})
    if head is not None and head.patient_id != patient_id:
        # The record we already hold evidence for now claims a different patient. Fail closed.
        return Observed(
            ok=False,
            failure="SCOPE_UNVERIFIABLE",
            detail={"why": "subject differs from previously verified subject", "known": head.patient_id, "returned": patient_id},
        )
    if expected_patient is not None and patient_id != expected_patient:
        return Observed(ok=False, failure="SCOPE_MISMATCH", detail={"expected": expected_patient, "returned": patient_id})

    digest = proj.projection_hash(projection)
    meta = resource.get("meta") or {}
    version = str(meta["versionId"]) if meta.get("versionId") is not None else None
    last_updated = meta.get("lastUpdated")
    withdrawn = proj.is_withdrawn(projection)

    def make_snapshot() -> EvidenceSnapshot:
        snapshot = EvidenceSnapshot(
            evidence_id=new_id("ev"),
            workspace_id=ctx.ws,
            tenant_key=ctx.tenant,
            source_system=ctx.adapter.source_system,
            patient_id=patient_id,
            encounter_id=proj.encounter_id(projection),
            resource_type=resource_type,
            resource_id=resource_id,
            source_version=version,
            source_last_updated=last_updated,
            fetched_at=now_iso(),
            projection=projection,
            projection_sha256=digest,
            raw=resource,
            source_locator=ctx.adapter.locator(resource_type, resource_id, version),
            status="WITHDRAWN" if withdrawn else "CURRENT",
        )
        ctx.s.add(snapshot)
        ctx.s.flush()
        return snapshot

    # ---- first time the gateway sees this record
    if head is None:
        snapshot = make_snapshot()
        ctx.s.add(
            SourceHead(
                workspace_id=ctx.ws,
                tenant_key=ctx.tenant,
                source_system=ctx.adapter.source_system,
                resource_type=resource_type,
                resource_id=resource_id,
                patient_id=patient_id,
                current_evidence_id=snapshot.evidence_id,
                last_checked_at=now_iso(),
                last_seen_version=version,
                availability="OK",
            )
        )
        ctx.s.flush()
        event = None
        impacted: list[str] = []
        if cause in ("notification", "sweep"):
            # The hospital told us about a record we had never read. Nothing depends on it
            # directly, but a query result set may now be different.
            event = _new_event(
                ctx, resource_type=resource_type, resource_id=resource_id, patient_id=patient_id,
                change_kind="FIRST_SEEN", cause=cause, new_id_=snapshot.evidence_id,
                notification_id=notification_id, occurred_at=last_updated,
            )
            if not skip_requery:
                impacted = requery(ctx, resource_type, patient_id, event, cause)
            _finish_event(ctx, event, impacted, t0)
        return Observed(ok=True, snapshot=snapshot, event=event, changed=True, impacted=impacted)

    current = get_snapshot(ctx, head.current_evidence_id)
    assert current is not None

    # ---- same tracked projection: nothing an artifact depends on has changed
    if current.projection_sha256 == digest:
        head.last_checked_at = now_iso()
        head.availability = "OK"
        if version != head.last_seen_version:
            ctx.audit(
                "SOURCE_CHECKED_NO_TRACKED_CHANGE",
                f"{resource_type}/{resource_id}",
                previous_version=head.last_seen_version,
                version=version,
                cause=cause,
                note="metadata changed, tracked projection identical",
            )
            head.last_seen_version = version
        return Observed(ok=True, snapshot=current, changed=False)

    # ---- projection differs. Never move state backward because of an older copy.
    seen, incoming = _as_int(head.last_seen_version), _as_int(version)
    if seen is not None and incoming is not None and incoming < seen:
        ctx.audit(
            "OUT_OF_ORDER_SOURCE_STATE_IGNORED",
            f"{resource_type}/{resource_id}",
            latest_version=head.last_seen_version,
            returned_version=version,
            cause=cause,
        )
        return Observed(ok=True, snapshot=current, changed=False, detail={"ignored": "older source version"})

    snapshot = make_snapshot()
    if current.status == "CURRENT":
        current.status = "SUPERSEDED"
    head.current_evidence_id = snapshot.evidence_id
    head.last_checked_at = now_iso()
    head.last_seen_version = version
    head.availability = "OK"

    event = _new_event(
        ctx, resource_type=resource_type, resource_id=resource_id, patient_id=patient_id,
        change_kind=proj.classify_change(current.projection, projection), cause=cause,
        old_id=current.evidence_id, new_id_=snapshot.evidence_id,
        notification_id=notification_id, occurred_at=last_updated,
        detail={"diff": proj.diff_projections(current.projection, projection)},
    )
    reason = "EVIDENCE_WITHDRAWN" if withdrawn else "EVIDENCE_SUPERSEDED"
    source_ref = f"{resource_type}/{resource_id}"
    seeds = [
        (artifact, reason, current.evidence_id, snapshot.evidence_id, [source_ref, current.evidence_id, artifact.artifact_id])
        for artifact in _artifacts_depending_on_evidence(ctx, current.evidence_id)
    ]
    impacted = propagate(ctx, event, seeds)
    if not skip_requery:
        impacted += [a for a in requery(ctx, resource_type, patient_id, event, cause) if a not in impacted]
    _finish_event(ctx, event, impacted, t0)
    return Observed(ok=True, snapshot=snapshot, event=event, changed=True, impacted=impacted)


def observe(
    ctx: Ctx,
    resource_type: str,
    resource_id: str,
    cause: str,
    *,
    expected_patient: str | None = None,
    notification_id: str | None = None,
    t0: float | None = None,
) -> Observed:
    """Re-fetch one record from the source and reconcile it with what we hold."""
    try:
        resource = ctx.adapter.read(resource_type, resource_id)
    except SourceUnavailable as exc:
        return Observed(ok=False, failure="SOURCE_UNAVAILABLE", detail={"why": str(exc)})
    except SourceNotFound:
        return Observed(ok=False, failure="RESOURCE_NOT_FOUND")
    return ingest_resource(
        ctx, resource, resource_type, resource_id, cause,
        expected_patient=expected_patient, notification_id=notification_id, t0=t0,
    )


# --------------------------------------------------------------------------- query-level tracking
def _result_hash(members: list[dict]) -> str:
    return proj.sha256_hex(
        proj.canonical_json([{"id": m["resource_id"], "h": m["projection_sha256"]} for m in members])
    )


def current_query(ctx: Ctx, patient_id: str, encounter_id: str | None, resource_type: str, params_key: str) -> QuerySnapshot | None:
    return ctx.s.scalars(
        select(QuerySnapshot)
        .where(
            QuerySnapshot.workspace_id == ctx.ws,
            QuerySnapshot.patient_id == patient_id,
            QuerySnapshot.encounter_id.is_(encounter_id) if encounter_id is None else QuerySnapshot.encounter_id == encounter_id,
            QuerySnapshot.resource_type == resource_type,
            QuerySnapshot.params_key == params_key,
            QuerySnapshot.status == "CURRENT",
        )
        .order_by(QuerySnapshot.seq.desc())
        .limit(1)
    ).first()


@dataclass
class QueryRun:
    ok: bool
    query: QuerySnapshot | None = None
    changed: bool = False
    failure: str | None = None
    impacted: list[str] = field(default_factory=list)
    snapshots: list[EvidenceSnapshot] = field(default_factory=list)
    detail: dict = field(default_factory=dict)


def run_query(
    ctx: Ctx,
    patient_id: str,
    encounter_id: str | None,
    resource_type: str,
    params: dict,
    cause: str,
    *,
    event: SourceEvent | None = None,
    t0: float | None = None,
) -> QueryRun:
    """Execute a patient-scoped query, snapshot its result set and compare with the last one.

    The result set's identity is the sorted list of (record id, projection hash). A record
    added, removed or modified therefore changes the hash, even when no previously read
    record changed at all.
    """
    params_key = proj.canonical_json(params)
    try:
        resources = ctx.adapter.search(resource_type, patient_id, encounter_id, params)
    except SourceUnavailable as exc:
        return QueryRun(ok=False, failure="SOURCE_UNAVAILABLE", detail={"why": str(exc)})

    guard_key = (resource_type, patient_id)
    owns_guard = guard_key not in ctx.requery_guard
    ctx.requery_guard.add(guard_key)
    try:
        members: list[dict] = []
        snapshots: list[EvidenceSnapshot] = []
        member_changed = False
        for resource in sorted(resources, key=lambda r: str(r.get("id"))):
            rid = resource.get("id") if isinstance(resource, dict) else None
            if not rid:
                return QueryRun(ok=False, failure="SCOPE_UNVERIFIABLE", detail={"why": "search returned a record with no id"})
            seen = ingest_resource(
                ctx, resource, resource_type, rid, cause, expected_patient=patient_id, skip_requery=True
            )
            if not seen.ok:
                # One unverifiable member makes the whole result set unverifiable.
                return QueryRun(ok=False, failure=seen.failure, detail={"resource_id": rid, **seen.detail})
            member_changed = member_changed or (seen.event is not None)
            snapshots.append(seen.snapshot)
            members.append(
                {
                    "resource_id": rid,
                    "projection_sha256": seen.snapshot.projection_sha256,
                    "evidence_id": seen.snapshot.evidence_id,
                }
            )

        digest = _result_hash(members)
        existing = current_query(ctx, patient_id, encounter_id, resource_type, params_key)
        if existing is not None and existing.result_sha256 == digest:
            existing.last_checked_at = now_iso()
            result = QueryRun(ok=True, query=existing, changed=False, snapshots=snapshots)
        else:
            fresh = QuerySnapshot(
                query_id=new_id("qr"),
                workspace_id=ctx.ws,
                patient_id=patient_id,
                encounter_id=encounter_id,
                resource_type=resource_type,
                params=params,
                params_key=params_key,
                members=members,
                result_sha256=digest,
                fetched_at=now_iso(),
                last_checked_at=now_iso(),
                status="CURRENT",
            )
            ctx.s.add(fresh)
            ctx.s.flush()
            impacted: list[str] = []
            if existing is not None:
                existing.status = "SUPERSEDED"
                old = {m["resource_id"]: m["projection_sha256"] for m in existing.members}
                new = {m["resource_id"]: m["projection_sha256"] for m in members}
                change = {
                    "added": sorted(set(new) - set(old)),
                    "removed": sorted(set(old) - set(new)),
                    "modified": sorted(k for k in set(old) & set(new) if old[k] != new[k]),
                }
                owns_event = event is None
                if owns_event:
                    first = (change["added"] + change["removed"] + change["modified"] + ["*"])[0]
                    event = _new_event(
                        ctx, resource_type=resource_type, resource_id=first, patient_id=patient_id,
                        change_kind="QUERY_RESULT_CHANGED", cause=cause,
                        detail={"query_change": change, "old_query_id": existing.query_id, "new_query_id": fresh.query_id},
                    )
                source_ref = f"{resource_type}?{params_key}"
                seeds = [
                    (artifact, "QUERY_RESULT_SET_CHANGED", existing.query_id, fresh.query_id,
                     [source_ref, existing.query_id, artifact.artifact_id])
                    for artifact in _artifacts_depending_on_query(ctx, existing.query_id)
                ]
                impacted = propagate(ctx, event, seeds)
                extra = {"query_change": change, "old_query_id": existing.query_id, "new_query_id": fresh.query_id}
                if owns_event:
                    _finish_event(ctx, event, impacted, t0, extra)
                else:
                    detail = dict(event.detail or {})
                    detail.setdefault("query_changes", []).append(extra)
                    event.detail = detail
                ctx.audit("QUERY_RESULT_SET_CHANGED", existing.query_id, new_query_id=fresh.query_id, **change)
            result = QueryRun(ok=True, query=fresh, changed=existing is not None, impacted=impacted, snapshots=snapshots)
    finally:
        if owns_guard:
            ctx.requery_guard.discard(guard_key)

    # A member turned out to have changed: sibling queries over the same data need a look too.
    if member_changed and owns_guard:
        result.impacted += [
            a for a in requery(ctx, resource_type, patient_id, event, cause, exclude=result.query.query_id)
            if a not in result.impacted
        ]
    return result


def requery(ctx: Ctx, resource_type: str, patient_id: str, event: SourceEvent | None, cause: str,
            exclude: str | None = None) -> list[str]:
    """Re-run every current query that could contain this record's type for this patient."""
    guard_key = (resource_type, patient_id)
    if guard_key in ctx.requery_guard:
        return []
    queries = ctx.s.scalars(
        select(QuerySnapshot).where(
            QuerySnapshot.workspace_id == ctx.ws,
            QuerySnapshot.patient_id == patient_id,
            QuerySnapshot.resource_type == resource_type,
            QuerySnapshot.status == "CURRENT",
        ).order_by(QuerySnapshot.seq)
    ).all()
    impacted: list[str] = []
    for query in queries:
        if query.query_id == exclude:
            continue
        outcome = run_query(ctx, query.patient_id, query.encounter_id, query.resource_type, query.params, cause, event=event)
        if not outcome.ok:
            mark_query_unverifiable(ctx, query, outcome.failure or "SOURCE_UNAVAILABLE")
            continue
        impacted += [a for a in outcome.impacted if a not in impacted]
    return impacted


def mark_query_unverifiable(ctx: Ctx, query: QuerySnapshot, failure: str) -> list[str]:
    affected = []
    for artifact in _artifacts_depending_on_query(ctx, query.query_id):
        if artifact.evidence_state == "CURRENT":
            artifact.evidence_state = "UNVERIFIED"
            affected.append(artifact.artifact_id)
            ctx.audit("ARTIFACT_UNVERIFIED", artifact.artifact_id, reason=failure, query_id=query.query_id)
    ctx.s.flush()
    return affected


# --------------------------------------------------------------------------- intake paths
def ingest_notification(ctx: Ctx, notification: dict) -> dict:
    """Handle one change notification from hospital event infrastructure (idempotent)."""
    notification_id = str(notification.get("notification_id") or "")[:100]
    resource_type = str(notification.get("resource_type") or "")
    resource_id = str(notification.get("resource_id") or "")
    if not notification_id or not resource_type or not resource_id:
        return {"accepted": False, "reason": "notification needs notification_id, resource_type and resource_id"}

    seen = ctx.s.scalars(
        select(Notification).where(Notification.workspace_id == ctx.ws, Notification.notification_id == notification_id)
    ).first()
    if seen is not None:
        ctx.audit("DUPLICATE_NOTIFICATION_IGNORED", f"{resource_type}/{resource_id}", notification_id=notification_id)
        return {**seen.outcome, "duplicate": True}

    t0 = time.perf_counter()
    if resource_type not in proj.SUPPORTED_EVIDENCE_TYPES:
        outcome = {"accepted": True, "duplicate": False, "changed": False, "ignored": "resource type not tracked"}
    else:
        seen_obs = observe(ctx, resource_type, resource_id, "notification", notification_id=notification_id, t0=t0)
        unverified: list[str] = []
        if not seen_obs.ok:
            head = get_head(ctx, resource_type, resource_id)
            if head is not None:
                unverified = mark_source_unverifiable(ctx, head, seen_obs.failure or "SOURCE_UNAVAILABLE", "notification")
        outcome = {
            "accepted": True,
            "duplicate": False,
            "resource": f"{resource_type}/{resource_id}",
            "refetched": seen_obs.ok,
            "failure": seen_obs.failure,
            "changed": bool(seen_obs.event),
            "event_id": seen_obs.event.event_id if seen_obs.event else None,
            "change_kind": seen_obs.event.change_kind if seen_obs.event else None,
            "impacted_artifact_ids": seen_obs.impacted,
            "unverified_artifact_ids": unverified,
            "detection_ms": seen_obs.event.detection_ms if seen_obs.event else round((time.perf_counter() - t0) * 1000, 3),
        }
    ctx.s.add(Notification(workspace_id=ctx.ws, notification_id=notification_id, received_at=now_iso(), outcome=outcome))
    ctx.s.flush()
    return outcome


def sweep(ctx: Ctx, limit: int = 500) -> dict:
    """Polling fallback for sources with no event feed: re-read every tracked record and query."""
    t0 = time.perf_counter()
    requests_before = ctx.adapter.stats.total
    heads = ctx.s.scalars(select(SourceHead).where(SourceHead.workspace_id == ctx.ws).order_by(SourceHead.id).limit(limit)).all()
    events: list[str] = []
    impacted: list[str] = []
    unverified: list[str] = []
    for head in heads:
        seen = observe(ctx, head.resource_type, head.resource_id, "sweep", t0=time.perf_counter())
        if not seen.ok:
            unverified += mark_source_unverifiable(ctx, head, seen.failure or "SOURCE_UNAVAILABLE", "sweep")
            continue
        if seen.event is not None:
            events.append(seen.event.event_id)
            impacted += [a for a in seen.impacted if a not in impacted]
    queries = ctx.s.scalars(
        select(QuerySnapshot).where(QuerySnapshot.workspace_id == ctx.ws, QuerySnapshot.status == "CURRENT")
        .order_by(QuerySnapshot.seq).limit(limit)
    ).all()
    for query in queries:
        if query.status != "CURRENT":
            continue  # superseded earlier in this sweep
        outcome = run_query(
            ctx, query.patient_id, query.encounter_id, query.resource_type, query.params, "sweep", t0=time.perf_counter()
        )
        if not outcome.ok:
            unverified += mark_query_unverifiable(ctx, query, outcome.failure or "SOURCE_UNAVAILABLE")
            continue
        impacted += [a for a in outcome.impacted if a not in impacted]
    summary = {
        "records_checked": len(heads),
        "queries_checked": len(queries),
        "events": events,
        "impacted_artifact_ids": impacted,
        "unverified_artifact_ids": list(dict.fromkeys(unverified)),
        "source_requests": ctx.adapter.stats.total - requests_before,
        "duration_ms": round((time.perf_counter() - t0) * 1000, 3),
    }
    ctx.audit("POLLING_SWEEP_COMPLETED", None, **{k: v for k, v in summary.items() if k != "events"})
    return summary
