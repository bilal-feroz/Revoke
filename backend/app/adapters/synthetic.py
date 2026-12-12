"""Synthetic hospital: a small, versioned, FHIR-shaped R4 simulator.

It is a stand-in for an EHR so the gateway has something real to read, version
and be surprised by. It is not a FHIR-conformant server. Read and search are
what the gateway uses; ``apply_event`` and the fault switches exist only so a
demo operator can change the chart.
"""
from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..storage.models import SynthFault, SynthResource
from .base import SourceNotFound, SourceStats, SourceUnavailable

SOURCE_SYSTEM = "synthetic-hospital"
WRONG_SUBJECT_PATIENT = "SYN-205"

# Query parameters the simulator understands, per resource type.
SEARCH_PARAMS = {
    "Observation": {"category", "code"},
    "DiagnosticReport": {"code"},
    "AllergyIntolerance": {"clinical-status"},
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@lru_cache(maxsize=4)
def _load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_seed(fixtures_dir: Path) -> dict:
    return _load_json(str(fixtures_dir / "synthetic" / "hospital-seed.json"))


def load_event_catalog(fixtures_dir: Path) -> dict:
    return _load_json(str(fixtures_dir / "scenarios" / "source-events.json"))


def _subject_ref(resource: dict) -> str | None:
    node = resource.get("patient") if resource.get("resourceType") == "AllergyIntolerance" else resource.get("subject")
    return node.get("reference") if isinstance(node, dict) else None


def _codes(concept: dict | None) -> set[str]:
    return {c.get("code") for c in (concept or {}).get("coding", []) if c.get("code")}


class SyntheticHospital:
    def __init__(self, session: Session, workspace_id: str, fixtures_dir: Path, stats: SourceStats | None = None):
        self.s = session
        self.workspace_id = workspace_id
        self.fixtures_dir = fixtures_dir
        self.source_system = SOURCE_SYSTEM
        self.stats = stats if stats is not None else SourceStats()

    # ------------------------------------------------------------------ internals
    def _faults(self) -> dict[str, set[str]]:
        rows = self.s.scalars(select(SynthFault).where(SynthFault.workspace_id == self.workspace_id)).all()
        out: dict[str, set[str]] = {}
        for row in rows:
            out.setdefault(row.target, set()).add(row.fault)
        return out

    def _latest_row(self, resource_type: str, resource_id: str) -> SynthResource | None:
        return self.s.scalars(
            select(SynthResource)
            .where(
                SynthResource.workspace_id == self.workspace_id,
                SynthResource.resource_type == resource_type,
                SynthResource.resource_id == resource_id,
            )
            .order_by(SynthResource.version.desc())
            .limit(1)
        ).first()

    def _latest_rows(self, resource_type: str) -> list[SynthResource]:
        latest = (
            select(SynthResource.resource_id, func.max(SynthResource.version).label("v"))
            .where(SynthResource.workspace_id == self.workspace_id, SynthResource.resource_type == resource_type)
            .group_by(SynthResource.resource_id)
            .subquery()
        )
        return list(
            self.s.scalars(
                select(SynthResource)
                .join(
                    latest,
                    (SynthResource.resource_id == latest.c.resource_id) & (SynthResource.version == latest.c.v),
                )
                .where(SynthResource.workspace_id == self.workspace_id, SynthResource.resource_type == resource_type)
                .order_by(SynthResource.resource_id)
            ).all()
        )

    @staticmethod
    def _render(row: SynthResource) -> dict:
        resource = copy.deepcopy(row.resource)
        meta = resource.setdefault("meta", {})
        meta["versionId"] = str(row.version)
        meta["lastUpdated"] = row.last_updated
        return resource

    def _serve(self, row: SynthResource, faults: dict[str, set[str]]) -> dict:
        resource = self._render(row)
        target = f"{row.resource_type}/{row.resource_id}"
        if "wrong_subject" in faults.get(target, set()):
            key = "patient" if row.resource_type == "AllergyIntolerance" else "subject"
            resource[key] = {"reference": f"Patient/{WRONG_SUBJECT_PATIENT}"}
        return resource

    def _insert(self, resource: dict, version: int) -> SynthResource:
        row = SynthResource(
            workspace_id=self.workspace_id,
            resource_type=resource["resourceType"],
            resource_id=resource["id"],
            version=version,
            resource=resource,
            last_updated=_now(),
        )
        self.s.add(row)
        self.s.flush()
        return row

    # ------------------------------------------------------------------ SourceAdapter (what the gateway uses)
    def read(self, resource_type: str, resource_id: str) -> dict:
        self.stats.reads += 1
        faults = self._faults()
        target = f"{resource_type}/{resource_id}"
        if "unavailable" in faults.get(target, set()) | faults.get("*", set()):
            raise SourceUnavailable(f"{self.source_system} did not answer for {target}")
        row = self._latest_row(resource_type, resource_id)
        if row is None:
            raise SourceNotFound(target)
        return self._serve(row, faults)

    def search(self, resource_type: str, patient_id: str, encounter_id: str | None, params: dict) -> list[dict]:
        self.stats.searches += 1
        faults = self._faults()
        if "unavailable" in faults.get("*", set()) | faults.get(f"{resource_type}?", set()):
            raise SourceUnavailable(f"{self.source_system} did not answer the {resource_type} search")
        results = []
        for row in self._latest_rows(resource_type):
            stored = row.resource
            if _subject_ref(stored) != f"Patient/{patient_id}":
                continue
            if encounter_id and stored.get("encounter"):
                if stored["encounter"].get("reference") != f"Encounter/{encounter_id}":
                    continue
            if "category" in params:
                categories = set()
                for concept in stored.get("category", []):
                    categories |= _codes(concept) if isinstance(concept, dict) else {concept}
                if params["category"] not in categories:
                    continue
            if "code" in params and params["code"] not in _codes(stored.get("code")):
                continue
            if "clinical-status" in params and params["clinical-status"] not in _codes(stored.get("clinicalStatus")):
                continue
            results.append(self._serve(row, faults))
        return results

    def locator(self, resource_type: str, resource_id: str, version: str | None = None) -> str:
        base = f"synthetic://{self.source_system}/{resource_type}/{resource_id}"
        return f"{base}/_history/{version}" if version else base

    # ------------------------------------------------------------------ operator side (never called by the gateway)
    def seed(self) -> None:
        for resource in load_seed(self.fixtures_dir)["resources"]:
            self._insert(copy.deepcopy(resource), version=1)

    def wipe(self) -> None:
        self.s.execute(delete(SynthResource).where(SynthResource.workspace_id == self.workspace_id))
        self.s.execute(delete(SynthFault).where(SynthFault.workspace_id == self.workspace_id))

    def apply_event(self, event_key: str) -> list[dict]:
        """Mutate the chart. Returns identity-only change notifications, as hospital event
        infrastructure would emit them. The payload is never trusted by the gateway."""
        catalog = load_event_catalog(self.fixtures_dir)["events"]
        if event_key not in catalog:
            raise KeyError(event_key)
        notifications = []
        for op in catalog[event_key]["ops"]:
            if op["op"] == "create":
                resource = copy.deepcopy(op["resource"])
                if self._latest_row(resource["resourceType"], resource["id"]) is not None:
                    continue  # already created; replaying the event is a no-op
                row = self._insert(resource, version=1)
            else:
                current = self._latest_row(op["resource_type"], op["resource_id"])
                if current is None:
                    raise SourceNotFound(f"{op['resource_type']}/{op['resource_id']}")
                resource = copy.deepcopy(current.resource)
                changes = copy.deepcopy(op["set"])
                tag = changes.pop("meta_tag", None)
                if tag is not None:
                    resource.setdefault("meta", {}).setdefault("tag", []).append(tag)
                resource.update(changes)
                row = self._insert(resource, version=current.version + 1)
            notifications.append(
                {
                    "notification_id": f"ntf_{uuid.uuid4().hex[:16]}",
                    "resource_type": row.resource_type,
                    "resource_id": row.resource_id,
                    "version_hint": str(row.version),
                    "emitted_at": row.last_updated,
                }
            )
        return notifications

    def set_fault(self, target: str, fault: str, enabled: bool) -> None:
        self.s.execute(
            delete(SynthFault).where(
                SynthFault.workspace_id == self.workspace_id, SynthFault.target == target, SynthFault.fault == fault
            )
        )
        if enabled:
            self.s.add(SynthFault(workspace_id=self.workspace_id, target=target, fault=fault))
        self.s.flush()

    def active_faults(self) -> list[dict]:
        rows = self.s.scalars(select(SynthFault).where(SynthFault.workspace_id == self.workspace_id).order_by(SynthFault.id)).all()
        return [{"target": r.target, "fault": r.fault} for r in rows]

    def history(self, resource_type: str, resource_id: str) -> list[dict]:
        rows = self.s.scalars(
            select(SynthResource)
            .where(
                SynthResource.workspace_id == self.workspace_id,
                SynthResource.resource_type == resource_type,
                SynthResource.resource_id == resource_id,
            )
            .order_by(SynthResource.version)
        ).all()
        return [self._render(r) for r in rows]

    def inventory(self) -> list[dict]:
        """Latest version of every record, for the console's source column."""
        latest = (
            select(
                SynthResource.resource_type,
                SynthResource.resource_id,
                func.max(SynthResource.version).label("v"),
            )
            .where(SynthResource.workspace_id == self.workspace_id)
            .group_by(SynthResource.resource_type, SynthResource.resource_id)
            .subquery()
        )
        rows = self.s.scalars(
            select(SynthResource)
            .join(
                latest,
                (SynthResource.resource_type == latest.c.resource_type)
                & (SynthResource.resource_id == latest.c.resource_id)
                & (SynthResource.version == latest.c.v),
            )
            .where(SynthResource.workspace_id == self.workspace_id)
            .order_by(SynthResource.resource_type, SynthResource.resource_id)
        ).all()
        return [self._render(r) for r in rows]
