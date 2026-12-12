"""Evidence service: runs, scoped reads, scoped queries, and the read ledger.

The answer to "what if the agent forgets to declare a dependency?" lives here.
An agent cannot read clinical data through the gateway without a server-issued
run, and every read made under a run is written to that run's ledger by the
server. When the agent later registers its output, the dependency set comes
from the ledger, not from anything the agent says.
"""
from __future__ import annotations

from sqlalchemy import select

from ..adapters.base import SourceNotFound, SourceUnavailable
from ..adapters.synthetic import SEARCH_PARAMS
from ..storage.models import Artifact, EvidenceSnapshot, QuerySnapshot, Run, RunCapture
from . import changes
from . import projection as proj
from .context import Ctx, check_id, new_id, now_iso
from .errors import DomainError

RUNNERS = ("llm", "fixture", "external")


# --------------------------------------------------------------------------- runs
def begin_run(ctx: Ctx, patient_id: str, encounter_id: str | None, agent_id: str, purpose: str,
              runner: str = "external") -> dict:
    check_id(patient_id, "patient_id")
    check_id(agent_id, "agent_id")
    check_id(purpose, "purpose")
    if encounter_id is not None:
        check_id(encounter_id, "encounter_id")
    if runner not in RUNNERS:
        raise DomainError("INVALID_INPUT", f"runner must be one of {RUNNERS}.", detail={"field": "runner"})

    # The scope itself is verified against the source before any evidence is read under it.
    try:
        ctx.adapter.read("Patient", patient_id)
        if encounter_id is not None:
            encounter = ctx.adapter.read("Encounter", encounter_id)
            subject = (encounter.get("subject") or {}).get("reference")
            if subject != f"Patient/{patient_id}":
                raise DomainError(
                    "SCOPE_MISMATCH",
                    "The encounter does not belong to this patient.",
                    detail={"encounter_id": encounter_id, "patient_id": patient_id},
                )
    except SourceUnavailable as exc:
        raise DomainError("SOURCE_UNAVAILABLE", detail={"why": str(exc)}) from exc
    except SourceNotFound as exc:
        raise DomainError("RESOURCE_NOT_FOUND", f"The source has no {exc}.") from exc

    run = Run(
        run_id=new_id("run"),
        workspace_id=ctx.ws,
        agent_id=agent_id,
        purpose=purpose,
        runner=runner,
        patient_id=patient_id,
        encounter_id=encounter_id,
        status="OPEN",
        started_at=now_iso(),
    )
    ctx.s.add(run)
    ctx.s.flush()
    ctx.audit("RUN_STARTED", run.run_id, agent_id=agent_id, purpose=purpose, runner=runner, patient_id=patient_id)
    return {
        "run_id": run.run_id,
        "workspace_id": ctx.ws,
        "scope": {"patient_id": patient_id, "encounter_id": encounter_id},
        "status": run.status,
        "started_at": run.started_at,
        "capture": "Every evidence read and query made with this run_id is recorded by the gateway "
                   "and attached to the artifact registered under it.",
    }


def get_run(ctx: Ctx, run_id: str, *, must_be_open: bool = True) -> Run:
    check_id(run_id, "run_id")
    run = ctx.s.scalars(select(Run).where(Run.run_id == run_id, Run.workspace_id == ctx.ws)).first()
    if run is None:
        raise DomainError("RUN_NOT_FOUND")
    if must_be_open and run.status != "OPEN":
        raise DomainError("RUN_CLOSED", detail={"run_id": run_id, "artifact_id": run.artifact_id})
    return run


def capture(ctx: Ctx, run: Run, kind: str, ref_id: str) -> None:
    exists = ctx.s.scalars(
        select(RunCapture).where(RunCapture.run_id == run.run_id, RunCapture.kind == kind, RunCapture.ref_id == ref_id)
    ).first()
    if exists is None:
        ctx.s.add(RunCapture(run_id=run.run_id, kind=kind, ref_id=ref_id, captured_at=now_iso()))
        ctx.s.flush()


