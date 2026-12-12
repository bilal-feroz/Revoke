"""The flagship scenario and the state machine around it."""
import pytest

from app.domain import reviews
from app.domain.errors import DomainError
from app.storage.models import Impact, Review, SourceEvent

from .conftest import DISCHARGE, WS


def test_correction_invalidates_exactly_the_drafts_that_used_the_record(flow, trio):
    a, b, c = trio
    assert [flow.state(x)[0] for x in trio] == ["CURRENT", "CURRENT", "CURRENT"]

    outcome = flow.change("correct_potassium")["outcomes"][0]

    assert outcome["change_kind"] == "CORRECTED"
    assert set(outcome["impacted_artifact_ids"]) == {a, b}
    assert flow.state(a)[:2] == ("STALE", "REVIEW_REQUIRED")
    assert flow.state(b)[:2] == ("STALE", "REVIEW_REQUIRED")
    assert flow.state(c)[:2] == ("CURRENT", "DRAFT")


def test_impact_records_carry_the_reason_and_the_path(flow, trio):
    a, b, _c = trio
    flow.change("correct_potassium")
    impacts = {i["artifact_id"]: i for i in flow.rows(Impact)}
    assert impacts[a]["reason_code"] == "EVIDENCE_SUPERSEDED"
    assert impacts[a]["path"][0] == "Observation/OBS-17"
    assert impacts[a]["old_ref"] != impacts[a]["new_ref"]
    assert b in impacts


def test_draft_built_only_on_another_draft_goes_stale_with_it(flow):
    upstream = flow.draft(reads=[("Observation", "OBS-17")])["artifact_id"]
    downstream = flow.draft(reads=[("Observation", "OBS-30")], upstream=[upstream])["artifact_id"]
    further = flow.draft(reads=[("Observation", "OBS-30")], upstream=[downstream])["artifact_id"]

    flow.change("correct_potassium")

    reasons = {i["artifact_id"]: i["reason_code"] for i in flow.rows(Impact)}
    assert reasons[upstream] == "EVIDENCE_SUPERSEDED"
    assert reasons[downstream] == reasons[further] == "UPSTREAM_ARTIFACT_STALE"
    assert flow.state(further)[0] == "STALE"


def test_stale_draft_cannot_be_exported_or_approved(flow, trio):
    a, _b, _c = trio
    flow.change("correct_potassium")

    verdict = flow.validate(a, "export")
    assert verdict["permitted"] is False
    assert {"EVIDENCE_STALE", "EVIDENCE_SUPERSEDED"} <= set(verdict["reason_codes"])
    assert flow.validate(a, "review_preview")["permitted"] is True  # history stays readable, labelled

    with pytest.raises(DomainError) as caught:
        flow.approve(a)
    assert caught.value.code == "STALE_EVIDENCE_CANNOT_BE_APPROVED"
    assert flow.state(a)[:2] == ("STALE", "REVIEW_REQUIRED")


def test_stale_never_becomes_current_again_only_a_new_revision_does(flow, trio):
    a, _b, c = trio
    flow.change("correct_potassium")
    flow.validate(a, "export", refresh=True)
    assert flow.state(a)[0] == "STALE"

    replacement = flow.draft(**DISCHARGE, prior=a)
    a2 = replacement["artifact_id"]
    assert replacement["revision"] == 2 and replacement["supersedes_artifact_id"] == a
    assert flow.state(a)[0] == "SUPERSEDED"
    assert flow.state(a2)[:2] == ("CURRENT", "REVIEW_REQUIRED")  # never auto-approved

    assert "REVIEW_NOT_APPROVED" in flow.denied(a2)
    flow.approve(a2)
    released = flow.deliver(a2)
    assert released["receipt"] and released["revision"] == 2
    assert "ARTIFACT_SUPERSEDED" in flow.denied(a)
    assert flow.state(c)[:2] == ("CURRENT", "DRAFT")  # untouched throughout


