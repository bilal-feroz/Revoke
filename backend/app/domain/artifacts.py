"""Artifact service: immutable draft revisions with server-attached dependencies."""
from __future__ import annotations

import re

from sqlalchemy import select

from ..storage.models import Artifact, Dependency, EvidenceSnapshot, Review, SourceHead
from . import changes, evidence
from . import projection as proj
from .context import Ctx, check_id, new_id, now_iso
from .errors import DomainError

MAX_CONTENT_CHARS = 20_000
MAX_LIST = 50
_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")


# --------------------------------------------------------------------------- dependency closure
def dependencies_of(ctx: Ctx, artifact_id: str) -> list[Dependency]:
    return list(
        ctx.s.scalars(
            select(Dependency).where(Dependency.workspace_id == ctx.ws, Dependency.artifact_id == artifact_id).order_by(Dependency.id)
        ).all()
    )


def closure(ctx: Ctx, artifact: Artifact) -> dict:
    """Everything an artifact rests on, including what its upstream artifacts rest on.

    Returns evidence and query dependencies tagged with the artifact that owns the edge,
    plus the upstream artifacts themselves. Cycle-safe.
    """
    evidence_deps: list[tuple[str, str]] = []  # (owner_artifact_id, evidence_id)
    query_deps: list[tuple[str, str]] = []
    upstream: list[Artifact] = []
    visited: set[str] = set()
    stack = [artifact]
    while stack:
        node = stack.pop()
        if node.artifact_id in visited:
            continue
        visited.add(node.artifact_id)
        for dep in dependencies_of(ctx, node.artifact_id):
            if dep.dependency_type == "EVIDENCE":
                evidence_deps.append((node.artifact_id, dep.evidence_id))
            elif dep.dependency_type == "QUERY":
                query_deps.append((node.artifact_id, dep.query_id))
            else:
                parent = changes.get_artifact(ctx, dep.upstream_artifact_id)
                if parent is not None:
                    if parent.artifact_id not in visited:
                        upstream.append(parent)
                    stack.append(parent)
    unique_upstream = list({a.artifact_id: a for a in upstream}.values())
    return {"evidence": evidence_deps, "queries": query_deps, "upstream": unique_upstream}


def stored_state(ctx: Ctx, artifact: Artifact) -> tuple[str, list[str]]:
    """Evidence state implied by what the gateway currently holds (no source requests)."""
    if artifact.evidence_state == "SUPERSEDED":
        return "SUPERSEDED", ["ARTIFACT_SUPERSEDED"]
    deps = closure(ctx, artifact)
    reasons: list[str] = []
    stale = unverified = False

    def note(code: str, owner: str) -> None:
        if code not in reasons:
            reasons.append(code)
        if owner != artifact.artifact_id and "UPSTREAM_ARTIFACT_STALE" not in reasons and code.startswith(("EVIDENCE_", "QUERY_")):
            reasons.append("UPSTREAM_ARTIFACT_STALE")

    for owner, evidence_id in deps["evidence"]:
        snapshot = changes.get_snapshot(ctx, evidence_id)
        if snapshot is None:
            unverified = True
            note("DEPENDENCY_MISSING", owner)
            continue
        if snapshot.status == "SUPERSEDED":
            stale = True
            note("EVIDENCE_SUPERSEDED", owner)
        elif snapshot.status == "WITHDRAWN":
            stale = True
            note("EVIDENCE_WITHDRAWN", owner)
        else:
            head = changes.get_head(ctx, snapshot.resource_type, snapshot.resource_id)
            if head is None or head.availability != "OK":
                unverified = True
                note(head.availability if head is not None else "DEPENDENCY_MISSING", owner)
    for owner, query_id in deps["queries"]:
        query = evidence.query_by_id(ctx, query_id)
        if query is None:
            unverified = True
            note("DEPENDENCY_MISSING", owner)
        elif query.status != "CURRENT":
            stale = True
            note("QUERY_RESULT_SET_CHANGED", owner)
    for parent in deps["upstream"]:
        if parent.evidence_state == "SUPERSEDED":
            stale = True
            if "UPSTREAM_SUPERSEDED" not in reasons:
                reasons.append("UPSTREAM_SUPERSEDED")

    if stale:
        return "STALE", reasons
    if unverified:
        return "UNVERIFIED", reasons
    return "CURRENT", reasons