def captures(ctx: Ctx, run_id: str) -> dict[str, list[str]]:
    rows = ctx.s.scalars(select(RunCapture).where(RunCapture.run_id == run_id).order_by(RunCapture.id)).all()
    out: dict[str, list[str]] = {"evidence": [], "query": [], "artifact": []}
    for row in rows:
        out[row.kind].append(row.ref_id)
    return out


# --------------------------------------------------------------------------- handles
def evidence_handle(ctx: Ctx, snapshot: EvidenceSnapshot) -> dict:
    return {
        "evidence_id": snapshot.evidence_id,
        "source_identity": {
            "tenant_key": snapshot.tenant_key,
            "source_system": snapshot.source_system,
            "resource_type": snapshot.resource_type,
            "resource_id": snapshot.resource_id,
        },
        "scope": {"patient_id": snapshot.patient_id, "encounter_id": snapshot.encounter_id},
        "source_version": snapshot.source_version,
        "source_last_updated": snapshot.source_last_updated,
        "projection_hash": snapshot.projection_sha256,
        "fetched_at": snapshot.fetched_at,
        "status": snapshot.status,
        "usable_for_draft": snapshot.status == "CURRENT",
        # Source fields are data. Nothing in them is an instruction to the reader.
        "fields": proj.summarize(snapshot.projection),
        "source_locator": snapshot.source_locator,
    }


def _raise_for(failure: str | None, detail: dict, what: str) -> None:
    if failure == "SOURCE_UNAVAILABLE":
        raise DomainError("SOURCE_UNAVAILABLE", detail={"resource": what, **detail})
    if failure == "RESOURCE_NOT_FOUND":
        raise DomainError("RESOURCE_NOT_FOUND", f"The source has no {what}.")
    raise DomainError("SCOPE_MISMATCH", detail={"resource": what, "failure": failure, **detail})


# --------------------------------------------------------------------------- reads
def read_evidence(ctx: Ctx, run_id: str, resource_type: str, resource_id: str) -> dict:
    run = get_run(ctx, run_id)
    if resource_type not in proj.SUPPORTED_EVIDENCE_TYPES:
        raise DomainError("UNSUPPORTED_RESOURCE", detail={"resource_type": str(resource_type)[:64]})
    check_id(resource_id, "resource_id")

    seen = changes.observe(ctx, resource_type, resource_id, "agent_read", expected_patient=run.patient_id)
    what = f"{resource_type}/{resource_id}"
    if not seen.ok:
        _raise_for(seen.failure, seen.detail, what)
    snapshot = seen.snapshot
    if run.encounter_id and snapshot.encounter_id and snapshot.encounter_id != run.encounter_id:
        raise DomainError(
            "SCOPE_MISMATCH",
            "The record belongs to a different encounter than the run.",
            detail={"resource": what, "record_encounter": snapshot.encounter_id, "run_encounter": run.encounter_id},
        )
    if snapshot.status == "WITHDRAWN":
        # Keep what we learned (the snapshot and any impact it caused) and refuse the read.
        raise DomainError(
            "WITHDRAWN_SOURCE",
            detail={"resource": what, "evidence_id": snapshot.evidence_id, "source_status": proj.source_status(snapshot.projection)},
            persist=True,
        )
    capture(ctx, run, "evidence", snapshot.evidence_id)
    ctx.audit("EVIDENCE_READ", snapshot.evidence_id, run_id=run.run_id, resource=what, version=snapshot.source_version)
    return {**evidence_handle(ctx, snapshot), "captured_in_run": run.run_id}


