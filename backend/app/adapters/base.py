"""The only seam between the gateway and a clinical source."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class SourceUnavailable(Exception):
    """The source could not be reached or timed out."""


class SourceNotFound(Exception):
    """The source answered and has no such record."""


@dataclass
class SourceStats:
    """Requests the gateway actually sent to the source. Used for the EHR-load metric."""

    reads: int = 0
    searches: int = 0

    @property
    def total(self) -> int:
        return self.reads + self.searches


class SourceAdapter(Protocol):
    source_system: str
    stats: SourceStats

    def read(self, resource_type: str, resource_id: str) -> dict:
        """Latest version of one resource. Raises SourceNotFound or SourceUnavailable."""

    def search(self, resource_type: str, patient_id: str, encounter_id: str | None, params: dict) -> list[dict]:
        """Latest versions matching a patient-scoped query. Raises SourceUnavailable."""

    def locator(self, resource_type: str, resource_id: str, version: str | None = None) -> str:
        """A stable, credential-free reference to where the record came from."""