def _logical_ancestry(ctx: Ctx, start: Artifact) -> set[str]:
    """Logical artifact ids reachable by following upstream edges from ``start`` (inclusive)."""
    seen_logical: set[str] = set()
    visited: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node.artifact_id in visited:
            continue
        visited.add(node.artifact_id)
        seen_logical.add(node.logical_artifact_id)
        for dep in dependencies_of(ctx, node.artifact_id):
            if dep.dependency_type == "ARTIFACT":
                parent = changes.get_artifact(ctx, dep.upstream_artifact_id)
                if parent is not None:
                    stack.append(parent)
    return seen_logical


# --------------------------------------------------------------------------- registration
def register_artifact(
    ctx: Ctx,
    run_id: str,
    artifact_type: str,
    draft_content: str,
    idempotency_key: str,
    *,
    declared_evidence_ids: list[str] | None = None,
    upstream_artifact_ids: list[str] | None = None,
    exclusions: list[dict] | None = None,
    prior_artifact_id: str | None = None,
) -> dict:
    """Store an immutable draft revision. Dependencies come from the run's read ledger."""
    # ---- input validation
    if not isinstance(artifact_type, str) or not _TYPE_RE.match(artifact_type):
        raise DomainError("INVALID_INPUT", "artifact_type must be a lowercase slug such as handover_draft.", detail={"field": "artifact_type"})
    if not isinstance(draft_content, str) or not draft_content.strip():
        raise DomainError("INVALID_INPUT", "draft_content is empty.", detail={"field": "draft_content"})
    if len(draft_content) > MAX_CONTENT_CHARS:
        raise DomainError("INVALID_INPUT", f"draft_content exceeds {MAX_CONTENT_CHARS} characters.", detail={"field": "draft_content"})
    if not isinstance(idempotency_key, str) or not (8 <= len(idempotency_key) <= 100):
        raise DomainError("INVALID_INPUT", "idempotency_key must be 8-100 characters.", detail={"field": "idempotency_key"})
    declared = list(declared_evidence_ids) if declared_evidence_ids is not None else None
    upstream_declared = list(upstream_artifact_ids or [])
    exclusions = list(exclusions or [])
    for name, items in (("declared_evidence_ids", declared or []), ("upstream_artifact_ids", upstream_declared), ("exclusions", exclusions)):
        if len(items) > MAX_LIST:
            raise DomainError("INVALID_INPUT", f"{name} has more than {MAX_LIST} entries.", detail={"field": name})

    content_hash = proj.sha256_hex(draft_content)

    # ---- idempotent replay
    replay = ctx.s.scalars(
        select(Artifact).where(Artifact.workspace_id == ctx.ws, Artifact.idempotency_key == idempotency_key)
    ).first()
    if replay is not None:
        if replay.content_sha256 == content_hash and replay.run_id == run_id:
            return {**artifact_summary(ctx, replay), "idempotent_replay": True, "_warnings": []}
        raise DomainError("CONFLICT", "This idempotency_key was already used for a different artifact.", detail={"artifact_id": replay.artifact_id})

    run = evidence.get_run(ctx, run_id)
    ledger = evidence.captures(ctx, run.run_id)
    warnings: list[str] = []

    # ---- evidence dependencies: the ledger is the source of truth
    evidence_ids: dict[str, str] = {eid: "AUTO_CAPTURED" for eid in ledger["evidence"]}
    for exclusion in exclusions:
        eid = exclusion.get("evidence_id") if isinstance(exclusion, dict) else None
        reason = (exclusion.get("reason") or "").strip() if isinstance(exclusion, dict) else ""
        if eid not in evidence_ids:
            raise DomainError("INVALID_EVIDENCE", "Only evidence read in this run can be excluded.", detail={"evidence_id": str(eid)[:64]})
        if len(reason) < 8:
            raise DomainError("INVALID_INPUT", "An exclusion needs a reason of at least 8 characters.", detail={"field": "exclusions.reason"})
        del evidence_ids[eid]
        ctx.audit("DEPENDENCY_EXCLUDED", eid, run_id=run.run_id, reason=reason[:300])
        warnings.append(f"Evidence {eid} was read in this run and excluded with a logged reason.")

    if declared is not None:
        for eid in declared:
            if not isinstance(eid, str):
                raise DomainError("INVALID_EVIDENCE", detail={"evidence_id": str(eid)[:64]})
            snapshot = changes.get_snapshot(ctx, eid)
            if snapshot is None:
                # Handles are issued by the server. An id the server never issued is refused,
                # whatever version or content the caller claims for it.
                raise DomainError("INVALID_EVIDENCE", detail={"evidence_id": eid[:64]})
            if snapshot.patient_id != run.patient_id:
                raise DomainError(
                    "CROSS_SCOPE_DEPENDENCY",
                    detail={"evidence_id": eid, "evidence_patient": snapshot.patient_id, "artifact_patient": run.patient_id},
                )
            evidence_ids.setdefault(eid, "DECLARED")
        undeclared = [eid for eid, origin in evidence_ids.items() if origin == "AUTO_CAPTURED" and eid not in declared]
        if undeclared:
            warnings.append(
                f"{len(undeclared)} evidence handle(s) read in this run were not declared by the caller. "
                "They were attached automatically from the run ledger."
            )
            ctx.audit("UNDECLARED_EVIDENCE_ATTACHED", run.run_id, evidence_ids=undeclared)

    # ---- upstream artifacts: captured reads plus anything declared
    upstream_ids: dict[str, str] = {aid: "AUTO_CAPTURED" for aid in ledger["artifact"]}
    for aid in upstream_declared:
        upstream_ids.setdefault(aid, "DECLARED")
    upstream_artifacts: list[tuple[Artifact, str]] = []
    for aid, origin in upstream_ids.items():
        parent = changes.get_artifact(ctx, aid) if isinstance(aid, str) else None
        if parent is None:
            raise DomainError("INVALID_EVIDENCE", "An upstream artifact id is unknown to this gateway.", detail={"artifact_id": str(aid)[:64]})
        if parent.patient_id != run.patient_id:
            raise DomainError(
                "CROSS_SCOPE_DEPENDENCY",
                detail={"artifact_id": aid, "upstream_patient": parent.patient_id, "artifact_patient": run.patient_id},
            )
        upstream_artifacts.append((parent, origin))

    # ---- replacement rules
    prior: Artifact | None = None
    if prior_artifact_id is not None:
        check_id(prior_artifact_id, "prior_artifact_id")
        prior = changes.get_artifact(ctx, prior_artifact_id)
        if prior is None:
            raise DomainError("ARTIFACT_NOT_FOUND")
        if prior.patient_id != run.patient_id:
            raise DomainError("CROSS_SCOPE_DEPENDENCY", detail={"prior_patient": prior.patient_id, "artifact_patient": run.patient_id})
        newest = evidence.latest_revision(ctx, prior.logical_artifact_id)
        if prior.evidence_state == "SUPERSEDED" or (newest is not None and newest.artifact_id != prior.artifact_id):
            raise DomainError("CONFLICT", "The prior artifact already has a newer revision.", detail={"latest_artifact_id": newest.artifact_id if newest else None})
        for parent, _ in upstream_artifacts:
            if prior.logical_artifact_id in _logical_ancestry(ctx, parent):
                raise DomainError(
                    "CYCLE",
                    detail={"prior_artifact_id": prior.artifact_id, "through_upstream": parent.artifact_id},
                )

    if not evidence_ids and not ledger["query"] and not upstream_artifacts:
        raise DomainError("MISSING_DEPENDENCIES", detail={"run_id": run.run_id})

    # ---- store the revision
    artifact = Artifact(
        artifact_id=new_id("art"),
        logical_artifact_id=prior.logical_artifact_id if prior else new_id("la"),
        revision=(prior.revision + 1) if prior else 1,
        workspace_id=ctx.ws,
        tenant_key=ctx.tenant,
        patient_id=run.patient_id,
        encounter_id=run.encounter_id,
        agent_id=run.agent_id,
        run_id=run.run_id,
        generator=run.runner,
        artifact_type=artifact_type,
        content=draft_content,
        content_sha256=content_hash,
        created_at=now_iso(),
        evidence_state="CURRENT",
        review_state="DRAFT",
        delivery_state="NOT_DELIVERED",
        supersedes_artifact_id=prior.artifact_id if prior else None,
        idempotency_key=idempotency_key,
    )
    ctx.s.add(artifact)
    ctx.s.flush()
    stamp = now_iso()
    for eid, origin in evidence_ids.items():
        ctx.s.add(Dependency(workspace_id=ctx.ws, artifact_id=artifact.artifact_id, dependency_type="EVIDENCE",
                             evidence_id=eid, origin=origin, created_at=stamp))
    for qid in ledger["query"]:
        ctx.s.add(Dependency(workspace_id=ctx.ws, artifact_id=artifact.artifact_id, dependency_type="QUERY",
                             query_id=qid, origin="AUTO_CAPTURED", created_at=stamp))
    for parent, origin in upstream_artifacts:
        ctx.s.add(Dependency(workspace_id=ctx.ws, artifact_id=artifact.artifact_id, dependency_type="ARTIFACT",
                             upstream_artifact_id=parent.artifact_id, origin=origin, created_at=stamp))
    ctx.s.flush()

    # The chart may have moved while the agent was writing. Start from what is true now.
    state, reasons = stored_state(ctx, artifact)
    artifact.evidence_state = state
    if state != "CURRENT":
        warnings.append(f"Evidence was already {state} at registration: {', '.join(reasons)}.")

    if prior is not None:
        prior.evidence_state = "SUPERSEDED"
        for review in ctx.s.scalars(select(Review).where(Review.artifact_id == prior.artifact_id, Review.state == "OPEN").order_by(Review.seq)).all():
            review.state = "CLOSED"
            review.disposition = "REPLACED"
            review.reviewed_at = now_iso()
            review.note = f"Superseded by {artifact.artifact_id}"
        # A replacement is never approved automatically.
        artifact.review_state = "REVIEW_REQUIRED"
        ctx.s.add(Review(review_id=new_id("rev"), workspace_id=ctx.ws, artifact_id=artifact.artifact_id,
                         kind="REPLACEMENT_APPROVAL", assigned_role="clinical-reviewer", state="OPEN", created_at=now_iso()))
        ctx.s.flush()
        # Work derived from the superseded revision is no longer built on the latest text.
        seeds = []
        for edge in ctx.s.scalars(select(Dependency).where(Dependency.workspace_id == ctx.ws, Dependency.upstream_artifact_id == prior.artifact_id).order_by(Dependency.id)).all():
            child = changes.get_artifact(ctx, edge.artifact_id)
            if child is not None and child.artifact_id != artifact.artifact_id and child.evidence_state in ("CURRENT", "UNVERIFIED"):
                seeds.append((child, "UPSTREAM_SUPERSEDED", prior.artifact_id, artifact.artifact_id, [prior.artifact_id, child.artifact_id]))
        changes.propagate(ctx, None, seeds)
        ctx.audit("ARTIFACT_SUPERSEDED", prior.artifact_id, replacement=artifact.artifact_id)
    elif state == "STALE":
        artifact.review_state = "REVIEW_REQUIRED"

    run.status = "CLOSED"
    run.closed_at = now_iso()
    run.artifact_id = artifact.artifact_id
    ctx.audit(
        "ARTIFACT_REGISTERED", artifact.artifact_id, run_id=run.run_id, revision=artifact.revision,
        evidence_count=len(evidence_ids), query_count=len(ledger["query"]), upstream_count=len(upstream_artifacts),
        generator=artifact.generator, replaces=prior.artifact_id if prior else None,
    )
    ctx.s.flush()
    return {**artifact_summary(ctx, artifact), "idempotent_replay": False, "_warnings": warnings}


