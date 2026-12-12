"""The benchmark must count honestly: totals come from the case file, results from the run."""
import asyncio
import dataclasses
import json

import pytest

from app.benchmarks import sandcovery
from app.benchmarks.__main__ import render
from app.benchmarks.runner import _ratio, case_deliveries, run_suite
from app.config import load_settings


@pytest.fixture(scope="module")
def results():
    return run_suite(load_settings())


@pytest.fixture(scope="module")
def spec():
    path = load_settings().fixtures_dir / "scenarios" / "benchmark-cases.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_denominators_match_the_hand_written_ground_truth(results, spec):
    truths = [truth for case in spec["cases"] for truth in case["final"].values()]
    deliveries = [d["truth"] for case in spec["cases"] for d in case_deliveries(case)]
    for key in ("revoke", "refetch", "cached"):
        summary = results["summary"][key]
        assert summary["stale_outputs_detected"]["of"] == truths.count("stale")
        assert summary["unaffected_outputs_flagged"]["of"] == truths.count("current")
        assert summary["stale_deliveries_prevented"]["of"] == deliveries.count("stale")
        assert summary["safe_deliveries_released"]["of"] == deliveries.count("safe")
        assert summary["unverifiable_deliveries_held"]["of"] == deliveries.count("unverifiable")
    assert results["case_count"] == len(spec["cases"])


def test_cached_workflow_detects_nothing_and_costs_nothing_extra(results):
    cached = results["summary"]["cached"]
    assert cached["stale_outputs_detected"]["count"] == 0
    assert cached["stale_deliveries_prevented"]["count"] == 0
    assert cached["ehr_requests"]["added_vs_cached"] == 0
    assert cached["first_detection_point"]["never"] == cached["stale_outputs_detected"]["of"]


def test_revoke_catches_every_stale_output_and_delivers_no_stale_content(results):
    revoke = results["summary"]["revoke"]
    assert revoke["stale_outputs_detected"]["count"] == revoke["stale_outputs_detected"]["of"]
    assert revoke["stale_deliveries_prevented"]["count"] == revoke["stale_deliveries_prevented"]["of"]
    assert revoke["delivered_copies_followed_up"]["count"] == revoke["delivered_copies_followed_up"]["of"] > 0
    assert revoke["acted_upon_copies_escalated"]["count"] == revoke["acted_upon_copies_escalated"]["of"] > 0


def test_the_cases_where_refetching_is_not_enough(results):
    by_id = {case["id"]: case["results"] for case in results["cases"]}

    def released(case, workflow):
        return [d["released"] for d in by_id[case][workflow]["deliveries"]]

    assert released("undeclared-dependency", "refetch") == [True] and released("undeclared-dependency", "revoke") == [False]
    assert released("transitive-upstream", "refetch") == [True] and released("transitive-upstream", "revoke") == [False]
    assert by_id["delivered-then-corrected"]["refetch"]["outputs"][0]["follow_up"] is None
    assert by_id["delivered-then-corrected"]["revoke"]["outputs"][0]["follow_up"] == "notice"
    assert by_id["acted-upon-then-corrected"]["revoke"]["outputs"][0]["follow_up"] == "escalation"
    # Both check-at-delivery workflows catch a new allergy; only REVOKE knows before anyone asks.
    assert by_id["new-allergy"]["refetch"]["outputs"][0]["first_flagged"] == "at_delivery_gate"
    assert by_id["new-allergy"]["revoke"]["outputs"][0]["first_flagged"] == "on_change_notification"


def test_the_benchmark_reports_revokes_costs_too(results):
    revoke, refetch, cached = (results["summary"][k] for k in ("revoke", "refetch", "cached"))
    # More source requests than either baseline, and a known over-flag on the broad-query case.
    assert revoke["ehr_requests"]["total"] > refetch["ehr_requests"]["total"] > cached["ehr_requests"]["total"]
    assert revoke["unaffected_outputs_flagged"]["count"] >= 1
    broad = next(c for c in results["cases"] if c["id"] == "broad-query-unused-member")
    assert broad["results"]["revoke"]["deliveries"][0] == {"target": "potassium_note", "truth": "safe", "released": False}
    assert revoke["review_workload"]["reviews_opened_by_changes"] > 0


def test_duplicate_notifications_do_not_multiply_review_work(results):
    case = next(c for c in results["cases"] if c["id"] == "duplicate-and-late-notifications")
    assert case["results"]["revoke"]["review_workload"]["reviews_opened_by_changes"] == 1


def test_zero_denominators_are_reported_as_not_applicable():
    assert _ratio(0, 0) is None
    assert _ratio(1, 4) == 0.25


def test_results_are_labelled_and_renderable(results):
    assert "Not AI-generated" in results["label"]
    text = render(results)
    assert "N/A" in text  # baselines have no change-to-flag time
    assert "REVOKE gateway" in text and "Cached workflow" in text
    json.dumps(results)  # machine-readable


def test_sandcovery_is_reported_as_not_connected_without_a_key():
    settings = dataclasses.replace(load_settings(), sandcovery_api_key=None)
    status = sandcovery.status(settings)
    assert status["configured"] is False and "not connected" in status["message"]
    with pytest.raises(sandcovery.SandcoveryError, match="not connected"):
        asyncio.run(sandcovery.run(settings, "bench_test"))


def test_sandcovery_bundle_carries_no_secrets_or_databases():
    import io
    import tarfile

    with tarfile.open(fileobj=io.BytesIO(sandcovery._bundle()), mode="r:gz") as tar:
        names = tar.getnames()
    assert "backend/app/benchmarks/runner.py" in names and "fixtures/scenarios/benchmark-cases.json" in names
    assert not [n for n in names if n.endswith((".env", ".sqlite")) or "/var/" in n or "tests/" in n]
