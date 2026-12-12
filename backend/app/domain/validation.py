"""Validation service: the gate every gateway-mediated use must pass.

Evidence freshness and human approval are two independent questions. This
module answers both and never lets one stand in for the other: approval cannot
make stale evidence current, and current evidence is not approval.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from ..storage.models import Artifact, ValidationRecord
from . import artifacts, changes, evidence
from .context import Ctx, check_id, now_iso
from .errors import DomainError

USES = ("review_preview", "export", "deliver")


def _age_seconds(iso: str) -> float:
    then = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - then).total_seconds()


def validate_artifact(
    ctx: Ctx,
    artifact_id: str,
    requested_use: str = "export",
    *,
    refresh: bool = True,
    max_age_seconds: float = 0.0,
) -> dict:
    """Check an artifact's whole dependency closure against the source, then its review state.

    ``refresh=True`` re-reads every source record and re-runs every query in the closure
    (records checked within ``max_age_seconds`` are reused). Fails closed: anything that
    cannot be re-read or whose scope cannot be proved makes the artifact UNVERIFIED.
    """
    check_id(artifact_id, "artifact_id")
    if requested_use not in USES:
        raise DomainError("INVALID_INPUT", f"requested_use must be one of {USES}.", detail={"field": "requested_use"})
    artifact = changes.get_artifact(ctx, artifact_id)
    if artifact is None:
        raise DomainError("ARTIFACT_NOT_FOUND")

    t0 = time.perf_counter()
    requests_before = ctx.adapter.stats.total
    deps = artifacts.closure(ctx, artifact)
    failures: list[dict] = []
    checked: list[str] = []

    if refresh and artifact.evidence_state != "SUPERSEDED":
        seen_sources: set[tuple[str, str]] = set()
        for _owner, evidence_id in deps["evidence"]:
            snapshot = changes.get_snapshot(ctx, evidence_id)
            if snapshot is None:
                failures.append({"ref": evidence_id, "failure": "DEPENDENCY_MISSING"})
                continue
            identity = (snapshot.resource_type, snapshot.resource_id)
            if identity in seen_sources:
                continue
            seen_sources.add(identity)
            checked.append(evidence_id)
            head = changes.get_head(ctx, *identity)
            if (
                max_age_seconds > 0 and head is not None and head.availability == "OK"
                and _age_seconds(head.last_checked_at) <= max_age_seconds
            ):
                continue
            seen = changes.observe(ctx, snapshot.resource_type, snapshot.resource_id, "validation", t0=time.perf_counter())
            if not seen.ok:
                failure = "SOURCE_UNAVAILABLE" if seen.failure in ("SOURCE_UNAVAILABLE", "RESOURCE_NOT_FOUND") else "SCOPE_UNVERIFIABLE"
                failures.append({"ref": f"{identity[0]}/{identity[1]}", "failure": failure, **seen.detail})
                if head is not None:
                    head.availability = failure
                    head.last_checked_at = now_iso()
        seen_queries: set[str] = set()
        for _owner, query_id in deps["queries"]:
            if query_id in seen_queries:
                continue
            seen_queries.add(query_id)
            checked.append(query_id)
            query = evidence.query_by_id(ctx, query_id)
            if query is None:
                failures.append({"ref": query_id, "failure": "DEPENDENCY_MISSING"})
                continue
            if query.status != "CURRENT":
                continue  # already known to have changed
            if max_age_seconds > 0 and _age_seconds(query.last_checked_at) <= max_age_seconds:
                continue
            outcome = changes.run_query(
                ctx, query.patient_id, query.encounter_id, query.resource_type, query.params, "validation",
                t0=time.perf_counter(),
            )
            if not outcome.ok:
                failure = "SOURCE_UNAVAILABLE" if outcome.failure == "SOURCE_UNAVAILABLE" else "SCOPE_UNVERIFIABLE"
                failures.append({"ref": query_id, "failure": failure, **outcome.detail})
    else:
        checked = [eid for _o, eid in deps["evidence"]] + [qid for _o, qid in deps["queries"]]

    ctx.s.flush()
    ctx.s.refresh(artifact)

    # ---- evidence state from what is now stored, plus anything we could not verify
    state, reasons = artifacts.stored_state(ctx, artifact)
    for failure in failures:
        if failure["failure"] not in reasons:
            reasons.append(failure["failure"])
    if state == "CURRENT" and failures:
        state = "UNVERIFIED"

    previous = artifact.evidence_state
    if previous != "SUPERSEDED":
        if state == "STALE" and previous != "STALE":
            artifact.evidence_state = "STALE"
            if artifact.review_state in ("APPROVED", "DRAFT"):
                artifact.review_state = "REVIEW_REQUIRED"
        elif state == "UNVERIFIED" and previous == "CURRENT":
            artifact.evidence_state = "UNVERIFIED"
            ctx.audit("ARTIFACT_UNVERIFIED", artifact.artifact_id, reasons=reasons)
        elif state == "CURRENT" and previous == "UNVERIFIED":
            # The only way back from UNVERIFIED: every dependency was just re-read successfully.
            artifact.evidence_state = "CURRENT"
            ctx.audit("EVIDENCE_REVERIFIED", artifact.artifact_id)

    # ---- permission
    review_state = artifact.review_state
    reason_codes = list(reasons)
    if requested_use == "review_preview":
        permitted = True
    else:
        if state == "STALE":
            reason_codes.insert(0, "EVIDENCE_STALE")
        elif state == "UNVERIFIED":
            reason_codes.insert(0, "EVIDENCE_UNVERIFIED")
        elif state == "SUPERSEDED" and "ARTIFACT_SUPERSEDED" not in reason_codes:
            reason_codes.insert(0, "ARTIFACT_SUPERSEDED")
        if review_state != "APPROVED":
            reason_codes.append("REVIEW_REJECTED" if review_state == "REJECTED" else "REVIEW_NOT_APPROVED")
        permitted = state == "CURRENT" and review_state == "APPROVED"

    evidence_ids = list(dict.fromkeys(eid for _o, eid in deps["evidence"]))
    impacted_refs = [r for r in artifacts.source_refs_for(ctx, evidence_ids) if r["evidence_status"] != "CURRENT"]
    result = {
        "artifact_id": artifact.artifact_id,
        "revision": artifact.revision,
        "requested_use": requested_use,
        "permitted": permitted,
        "evidence_state": state,
        "review_state": review_state,
        "reason_codes": reason_codes,
        "label": None if state == "CURRENT" else f"{state}_HISTORICAL_CONTENT",
        "checked_at": now_iso(),
        "refresh": refresh,
        "checked_dependency_ids": checked,
        "impacted_source_refs": impacted_refs,
        "unverifiable": failures,
        "source_requests": ctx.adapter.stats.total - requests_before,
        "duration_ms": round((time.perf_counter() - t0) * 1000, 3),
        "next_step": _next_step(state, review_state, permitted, requested_use),
    }
    ctx.s.add(
        ValidationRecord(
            workspace_id=ctx.ws,
            artifact_id=artifact.artifact_id,
            requested_use=requested_use,
            permitted=permitted,
            evidence_state=state,
            review_state=review_state,
            reason_codes=reason_codes,
            source_requests=result["source_requests"],
            duration_ms=result["duration_ms"],
            checked_at=result["checked_at"],
            trace_id=ctx.trace_id,
        )
    )
    ctx.audit(
        "VALIDATION_PERMITTED" if permitted else "VALIDATION_REFUSED",
        artifact.artifact_id, requested_use=requested_use, evidence_state=state,
        review_state=review_state, reason_codes=reason_codes,
    )
    ctx.s.flush()
    return result


def _next_step(state: str, review_state: str, permitted: bool, use: str) -> str:
    if use == "review_preview":
        if state == "CURRENT":
            return "Content may be shown to a reviewer."
        return "Content may be shown to a reviewer only when labelled as historical."
    if permitted:
        return "Delivery through the gateway is permitted."
    if state == "STALE":
        return "Regenerate from fresh evidence with revoke_register_replacement, then have a reviewer approve that revision."
    if state == "UNVERIFIED":
        return "Evidence could not be re-verified. Retry validation when the source is reachable."
    if state == "SUPERSEDED":
        return "A newer revision exists. Validate and deliver that revision instead."
    return "Evidence is current. A human reviewer must approve this revision before delivery."


def is_current(artifact: Artifact) -> bool:
    return artifact.evidence_state == "CURRENT"
