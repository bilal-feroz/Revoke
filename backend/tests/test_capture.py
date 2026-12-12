"""Automatic dependency capture: the gateway, not the agent, decides what a draft depends on."""
import uuid

import pytest

from app.domain import artifacts, evidence
from app.domain.errors import DomainError
from app.storage.models import Dependency

from .conftest import ENCOUNTER, PATIENT, WS


def begin(gw, patient=PATIENT, encounter=ENCOUNTER):
    with gw.ctx(WS, "agent-x") as ctx:
        return evidence.begin_run(ctx, patient, encounter, "agent-x", "test-purpose", "fixture")["run_id"]


def read(gw, run_id, rtype, rid):
    with gw.ctx(WS, "agent-x") as ctx:
        return evidence.read_evidence(ctx, run_id, rtype, rid)


def register(gw, run_id, **kwargs):
    with gw.ctx(WS, "agent-x") as ctx:
        return artifacts.register_artifact(ctx, run_id, "test_draft", kwargs.pop("text", "draft text"),
                                           kwargs.pop("key", f"idem-{uuid.uuid4().hex}"), **kwargs)


def refusal(fn, *args, **kwargs):
    with pytest.raises(DomainError) as caught:
        fn(*args, **kwargs)
    return caught.value


def test_dependencies_come_from_the_read_ledger_with_nothing_declared(gw, flow):
    run_id = begin(gw)
    handles = [read(gw, run_id, "Observation", rid) for rid in ("OBS-17", "OBS-18")]
    registered = register(gw, run_id)  # the agent declares nothing at all

    edges = flow.rows(Dependency, artifact_id=registered["artifact_id"])
    assert {e["evidence_id"] for e in edges} == {h["evidence_id"] for h in handles}
    assert {e["origin"] for e in edges} == {"AUTO_CAPTURED"}


def test_evidence_the_agent_forgot_to_declare_is_attached_and_flagged(gw, flow):
    run_id = begin(gw)
    potassium = read(gw, run_id, "Observation", "OBS-17")
    creatinine = read(gw, run_id, "Observation", "OBS-18")
    registered = register(gw, run_id, declared_evidence_ids=[creatinine["evidence_id"]])

    assert potassium["evidence_id"] in {d["ref"] for d in registered["dependencies"]}
    assert any("not declared" in warning for warning in registered["_warnings"])
    # ...and the forgotten record still invalidates the draft.
    flow.change("correct_potassium")
    assert flow.state(registered["artifact_id"])[0] == "STALE"


def test_search_results_and_the_query_itself_are_captured(gw, flow):
    run_id = begin(gw)
    with gw.ctx(WS, "agent-x") as ctx:
        found = evidence.search_evidence(ctx, run_id, "AllergyIntolerance", {})
    registered = register(gw, run_id)
    refs = {(d["type"], d["ref"]) for d in registered["dependencies"]}
    assert ("QUERY", found["query_id"]) in refs
    assert all(("EVIDENCE", r["evidence_id"]) in refs for r in found["records"])


def test_reading_another_draft_makes_it_an_upstream_dependency(gw, flow):
    upstream = flow.draft(reads=[("Observation", "OBS-17")])["artifact_id"]
    run_id = begin(gw)
    with gw.ctx(WS, "agent-x") as ctx:
        evidence.read_artifact(ctx, run_id, upstream)
    registered = register(gw, run_id)
    assert {"type": "ARTIFACT", "ref": upstream, "origin": "AUTO_CAPTURED"} in registered["dependencies"]


def test_a_handle_the_server_never_issued_is_refused(gw):
    run_id = begin(gw)
    read(gw, run_id, "Observation", "OBS-17")
    error = refusal(register, gw, run_id, declared_evidence_ids=["ev_fabricated0001"])
    assert error.code == "INVALID_EVIDENCE"


def test_a_run_with_no_reads_cannot_register_anything(gw):
    error = refusal(register, gw, begin(gw))
    assert error.code == "MISSING_DEPENDENCIES"


def test_a_record_of_another_patient_cannot_be_read_in_this_run(gw):
    error = refusal(read, gw, begin(gw), "Observation", "OBS-90")
    assert error.code == "SCOPE_MISMATCH"


def test_evidence_of_another_patient_cannot_be_declared(gw):
    other_run = begin(gw, patient="SYN-205", encounter="ENC-9002")
    foreign = read(gw, other_run, "Observation", "OBS-90")
    run_id = begin(gw)
    read(gw, run_id, "Observation", "OBS-17")
    error = refusal(register, gw, run_id, declared_evidence_ids=[foreign["evidence_id"]])
    assert error.code == "CROSS_SCOPE_DEPENDENCY"


def test_an_exclusion_needs_a_reason_and_is_then_honoured(gw, flow):
    run_id = begin(gw)
    potassium = read(gw, run_id, "Observation", "OBS-17")
    read(gw, run_id, "Observation", "OBS-18")
    too_short = refusal(register, gw, run_id, exclusions=[{"evidence_id": potassium["evidence_id"], "reason": "no"}])
    assert too_short.code == "INVALID_INPUT"

    registered = register(gw, run_id, exclusions=[{"evidence_id": potassium["evidence_id"], "reason": "opened by mistake, not used"}])
    assert potassium["evidence_id"] not in {d["ref"] for d in registered["dependencies"]}
    flow.change("correct_potassium")
    assert flow.state(registered["artifact_id"])[0] == "CURRENT"


def test_a_run_produces_one_artifact_and_then_closes(gw):
    run_id = begin(gw)
    read(gw, run_id, "Observation", "OBS-17")
    register(gw, run_id)
    assert refusal(register, gw, run_id).code == "RUN_CLOSED"
    assert refusal(read, gw, run_id, "Observation", "OBS-18").code == "RUN_CLOSED"


def test_registration_is_idempotent_on_its_key(gw):
    run_id = begin(gw)
    read(gw, run_id, "Observation", "OBS-17")
    first = register(gw, run_id, key="idem-fixed-key-1", text="same text")
    again = register(gw, run_id, key="idem-fixed-key-1", text="same text")
    assert again["artifact_id"] == first["artifact_id"] and again["idempotent_replay"] is True

    other_run = begin(gw)
    read(gw, other_run, "Observation", "OBS-18")
    assert refusal(register, gw, other_run, key="idem-fixed-key-1", text="different").code == "CONFLICT"


def test_unknown_run_and_unknown_record(gw):
    assert refusal(read, gw, "run_doesnotexist", "Observation", "OBS-17").code == "RUN_NOT_FOUND"
    assert refusal(read, gw, begin(gw), "Observation", "OBS-404").code == "RESOURCE_NOT_FOUND"
    assert refusal(read, gw, begin(gw), "MedicationRequest", "MR-1").code == "UNSUPPORTED_RESOURCE"


def test_a_draft_cannot_be_replaced_by_something_built_on_itself(gw, flow):
    a = flow.draft(reads=[("Observation", "OBS-17")])["artifact_id"]
    b = flow.draft(reads=[("Observation", "OBS-18")], upstream=[a])["artifact_id"]
    with pytest.raises(DomainError) as caught:
        flow.draft(reads=[("Observation", "OBS-17")], upstream=[b], prior=a)
    assert caught.value.code == "CYCLE"