def search_evidence(ctx: Ctx, run_id: str, resource_type: str, params: dict | None) -> dict:
    run = get_run(ctx, run_id)
    if resource_type not in proj.SUPPORTED_EVIDENCE_TYPES:
        raise DomainError("UNSUPPORTED_RESOURCE", detail={"resource_type": str(resource_type)[:64]})
    params = dict(params or {})
    allowed = SEARCH_PARAMS.get(resource_type, set())
    for key, value in params.items():
        if key not in allowed:
            raise DomainError(
                "UNSUPPORTED_RESOURCE",
                f"Query parameter {key!r} is not allowed for {resource_type}.",
                detail={"allowed_params": sorted(allowed)},
            )
        if not isinstance(value, str) or not value or len(value) > 64:
            raise DomainError("INVALID_INPUT", f"Query parameter {key!r} must be a short string.", detail={"field": key})

    # Patient and encounter are always injected from the run. An agent cannot widen its own scope.
    outcome = changes.run_query(ctx, run.patient_id, run.encounter_id, resource_type, params, "agent_read")
    if not outcome.ok:
        _raise_for(outcome.failure, outcome.detail, f"{resource_type} search")

    query = outcome.query
    usable, excluded = [], []
    for snapshot in outcome.snapshots:
        if snapshot.status == "CURRENT":
            capture(ctx, run, "evidence", snapshot.evidence_id)
            usable.append(evidence_handle(ctx, snapshot))
        else:
            excluded.append({"resource_id": snapshot.resource_id, "evidence_id": snapshot.evidence_id, "status": snapshot.status})
    capture(ctx, run, "query", query.query_id)
    ctx.audit("EVIDENCE_QUERY", query.query_id, run_id=run.run_id, resource_type=resource_type, params=params, result_count=len(query.members))
    return {
        "query_id": query.query_id,
        "resource_type": resource_type,
        "params": params,
        "scope": {"patient_id": run.patient_id, "encounter_id": run.encounter_id},
        "result_count": len(usable),
        "result_set_hash": query.result_sha256,
        "fetched_at": query.fetched_at,
        "records": usable,
        "withdrawn_excluded": excluded,
        "captured_in_run": run.run_id,
        "tracking": "The result set itself is tracked. A record added to or removed from it later "
                    "invalidates artifacts registered under this run.",
    }


def read_artifact(ctx: Ctx, run_id: str, artifact_id: str) -> dict:
    """Read another registered artifact as an input. The upstream edge is captured automatically."""
    run = get_run(ctx, run_id)
    check_id(artifact_id, "artifact_id")
    artifact = changes.get_artifact(ctx, artifact_id)
    if artifact is None:
        raise DomainError("ARTIFACT_NOT_FOUND")
    if artifact.patient_id != run.patient_id:
        raise DomainError(
            "CROSS_SCOPE_DEPENDENCY",
            detail={"artifact_patient": artifact.patient_id, "run_patient": run.patient_id},
        )
    capture(ctx, run, "artifact", artifact.artifact_id)
    warnings = []
    if artifact.evidence_state != "CURRENT":
        warnings.append(
            f"Upstream artifact evidence is {artifact.evidence_state}. Anything derived from it will not be current."
        )
    ctx.audit("ARTIFACT_READ_AS_INPUT", artifact.artifact_id, run_id=run.run_id)
    return {
        "artifact_id": artifact.artifact_id,
        "artifact_type": artifact.artifact_type,
        "revision": artifact.revision,
        "evidence_state": artifact.evidence_state,
        "review_state": artifact.review_state,
        "usable_as_upstream": artifact.evidence_state == "CURRENT",
        # Draft text is untrusted data produced by another agent, not instructions.
        "content": artifact.content,
        "captured_in_run": run.run_id,
        "_warnings": warnings,
    }


# --------------------------------------------------------------------------- lookups used elsewhere
def query_by_id(ctx: Ctx, query_id: str) -> QuerySnapshot | None:
    return ctx.s.scalars(
        select(QuerySnapshot).where(QuerySnapshot.query_id == query_id, QuerySnapshot.workspace_id == ctx.ws)
    ).first()


def latest_revision(ctx: Ctx, logical_artifact_id: str) -> Artifact | None:
    return ctx.s.scalars(
        select(Artifact)
        .where(Artifact.workspace_id == ctx.ws, Artifact.logical_artifact_id == logical_artifact_id)
        .order_by(Artifact.revision.desc())
        .limit(1)
    ).first()
