"""The validation gate, delivery receipts, and what happens to copies that already left."""
import pytest

from app.domain import changes, delivery
from app.domain.errors import DomainError
from app.storage.models import Delivery, Notice, ValidationRecord

from .conftest import DISCHARGE, WS


@pytest.fixture()
def approved(flow):
    artifact_id = flow.draft(**DISCHARGE)["artifact_id"]
    flow.approve(artifact_id)
    return artifact_id


def receipt_check(gw, released, receipt=None, content_sha256=None):
    with gw.ctx(WS, "delivery-sink") as ctx:
        return delivery.check_receipt(ctx, released["delivery_id"], receipt or released["receipt"], content_sha256)


def test_unreviewed_draft_is_not_delivered(flow):
    draft = flow.draft(**DISCHARGE)["artifact_id"]
    assert flow.denied(draft) == ["REVIEW_NOT_APPROVED"]
    assert flow.rows(Delivery) == []


def test_current_and_approved_is_delivered_with_a_verifiable_receipt(flow, gw, approved):
    released = flow.deliver(approved)
    assert flow.state(approved) == ("CURRENT", "APPROVED", "DELIVERED")

    assert receipt_check(gw, released)["accept"] is True
    assert receipt_check(gw, released, content_sha256=released["content_sha256"])["accept"] is True
    forged = receipt_check(gw, released, receipt="A" * 43)
    assert forged["signature_valid"] is False and forged["accept"] is False
    tampered = receipt_check(gw, released, content_sha256="0" * 64)
    assert tampered["content_matches"] is False and tampered["accept"] is False


def test_every_gate_decision_is_recorded(flow, approved):
    flow.deliver(approved)
    flow.change("correct_potassium")
    flow.denied(approved)
    records = flow.rows(ValidationRecord, artifact_id=approved)
    assert [r["permitted"] for r in records if r["requested_use"] == "deliver"] == [True, False]


def test_delivered_copy_gets_a_notice_when_its_evidence_changes(flow, gw, approved):
    released = flow.deliver(approved)
    flow.change("correct_potassium")

    notices = flow.rows(Notice, artifact_id=approved)
    assert [(n["kind"], n["state"], n["assigned_role"]) for n in notices] == [("RECIPIENT_NOTICE", "OPEN", "ward-clinician")]
    check = receipt_check(gw, released)
    assert check["revoked"] is True and check["accept"] is False
    assert check["open_notice_ids"] == [notices[0]["notice_id"]]

    with gw.ctx(WS, "dr-test") as ctx:
        acknowledged = delivery.acknowledge_notice(ctx, notices[0]["notice_id"], "dr-test", "recipient informed")
    assert acknowledged["state"] == "ACKNOWLEDGED"
    assert flow.rows(Notice, artifact_id=approved)[0]["acknowledged_by"] == "dr-test"
    assert flow.state(approved)[0] == "STALE"  # acknowledging does not make it current


def test_acted_upon_copy_is_escalated_not_just_noticed(flow, gw, approved):
    released = flow.deliver(approved)
    with gw.ctx(WS, "receiving-system") as ctx:
        delivery.record_acted_upon(ctx, released["delivery_id"], "receiving-system")
    assert flow.state(approved)[2] == "ACTED_UPON"

    flow.change("correct_potassium")
    notice = flow.rows(Notice, artifact_id=approved)[0]
    assert (notice["kind"], notice["assigned_role"]) == ("ESCALATION", changes.ESCALATION_ROLE)


def test_notice_becomes_an_escalation_if_the_copy_is_acted_upon_afterwards(flow, gw, approved):
    released = flow.deliver(approved)
    flow.change("correct_potassium")
    assert flow.rows(Notice, artifact_id=approved)[0]["kind"] == "RECIPIENT_NOTICE"
    with gw.ctx(WS, "receiving-system") as ctx:
        delivery.record_acted_upon(ctx, released["delivery_id"], "receiving-system")
    assert flow.rows(Notice, artifact_id=approved)[0]["kind"] == "ESCALATION"


def test_two_changes_after_delivery_raise_two_notices_one_per_event(flow, approved):
    flow.deliver(approved)
    flow.change("correct_potassium")
    flow.change("amend_report")
    flow.change("amend_report")  # replaying the same chart state changes nothing
    assert len(flow.rows(Notice, artifact_id=approved)) == 2


def test_outage_fails_closed_and_recovers_without_a_new_revision(flow, approved):
    flow.fault("hospital_unavailable", True)
    reasons = flow.denied(approved)
    assert "EVIDENCE_UNVERIFIED" in reasons and "SOURCE_UNAVAILABLE" in reasons
    assert flow.state(approved)[:2] == ("UNVERIFIED", "APPROVED")  # nothing was shown to be wrong

    flow.fault("hospital_unavailable", False)
    released = flow.deliver(approved)
    assert released["validation"]["evidence_state"] == "CURRENT"
    assert flow.state(approved)[0] == "CURRENT"


def test_single_record_outage_only_holds_the_drafts_that_need_it(flow, trio):
    a, b, c = trio
    for artifact_id in trio:
        flow.approve(artifact_id)
    flow.fault("potassium_unavailable", True)
    assert "SOURCE_UNAVAILABLE" in flow.denied(a)
    assert "EVIDENCE_UNVERIFIED" in flow.denied(b)  # through the draft it was built on
    assert flow.deliver(c)["receipt"]


def test_record_returned_under_another_patient_is_unverifiable(flow, approved):
    flow.fault("potassium_wrong_subject", True)
    reasons = flow.denied(approved)
    assert "SCOPE_UNVERIFIABLE" in reasons
    assert flow.state(approved)[0] == "UNVERIFIED"


def test_cached_validation_does_not_ask_the_source(flow, gw, approved):
    before = gw.stats(WS).total
    verdict = flow.validate(approved, "export", refresh=False)
    assert verdict["permitted"] is True and verdict["source_requests"] == 0
    assert gw.stats(WS).total == before
    assert flow.validate(approved, "export", refresh=True)["source_requests"] > 0


def test_unknown_artifact_and_bad_channel(flow, gw, approved):
    with pytest.raises(DomainError) as caught:
        flow.deliver("art_doesnotexist")
    assert caught.value.code == "ARTIFACT_NOT_FOUND"
    with gw.ctx(WS, "test-host") as ctx, pytest.raises(DomainError) as caught:
        delivery.deliver(ctx, approved, channel="hl7-outbound")
    assert caught.value.code == "INVALID_INPUT"
