"""Query-level tracking: catching information that was added or removed, not just edited."""
from app.domain import reviews
from app.storage.models import Impact, QuerySnapshot

from .conftest import WS


def test_new_allergy_invalidates_a_summary_whose_records_never_changed(flow):
    summary = flow.draft(searches=[("AllergyIntolerance", {})])["artifact_id"]
    unrelated = flow.draft(reads=[("Observation", "OBS-30")])["artifact_id"]

    outcome = flow.change("add_allergy")["outcomes"][0]

    assert outcome["change_kind"] == "FIRST_SEEN"
    assert outcome["impacted_artifact_ids"] == [summary]
    impact = flow.rows(Impact, artifact_id=summary)[0]
    assert impact["reason_code"] == "QUERY_RESULT_SET_CHANGED"
    assert flow.state(summary)[0] == "STALE"
    assert flow.state(unrelated)[0] == "CURRENT"


def test_the_impact_says_which_record_was_added(flow, gw):
    summary = flow.draft(searches=[("AllergyIntolerance", {})])["artifact_id"]
    flow.change("add_allergy")
    with gw.ctx(WS, "test") as ctx:
        impact = reviews.get_impacts(ctx, artifact_id=summary)["impacts"][0]
    assert [m["resource_id"] for m in impact["query_change"]["added"]] == ["ALG-2"]
    assert impact["query_change"]["removed"] == [] and impact["query_change"]["modified"] == []


def test_retracted_allergy_invalidates_the_summary(flow):
    summary = flow.draft(searches=[("AllergyIntolerance", {})])["artifact_id"]
    flow.change("retract_allergy")
    assert flow.state(summary)[0] == "STALE"


def test_old_query_snapshot_is_superseded_not_overwritten(flow):
    flow.draft(searches=[("AllergyIntolerance", {})])
    flow.change("add_allergy")
    snapshots = sorted(flow.rows(QuerySnapshot), key=lambda q: q["seq"] if "seq" in q else q["created_at"])
    assert [q["status"] for q in snapshots] == ["SUPERSEDED", "CURRENT"]
    assert len(snapshots[0]["members"]) + 1 == len(snapshots[1]["members"])


def test_a_change_of_another_record_type_does_not_rerun_the_query(flow):
    summary = flow.draft(searches=[("AllergyIntolerance", {})])["artifact_id"]
    flow.change("correct_potassium")
    assert flow.state(summary)[0] == "CURRENT"
    assert [q["status"] for q in flow.rows(QuerySnapshot)] == ["CURRENT"]


def test_a_draft_written_after_the_change_starts_current(flow):
    flow.change("add_allergy")
    summary = flow.draft(searches=[("AllergyIntolerance", {})])
    assert summary["evidence_state"] == "CURRENT"
    assert summary["evidence_count"] == 2


def test_silent_addition_is_found_by_the_sweep_and_by_the_gate(flow, gw):
    from app.domain import changes

    swept = flow.draft(searches=[("AllergyIntolerance", {})])["artifact_id"]
    flow.change("add_allergy", notify=False)
    assert flow.state(swept)[0] == "CURRENT"  # nobody told the gateway
    with gw.ctx(WS, "polling-sweep") as ctx:
        summary = changes.sweep(ctx)
    assert swept in summary["impacted_artifact_ids"]
    assert flow.state(swept)[0] == "STALE"


def test_silent_addition_is_caught_at_the_delivery_gate(flow):
    summary = flow.draft(searches=[("AllergyIntolerance", {})])["artifact_id"]
    flow.approve(summary)
    flow.change("add_allergy", notify=False)
    assert "EVIDENCE_STALE" in flow.denied(summary)
    assert flow.state(summary)[0] == "STALE"