def test_replacing_a_draft_closes_its_review_and_flags_what_was_built_on_it(flow, trio):
    a, b, _c = trio
    flow.change("correct_potassium")
    a2 = flow.draft(**DISCHARGE, prior=a)["artifact_id"]

    by_artifact = {}
    for review in flow.rows(Review):
        by_artifact.setdefault(review["artifact_id"], []).append(review)
    assert [r["disposition"] for r in by_artifact[a]] == ["REPLACED"]
    assert [(r["kind"], r["state"]) for r in by_artifact[a2]] == [("REPLACEMENT_APPROVAL", "OPEN")]
    assert flow.state(b)[0] == "STALE"  # the handover was built on revision 1

    with pytest.raises(DomainError) as caught:
        flow.draft(**DISCHARGE, prior=a)
    assert caught.value.code == "CONFLICT"  # revision 1 already has a successor


def test_approval_is_withdrawn_when_evidence_changes(flow, trio):
    a, _b, _c = trio
    flow.approve(a)
    assert flow.state(a)[:2] == ("CURRENT", "APPROVED")
    flow.change("correct_potassium")
    assert flow.state(a)[:2] == ("STALE", "REVIEW_REQUIRED")
    assert {"EVIDENCE_STALE", "REVIEW_NOT_APPROVED"} <= set(flow.denied(a))


def test_rejected_draft_cannot_be_delivered(flow, gw, trio):
    _a, _b, c = trio
    with gw.ctx(WS, "dr-test") as ctx:
        from app.domain import changes

        review_id = reviews.get_or_create_review(ctx, changes.get_artifact(ctx, c)).review_id
    with gw.ctx(WS, "dr-test") as ctx:
        reviews.decide(ctx, review_id, "reject", "dr-test", "not needed")
    assert flow.state(c)[1] == "REJECTED"
    assert "REVIEW_REJECTED" in flow.denied(c)


def test_review_packet_explains_what_changed(flow, gw, trio):
    a, _b, _c = trio
    flow.change("correct_potassium")
    with gw.ctx(WS, "dr-test") as ctx:
        packet = reviews.review_packet(ctx, a)
    assert packet["can_approve"] is False
    assert packet["artifact"]["content_label"] == "STALE_HISTORICAL_CONTENT"
    changed = {d["path"]: (d["old"], d["new"]) for d in packet["impacts"][0]["diff"]}
    assert changed["value.value"] == ("6.8", "4.1")


def test_unrelated_and_metadata_only_changes_touch_nothing(flow, trio):
    a, b, c = trio
    assert flow.change("touch_potassium_metadata")["outcomes"][0]["changed"] is False
    assert flow.change("correct_other_patient_glucose")["outcomes"][0]["impacted_artifact_ids"] == []
    assert [flow.state(x)[0] for x in (a, b, c)] == ["CURRENT"] * 3
    assert flow.rows(Impact) == []

    flow.change("correct_hemoglobin")
    assert [flow.state(x)[0] for x in (a, b, c)] == ["CURRENT", "CURRENT", "STALE"]


def test_withdrawn_record_invalidates_and_cannot_be_drafted_from(flow):
    draft = flow.draft(reads=[("Observation", "OBS-22")])["artifact_id"]
    outcome = flow.change("withdraw_sodium")["outcomes"][0]
    assert outcome["change_kind"] == "WITHDRAWN"
    assert flow.rows(Impact, artifact_id=draft)[0]["reason_code"] == "EVIDENCE_WITHDRAWN"
    with pytest.raises(DomainError) as caught:
        flow.draft(reads=[("Observation", "OBS-22")])
    assert caught.value.code == "WITHDRAWN_SOURCE"


def test_two_changes_to_one_draft_open_one_review(flow):
    a = flow.draft(**DISCHARGE)["artifact_id"]
    flow.change("correct_potassium")
    flow.change("amend_report")
    assert len(flow.rows(Impact, artifact_id=a)) == 2
    assert [r["state"] for r in flow.rows(Review, artifact_id=a)] == ["OPEN"]
    assert len(flow.rows(SourceEvent)) >= 2
