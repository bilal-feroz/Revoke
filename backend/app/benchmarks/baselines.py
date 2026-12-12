"""The two reference workflows REVOKE is measured against.

They are small on purpose and written to be the strongest honest version of
each idea, not a strawman:

``CachedWorkflow``
    Generate once, store the output, deliver the stored copy. Nothing is ever
    re-checked. This is what a plain "generate and cache" pipeline does.

``RefetchWorkflow``
    Before every delivery, re-read every record the agent *declared* and re-run
    every search it declared, and compare clinical content (``meta`` is ignored,
    so a version bump with no clinical change does not trip it). Any difference
    or failed read blocks the delivery. It knows nothing about records the agent
    did not declare, about other agents' drafts, or about copies that already
    left; it only runs when somebody asks to deliver.

Both read the same synthetic hospital through the same counted adapter REVOKE
uses, so request counts are comparable. Neither touches REVOKE's services.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from ..adapters.base import SourceNotFound, SourceUnavailable
from ..domain.gateway import Gateway
from ..domain.projection import canonical_json, sha256_hex

PATIENT = "SYN-104"
ENCOUNTER = "ENC-9001"


def content_hash(resource: dict) -> str:
    """Hash of a resource with its metadata removed."""
    body = copy.deepcopy(resource)
    body.pop("meta", None)
    return sha256_hex(canonical_json(body))


@dataclass
class _Output:
    alias: str
    declared_records: dict[tuple[str, str], str] = field(default_factory=dict)  # identity -> content hash
    declared_searches: list[tuple[str, dict, dict[str, str]]] = field(default_factory=list)  # type, params, {id: hash}
    flag: str | None = None
    delivered: bool = False


class _DirectWorkflow:
    """Shared plumbing: talks straight to the hospital adapter."""

    key = ""
    label = ""

    def __init__(self, gw: Gateway, ws: str):
        self.gw, self.ws = gw, ws
        self.outputs: dict[str, _Output] = {}
        self.review_items = 0

    # -- generation: identical for both baselines
    def draft(self, alias: str, reads: list, searches: list, upstream: list, declares, replaces: str | None) -> None:
        output = _Output(alias)
        declared_reads = None if declares == "all" else {tuple(r) for r in declares.get("reads", [])}
        declare_searches = True if declares == "all" else bool(declares.get("searches", False))
        with self.gw.ctx(self.ws, "baseline-agent") as ctx:
            for resource_type, resource_id in reads:
                resource = ctx.adapter.read(resource_type, resource_id)
                if declared_reads is None or (resource_type, resource_id) in declared_reads:
                    output.declared_records[(resource_type, resource_id)] = content_hash(resource)
            for resource_type, params in searches:
                found = ctx.adapter.search(resource_type, PATIENT, ENCOUNTER, params)
                if declare_searches:
                    output.declared_searches.append((resource_type, params, {r["id"]: content_hash(r) for r in found}))
        # An upstream draft is read from this workflow's own store: no source request, no tracking.
        self.outputs[alias] = output

    def approve(self, alias: str) -> None:
        return None  # a human signs it off once; nothing later revisits that

    # -- hooks the baselines ignore
    def source_changed(self, notifications: list[dict], notify: bool) -> None:
        return None

    def sweep(self) -> None:
        return None

    def acted_upon(self, alias: str) -> None:
        return None

    def replay_notification(self) -> None:
        return None

    def late_notification(self, resource: list, version_hint: str) -> None:
        return None

    # -- reporting
    def flag(self, alias: str) -> str | None:
        return self.outputs[alias].flag

    def follow_up(self, alias: str) -> str | None:
        return None

    def workload(self) -> dict:
        return {"reviews_opened_by_changes": self.review_items, "recipient_notices": 0, "escalations": 0}


class CachedWorkflow(_DirectWorkflow):
    key = "cached"
    label = "Cached workflow"

    def deliver(self, alias: str) -> bool:
        self.outputs[alias].delivered = True
        return True


class RefetchWorkflow(_DirectWorkflow):
    key = "refetch"
    label = "Re-fetch before delivery"

    def deliver(self, alias: str) -> bool:
        output = self.outputs[alias]
        verdict: str | None = None
        try:
            with self.gw.ctx(self.ws, "baseline-gate") as ctx:
                for (resource_type, resource_id), seen in output.declared_records.items():
                    if content_hash(ctx.adapter.read(resource_type, resource_id)) != seen:
                        verdict = "stale"
                for resource_type, params, seen_members in output.declared_searches:
                    found = ctx.adapter.search(resource_type, PATIENT, ENCOUNTER, params)
                    if {r["id"]: content_hash(r) for r in found} != seen_members:
                        verdict = "stale"
        except (SourceUnavailable, SourceNotFound):
            verdict = "unverified"  # fail closed, same policy as REVOKE
        if verdict is not None:
            if output.flag is None:
                self.review_items += 1  # somebody has to look at a blocked delivery
            output.flag = verdict
            return False
        output.flag = None
        output.delivered = True
        return True
