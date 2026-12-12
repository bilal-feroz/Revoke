"""Typed, deterministic evidence projections for FHIR R4 resources.

The projection is the set of source fields an artifact is considered to depend
on. Two fetches of a record are "the same evidence" iff their canonical
projections hash to the same SHA-256. Fields outside the projection (meta,
narrative, tags) are deliberately not tracked.

Nothing here interprets clinical meaning. A changed projection means "the
evidence differs", never "the change matters medically".

Known limitation: numbers are canonicalised by value, so 4.1 and 4.10 hash the
same even though FHIR treats decimal precision as significant.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

SUPPORTED_EVIDENCE_TYPES = ("Observation", "DiagnosticReport", "AllergyIntolerance")

# FHIR R4 status codes that mean "this record must not be used".
_WITHDRAWN_STATUS = {"entered-in-error", "cancelled"}
_CORRECTED_STATUS = {"corrected"}
_AMENDED_STATUS = {"amended", "appended"}


class ProjectionError(ValueError):
    """The resource cannot be projected (wrong type, missing identity)."""


# --------------------------------------------------------------------------- canonical form
def _canon_number(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        return value
    if d == d.to_integral_value():
        return int(d)
    return format(d.normalize(), "f")


def _canon_instant(value: Any) -> Any:
    """Normalise full timestamps to UTC. Partial dates (2026, 2026-03) keep their precision."""
    if not isinstance(value, str) or "T" not in value:
        return value
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is None:
        return value
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + (
        f".{parsed.microsecond // 1000:03d}Z" if parsed.microsecond else "Z"
    )


def _clean(obj: Any) -> Any:
    """Drop empty members so that absent and empty are not treated as different evidence."""
    if isinstance(obj, dict):
        out = {k: _clean(v) for k, v in obj.items()}
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}
    if isinstance(obj, list):
        return [c for c in (_clean(v) for v in obj) if c not in (None, "", [], {})]
    if isinstance(obj, float):
        return _canon_number(obj)
    return obj


def canonical_json(obj: Any) -> str:
    return json.dumps(_clean(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def projection_hash(projection: dict) -> str:
    return sha256_hex(canonical_json(projection))


# --------------------------------------------------------------------------- field helpers
def _ref(node: Any) -> str | None:
    return node.get("reference") if isinstance(node, dict) else None


def _concept(node: Any) -> dict | None:
    """CodeableConcept -> {codings:[{system,code,display}], text}. Coding order is preserved."""
    if not isinstance(node, dict):
        return None
    codings = [
        {"system": c.get("system"), "code": c.get("code"), "display": c.get("display")}
        for c in node.get("coding", [])
        if isinstance(c, dict)
    ]
    return {"codings": codings, "text": node.get("text")}


def _concepts(nodes: Any) -> list:
    return [c for c in (_concept(n) for n in (nodes or [])) if c]


def _identifiers(nodes: Any) -> list:
    # Identifier is set-like: order carries no meaning, so sort it.
    idents = [
        f"{i.get('system', '')}|{i.get('value', '')}" for i in (nodes or []) if isinstance(i, dict)
    ]
    return sorted(idents)


def _effective(res: dict) -> Any:
    if "effectiveDateTime" in res:
        return {"dateTime": _canon_instant(res["effectiveDateTime"])}
    if "effectiveInstant" in res:
        return {"instant": _canon_instant(res["effectiveInstant"])}
    period = res.get("effectivePeriod")
    if isinstance(period, dict):
        return {"start": _canon_instant(period.get("start")), "end": _canon_instant(period.get("end"))}
    return None


def _value(res: dict) -> Any:
    if isinstance(res.get("valueQuantity"), dict):
        q = res["valueQuantity"]
        return {
            "kind": "Quantity",
            "value": _canon_number(q.get("value")),
            "comparator": q.get("comparator"),
            "unit": q.get("unit"),
            "system": q.get("system"),
            "code": q.get("code"),
        }
    if isinstance(res.get("valueCodeableConcept"), dict):
        return {"kind": "CodeableConcept", "concept": _concept(res["valueCodeableConcept"])}
    for key, kind in (
        ("valueString", "string"),
        ("valueBoolean", "boolean"),
        ("valueInteger", "integer"),
        ("valueDateTime", "dateTime"),
    ):
        if key in res:
            raw = res[key]
            return {"kind": kind, "value": _canon_instant(raw) if kind == "dateTime" else raw}
    return None


# --------------------------------------------------------------------------- projections
def _project_observation(res: dict) -> dict:
    return {
        "resourceType": "Observation",
        "id": res.get("id"),
        "identifier": _identifiers(res.get("identifier")),
        "subject": _ref(res.get("subject")),
        "encounter": _ref(res.get("encounter")),
        "status": res.get("status"),
        "code": _concept(res.get("code")),
        "effective": _effective(res),
        "value": _value(res),
        "dataAbsentReason": _concept(res.get("dataAbsentReason")),
        "interpretation": _concepts(res.get("interpretation")),
    }


def _project_diagnostic_report(res: dict) -> dict:
    return {
        "resourceType": "DiagnosticReport",
        "id": res.get("id"),
        "identifier": _identifiers(res.get("identifier")),
        "subject": _ref(res.get("subject")),
        "encounter": _ref(res.get("encounter")),
        "status": res.get("status"),
        "code": _concept(res.get("code")),
        "effective": _effective(res),
        # DiagnosticReport.result is a set of references; order is not meaningful.
        "result": sorted(r for r in (_ref(n) for n in res.get("result", [])) if r),
        "conclusion": res.get("conclusion"),
        "conclusionCode": _concepts(res.get("conclusionCode")),
    }


def _project_allergy(res: dict) -> dict:
    return {
        "resourceType": "AllergyIntolerance",
        "id": res.get("id"),
        "identifier": _identifiers(res.get("identifier")),
        "subject": _ref(res.get("patient")),
        "encounter": _ref(res.get("encounter")),
        "clinicalStatus": _concept(res.get("clinicalStatus")),
        "verificationStatus": _concept(res.get("verificationStatus")),
        "type": res.get("type"),
        "category": sorted(res.get("category") or []),
        "criticality": res.get("criticality"),
        "code": _concept(res.get("code")),
        "recordedDate": _canon_instant(res.get("recordedDate")),
    }


_PROJECTORS = {
    "Observation": _project_observation,
    "DiagnosticReport": _project_diagnostic_report,
    "AllergyIntolerance": _project_allergy,
}


def project(resource: dict) -> dict:
    rtype = resource.get("resourceType") if isinstance(resource, dict) else None
    projector = _PROJECTORS.get(rtype or "")
    if projector is None:
        raise ProjectionError(f"unsupported resource type: {rtype!r}")
    if not resource.get("id"):
        raise ProjectionError("resource has no id")
    return _clean(projector(resource))


# --------------------------------------------------------------------------- scope and lifecycle
def _strip_ref(reference: str | None, expected_type: str) -> str | None:
    """'Patient/SYN-104' -> 'SYN-104'. Anything not of the expected type is unverifiable."""
    if not reference or "/" not in reference:
        return None
    rtype, _, rid = reference.rpartition("/")
    return rid if rtype.split("/")[-1] == expected_type and rid else None


def subject_patient_id(projection: dict) -> str | None:
    return _strip_ref(projection.get("subject"), "Patient")


def encounter_id(projection: dict) -> str | None:
    return _strip_ref(projection.get("encounter"), "Encounter")


def _first_code(concept: dict | None) -> str | None:
    if not concept:
        return None
    for coding in concept.get("codings", []):
        if coding.get("code"):
            return coding["code"]
    return None


def source_status(projection: dict) -> str | None:
    """The FHIR lifecycle status of the source record (not the gateway's state)."""
    if projection.get("resourceType") == "AllergyIntolerance":
        return _first_code(projection.get("verificationStatus"))
    return projection.get("status")


def is_withdrawn(projection: dict) -> bool:
    return (source_status(projection) or "") in _WITHDRAWN_STATUS


def classify_change(old: dict | None, new: dict) -> str:
    """Describe a projection change in evidence terms only."""
    if old is None:
        return "FIRST_SEEN"
    if is_withdrawn(new):
        return "WITHDRAWN"
    status = source_status(new) or ""
    if status in _CORRECTED_STATUS:
        return "CORRECTED"
    if status in _AMENDED_STATUS:
        return "AMENDED"
    return "MODIFIED"


# --------------------------------------------------------------------------- diff
_LABELS = {
    "status": "Status",
    "value.value": "Value",
    "value.unit": "Unit",
    "value.comparator": "Comparator",
    "value.kind": "Value type",
    "subject": "Subject",
    "encounter": "Encounter",
    "conclusion": "Conclusion",
    "result": "Result references",
    "effective.dateTime": "Effective time",
    "criticality": "Criticality",
    "recordedDate": "Recorded date",
    "code.text": "Code text",
    "verificationStatus.codings[0].code": "Verification status",
    "clinicalStatus.codings[0].code": "Clinical status",
    "interpretation[0].codings[0].code": "Interpretation",
}


def _flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            out.update(_flatten(value, f"{prefix}.{key}" if prefix else key))
    elif isinstance(obj, list):
        if all(not isinstance(v, (dict, list)) for v in obj):
            out[prefix] = list(obj)
        else:
            for index, value in enumerate(obj):
                out.update(_flatten(value, f"{prefix}[{index}]"))
    else:
        out[prefix] = obj
    return out


def diff_projections(old: dict | None, new: dict | None) -> list[dict]:
    """Field-level difference between two projections, ordered by path."""
    a, b = _flatten(old or {}), _flatten(new or {})
    changes = []
    for path in sorted(set(a) | set(b)):
        before, after = a.get(path), b.get(path)
        if before == after:
            continue
        kind = "added" if path not in a else "removed" if path not in b else "changed"
        changes.append(
            {"path": path, "label": _LABELS.get(path, path), "change": kind, "old": before, "new": after}
        )
    return changes


def _display_number(value: Any) -> Any:
    """Canonical decimals are strings; show them as numbers."""
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value
    return value


def summarize(projection: dict) -> dict:
    """Small display-safe view of a projection (used by tool results and the console)."""
    value = projection.get("value") or {}
    code = projection.get("code") or {}
    display = code.get("text")
    if not display:
        for coding in code.get("codings", []):
            if coding.get("display"):
                display = coding["display"]
                break
    out = {
        "resource_type": projection.get("resourceType"),
        "resource_id": projection.get("id"),
        "display": display,
        "source_status": source_status(projection),
    }
    if value.get("kind") == "Quantity":
        out["value"] = _display_number(value.get("value"))
        out["unit"] = value.get("unit")
    elif "value" in value:
        out["value"] = value.get("value")
    if projection.get("conclusion"):
        out["conclusion"] = projection["conclusion"]
    if projection.get("effective"):
        out["effective"] = projection["effective"].get("dateTime") or projection["effective"].get("start")
    if projection.get("resourceType") == "AllergyIntolerance":
        out["clinical_status"] = _first_code(projection.get("clinicalStatus"))
        out["criticality"] = projection.get("criticality")
        out["recorded"] = projection.get("recordedDate")
    if projection.get("result"):
        out["result_refs"] = projection["result"]
    return out
