"""Evidence hashing: what counts as a clinical change and what does not."""
import copy
import json

import pytest

from app.config import load_settings
from app.domain import projection as proj


@pytest.fixture(scope="module")
def potassium():
    seed = json.loads((load_settings().fixtures_dir / "synthetic" / "hospital-seed.json").read_text(encoding="utf-8"))
    return next(r for r in seed["resources"] if r["id"] == "OBS-17")


def digest(resource):
    return proj.projection_hash(proj.project(resource))


def test_same_resource_always_hashes_the_same(potassium):
    assert digest(potassium) == digest(copy.deepcopy(potassium))


def test_key_order_does_not_change_the_hash(potassium):
    shuffled = dict(reversed(list(potassium.items())))
    assert digest(shuffled) == digest(potassium)


def test_metadata_only_change_does_not_change_the_hash(potassium):
    touched = copy.deepcopy(potassium)
    touched["meta"] = {"versionId": "9", "lastUpdated": "2030-01-01T00:00:00Z", "tag": [{"code": "reindexed"}]}
    assert digest(touched) == digest(potassium)


def test_untracked_field_does_not_change_the_hash(potassium):
    noisy = copy.deepcopy(potassium)
    noisy["text"] = {"status": "generated", "div": "<div>rendered narrative</div>"}
    assert digest(noisy) == digest(potassium)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r["valueQuantity"].update(value=4.1),
        lambda r: r["valueQuantity"].update(unit="mEq/L"),
        lambda r: r.update(status="corrected"),
        lambda r: r["subject"].update(reference="Patient/SYN-205"),
        lambda r: r.update(effectiveDateTime="2026-12-11T06:40:00Z"),
    ],
    ids=["value", "unit", "status", "subject", "effective-time"],
)
def test_clinical_field_change_changes_the_hash(potassium, mutate):
    changed = copy.deepcopy(potassium)
    mutate(changed)
    assert digest(changed) != digest(potassium)


def test_equal_decimals_written_differently_hash_the_same(potassium):
    a, b = copy.deepcopy(potassium), copy.deepcopy(potassium)
    a["valueQuantity"]["value"] = 4.1
    b["valueQuantity"]["value"] = 4.10
    assert digest(a) == digest(b)


def test_change_kinds(potassium):
    before = proj.project(potassium)
    corrected = copy.deepcopy(potassium)
    corrected.update(status="corrected")
    corrected["valueQuantity"]["value"] = 4.1
    withdrawn = copy.deepcopy(potassium)
    withdrawn.update(status="entered-in-error")
    assert proj.classify_change(None, before) == "FIRST_SEEN"
    assert proj.classify_change(before, proj.project(corrected)) == "CORRECTED"
    assert proj.classify_change(before, proj.project(withdrawn)) == "WITHDRAWN"
    assert proj.is_withdrawn(proj.project(withdrawn))
    assert not proj.is_withdrawn(before)


def test_diff_names_the_fields_that_moved(potassium):
    corrected = copy.deepcopy(potassium)
    corrected.update(status="corrected")
    corrected["valueQuantity"]["value"] = 4.1
    diff = {d["path"]: (d["old"], d["new"]) for d in proj.diff_projections(proj.project(potassium), proj.project(corrected))}
    assert diff["status"] == ("final", "corrected")
    assert diff["value.value"] == ("6.8", "4.1")
    assert "subject" not in diff


def test_unsupported_resource_type_is_refused():
    with pytest.raises(proj.ProjectionError):
        proj.project({"resourceType": "MedicationRequest", "id": "MR-1"})