def artifact_summary(ctx: Ctx, artifact: Artifact) -> dict:
    deps = dependencies_of(ctx, artifact.artifact_id)
    return {
        "artifact_id": artifact.artifact_id,
        "logical_artifact_id": artifact.logical_artifact_id,
        "revision": artifact.revision,
        "artifact_type": artifact.artifact_type,
        "evidence_state": artifact.evidence_state,
        "review_state": artifact.review_state,
        "delivery_state": artifact.delivery_state,
        "supersedes_artifact_id": artifact.supersedes_artifact_id,
        "evidence_count": sum(1 for d in deps if d.dependency_type == "EVIDENCE"),
        "query_count": sum(1 for d in deps if d.dependency_type == "QUERY"),
        "upstream_count": sum(1 for d in deps if d.dependency_type == "ARTIFACT"),
        "dependencies": [
            {
                "type": d.dependency_type,
                "ref": d.evidence_id or d.query_id or d.upstream_artifact_id,
                "origin": d.origin,
            }
            for d in deps
        ],
        "content_sha256": artifact.content_sha256,
        "created_at": artifact.created_at,
    }


def source_refs_for(ctx: Ctx, evidence_ids: list[str]) -> list[dict]:
    rows = ctx.s.scalars(select(EvidenceSnapshot).where(EvidenceSnapshot.evidence_id.in_(evidence_ids)).order_by(EvidenceSnapshot.seq)).all() if evidence_ids else []
    out = []
    for snapshot in rows:
        head = ctx.s.scalars(
            select(SourceHead).where(
                SourceHead.workspace_id == ctx.ws,
                SourceHead.resource_type == snapshot.resource_type,
                SourceHead.resource_id == snapshot.resource_id,
            )
        ).first()
        out.append(
            {
                "source": f"{snapshot.resource_type}/{snapshot.resource_id}",
                "evidence_id": snapshot.evidence_id,
                "evidence_version": snapshot.source_version,
                "evidence_status": snapshot.status,
                "current_evidence_id": head.current_evidence_id if head else None,
                "latest_version": head.last_seen_version if head else None,
            }
        )
    return out
