"""Change detection plumbing: notifications are hints, never facts."""
from app.domain import changes
from app.storage.models import EvidenceSnapshot, Impact, Review, SourceEvent, SourceHead

from .conftest import DISCHARGE, WS


def ingest(gw, notification):
    with gw.ctx(WS, "hospital-event-feed") as ctx:
        return changes.ingest_notification(ctx, notification)


def test_duplicate_notification_is_processed_once(flow, gw):
    draft = flow.draft(**DISCHARGE)["artifact_id"]
    notification = flow.change("correct_potassium")["source_changes"][0]

    replay = ingest(gw, notification)

    assert replay["duplicate"] is True
    assert len(flow.rows(Impact, artifact_id=draft)) == 1
    assert len(flow.rows(Review, artifact_id=draft)) == 1
    assert len(flow.rows(SourceEvent, resource_id="OBS-17")) == 1


def test_late_notification_for_an_older_version_changes_nothing(flow, gw):
    draft = flow.draft(**DISCHARGE)["artifact_id"]
    flow.change("correct_potassium")
    late = ingest(gw, {"notification_id": "ntf_late_0001", "resource_type": "Observation", "resource_id": "OBS-17", "version_hint": "1"})
    assert late["changed"] is False
    assert len(flow.rows(Impact, artifact_id=draft)) == 1
    head = flow.rows(SourceHead, resource_id="OBS-17")[0]
    assert head["last_seen_version"] == "2"


def test_notification_payload_cannot_inject_a_change(flow, gw):
    """A notification that claims a change the source does not have is re-fetched and found empty."""
    draft = flow.draft(**DISCHARGE)["artifact_id"]
    forged = ingest(gw, {
        "notification_id": "ntf_forged_0001", "resource_type": "Observation", "resource_id": "OBS-17",
        "version_hint": "99", "resource": {"valueQuantity": {"value": 1.0}}, "status": "entered-in-error",
    })
    assert forged["refetched"] is True and forged["changed"] is False
    assert flow.state(draft)[0] == "CURRENT"
    assert flow.rows(Impact) == []


def test_notification_for_an_untracked_type_or_unknown_record_is_harmless(flow, gw):
    flow.draft(**DISCHARGE)
    assert ingest(gw, {"notification_id": "ntf_other_0001", "resource_type": "Appointment", "resource_id": "A-1"})["changed"] is False
    unknown = ingest(gw, {"notification_id": "ntf_other_0002", "resource_type": "Observation", "resource_id": "OBS-404"})
    assert unknown["changed"] is False
    assert ingest(gw, {"resource_type": "Observation"})["accepted"] is False


def test_notification_during_an_outage_marks_dependents_unverified(flow, gw):
    draft = flow.draft(**DISCHARGE)["artifact_id"]
    flow.fault("potassium_unavailable", True)
    outcome = ingest(gw, {"notification_id": "ntf_outage_0001", "resource_type": "Observation", "resource_id": "OBS-17"})
    assert outcome["refetched"] is False and outcome["unverified_artifact_ids"] == [draft]
    assert flow.state(draft)[0] == "UNVERIFIED"


def test_metadata_only_version_creates_no_event_and_no_new_snapshot(flow):
    flow.draft(**DISCHARGE)
    before = len(flow.rows(EvidenceSnapshot, resource_id="OBS-17"))
    outcome = flow.change("touch_potassium_metadata")["outcomes"][0]
    assert outcome["changed"] is False
    assert len(flow.rows(EvidenceSnapshot, resource_id="OBS-17")) == before
    assert flow.rows(SourceEvent, resource_id="OBS-17") == []
    assert flow.rows(SourceHead, resource_id="OBS-17")[0]["last_seen_version"] == "2"


def test_old_snapshot_is_kept_and_marked_superseded(flow):
    flow.draft(**DISCHARGE)
    flow.change("correct_potassium")
    snapshots = flow.rows(EvidenceSnapshot, resource_id="OBS-17")
    assert sorted(s["status"] for s in snapshots) == ["CURRENT", "SUPERSEDED"]
    assert len({s["projection_sha256"] for s in snapshots}) == 2


def test_sweep_finds_a_change_nobody_announced(flow, gw):
    draft = flow.draft(**DISCHARGE)["artifact_id"]
    other = flow.draft(reads=[("Observation", "OBS-30")])["artifact_id"]
    flow.change("correct_potassium", notify=False)
    assert flow.state(draft)[0] == "CURRENT"

    with gw.ctx(WS, "polling-sweep") as ctx:
        summary = changes.sweep(ctx)

    assert summary["impacted_artifact_ids"] == [draft]
    assert summary["source_requests"] >= summary["records_checked"]
    assert flow.state(draft)[0] == "STALE" and flow.state(other)[0] == "CURRENT"
    assert flow.rows(SourceEvent, resource_id="OBS-17")[0]["cause"] == "sweep"


def test_agent_read_of_changed_record_invalidates_older_drafts(flow):
    """A later agent reading the corrected record is itself a change signal."""
    older = flow.draft(reads=[("Observation", "OBS-17")])["artifact_id"]
    flow.change("correct_potassium", notify=False)
    newer = flow.draft(reads=[("Observation", "OBS-17")])
    assert newer["evidence_state"] == "CURRENT"
    assert flow.state(older)[0] == "STALE"
    assert flow.rows(SourceEvent, resource_id="OBS-17")[0]["cause"] == "agent_read"
