"""Benchmark runner: the same scripted cases through REVOKE and through two baseline workflows.

Every number in the result is counted or timed here, during the run. Nothing is
hardcoded, ratios with a zero denominator are reported as null (shown as N/A),
and the ground truth comes from the hand-written case file, never from REVOKE.
"""
from __future__ import annotations

import dataclasses
import json
import platform
import statistics
import sys
import tempfile
import time
import uuid
from pathlib import Path

from sqlalchemy import select

from ..config import Settings
from ..domain import artifacts, changes, delivery, evidence, reviews, scenario
from ..domain.context import now_iso
from ..domain.errors import DomainError
from ..domain.gateway import Gateway
from ..storage.models import Delivery, Notice, Review
from .baselines import ENCOUNTER, PATIENT, CachedWorkflow, RefetchWorkflow

PHASES = ("generation", "approval", "change_handling", "delivery_gate")
_PHASE_OF = {"draft": "generation", "event": "change_handling", "sweep": "change_handling",
             "replay_notification": "change_handling", "late_notification": "change_handling",
             "deliver": "delivery_gate", "acted_upon": "change_handling", "fault": None}


class RevokeWorkflow:
    """Drives the real gateway services, the same ones the MCP tools call."""

    key = "revoke"
    label = "REVOKE gateway"

    def __init__(self, gw: Gateway, ws: str):
        self.gw, self.ws = gw, ws
        self.ids: dict[str, str] = {}
        self.delivery_ids: dict[str, str] = {}
        self.last_notifications: list[dict] = []
        self.change_to_flag_ms: list[float] = []
        self.approval_requests = 0

    def draft(self, alias: str, reads: list, searches: list, upstream: list, declares, replaces: str | None) -> None:
        agent = f"bench-{alias}"[:64]
        with self.gw.ctx(self.ws, agent) as ctx:
            run_id = evidence.begin_run(ctx, PATIENT, ENCOUNTER, agent, "benchmark", "fixture")["run_id"]
        declared: list[str] | None = [] if declares != "all" else None
        declared_reads = None if declares == "all" else {tuple(r) for r in declares.get("reads", [])}
        for resource_type, resource_id in reads:
            with self.gw.ctx(self.ws, agent) as ctx:
                handle = evidence.read_evidence(ctx, run_id, resource_type, resource_id)
            if declared is not None and (resource_type, resource_id) in declared_reads:
                declared.append(handle["evidence_id"])
        for resource_type, params in searches:
            with self.gw.ctx(self.ws, agent) as ctx:
                found = evidence.search_evidence(ctx, run_id, resource_type, params)
            if declared is not None and declares.get("searches"):
                declared += [r["evidence_id"] for r in found["records"]]
        for upstream_alias in upstream:
            with self.gw.ctx(self.ws, agent) as ctx:
                evidence.read_artifact(ctx, run_id, self.ids[upstream_alias])
        with self.gw.ctx(self.ws, agent) as ctx:
            registered = artifacts.register_artifact(
                ctx, run_id, "benchmark_draft", f"benchmark draft {alias}", f"bench-{uuid.uuid4().hex}",
                declared_evidence_ids=declared, prior_artifact_id=self.ids[replaces] if replaces else None,
            )
        self.ids[alias] = registered["artifact_id"]

    def approve(self, alias: str) -> None:
        before = self.gw.stats(self.ws).total
        with self.gw.ctx(self.ws, "bench-reviewer") as ctx:
            review = reviews.get_or_create_review(ctx, changes.get_artifact(ctx, self.ids[alias]))
            review_id = review.review_id
        with self.gw.ctx(self.ws, "bench-reviewer") as ctx:
            reviews.decide(ctx, review_id, "approve", "bench-reviewer")
        self.approval_requests += self.gw.stats(self.ws).total - before

    def deliver(self, alias: str) -> bool:
        try:
            with self.gw.ctx(self.ws, "bench-host") as ctx:
                released = delivery.deliver(ctx, self.ids[alias])
        except DomainError as exc:
            if exc.code != "DELIVERY_DENIED":
                raise
            return False
        self.delivery_ids[alias] = released["delivery_id"]
        return True

    def source_changed(self, notifications: list[dict], notify: bool) -> None:
        if not notify:
            return
        self.last_notifications = notifications
        t0 = time.perf_counter()
        impacted = False
        for notification in notifications:
            with self.gw.ctx(self.ws, "hospital-event-feed") as ctx:
                outcome = changes.ingest_notification(ctx, notification)
            impacted = impacted or bool(outcome.get("impacted_artifact_ids"))
        if impacted:
            self.change_to_flag_ms.append((time.perf_counter() - t0) * 1000)

    def sweep(self) -> None:
        with self.gw.ctx(self.ws, "polling-sweep") as ctx:
            changes.sweep(ctx)

    def acted_upon(self, alias: str) -> None:
        with self.gw.ctx(self.ws, "receiving-system") as ctx:
            delivery.record_acted_upon(ctx, self.delivery_ids[alias], "receiving-system", "benchmark")

    def replay_notification(self) -> None:
        for notification in self.last_notifications:
            with self.gw.ctx(self.ws, "hospital-event-feed") as ctx:
                changes.ingest_notification(ctx, notification)

    def late_notification(self, resource: list, version_hint: str) -> None:
        with self.gw.ctx(self.ws, "hospital-event-feed") as ctx:
            changes.ingest_notification(ctx, {
                "notification_id": f"ntf_late_{uuid.uuid4().hex[:12]}", "resource_type": resource[0],
                "resource_id": resource[1], "version_hint": version_hint, "emitted_at": now_iso(),
            })

    def flag(self, alias: str) -> str | None:
        with self.gw.ctx(self.ws, "bench-observer") as ctx:
            state = changes.get_artifact(ctx, self.ids[alias]).evidence_state
        return {"CURRENT": None, "UNVERIFIED": "unverified"}.get(state, "stale")

    def follow_up(self, alias: str) -> str | None:
        with self.gw.ctx(self.ws, "bench-observer") as ctx:
            kinds = set(ctx.s.scalars(select(Notice.kind).where(Notice.artifact_id == self.ids[alias])).all())
        return "escalation" if "ESCALATION" in kinds else ("notice" if kinds else None)

    def workload(self) -> dict:
        with self.gw.ctx(self.ws, "bench-observer") as ctx:
            kinds = list(ctx.s.scalars(select(Review.kind).where(Review.workspace_id == self.ws).order_by(Review.seq)).all())
            notices = list(ctx.s.scalars(select(Notice.kind).where(Notice.workspace_id == self.ws).order_by(Notice.seq)).all())
            deliveries = len(ctx.s.scalars(select(Delivery.delivery_id).where(Delivery.workspace_id == self.ws)).all())
        return {
            "reviews_opened_by_changes": kinds.count("IMPACT_REVIEW"),
            "recipient_notices": notices.count("RECIPIENT_NOTICE"),
            "escalations": notices.count("ESCALATION"),
            "deliveries_released": deliveries,
        }


STRATEGIES = (RevokeWorkflow, RefetchWorkflow, CachedWorkflow)


def _ratio(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else round(numerator / denominator, 4)


def _timing(samples: list[float]) -> dict:
    if not samples:
        return {"samples": 0, "median_ms": None, "max_ms": None}
    return {"samples": len(samples), "median_ms": round(statistics.median(samples), 3), "max_ms": round(max(samples), 3)}


def _run_case(gw: Gateway, case: dict, templates: dict, strategy_cls, ws: str) -> dict:
    scenario.ensure_workspace(gw, ws, scenario_id=f"benchmark:{case['id']}")
    gw.reset_stats(ws)
    flow = strategy_cls(gw, ws)
    requests = dict.fromkeys(PHASES, 0)
    gate_ms: list[float] = []
    first_flag: dict[str, str] = {}      # alias -> where the workflow first called it stale
    ever_stale: set[str] = set()
    deliveries: list[dict] = []
    known: list[str] = []

    def poll(point: str) -> None:
        for alias in known:
            if flow.flag(alias) == "stale":
                ever_stale.add(alias)
                first_flag.setdefault(alias, point)

    for step in case["steps"]:
        kind = step["do"]
        before = gw.stats(ws).total
        point = None
        if kind == "draft":
            spec = {**templates.get(step.get("use", ""), {}), **step}
            flow.draft(step["as"], spec.get("reads", []), spec.get("searches", []), spec.get("upstream", []),
                       spec.get("declares", "all"), spec.get("replaces"))
            requests["generation"] += gw.stats(ws).total - before
            before = gw.stats(ws).total
            flow.approve(step["as"])
            requests["approval"] += gw.stats(ws).total - before
            known.append(step["as"])
            continue
        if kind == "event":
            notify = step.get("notify", True)
            with gw.ctx(ws, "benchmark") as ctx:
                notifications = ctx.adapter.apply_event(step["key"])
            flow.source_changed(notifications, notify)
            point = "on_change_notification" if notify else None
        elif kind == "fault":
            scenario.set_fault(gw, ws, step["key"], step["enabled"], actor="benchmark")
        elif kind == "sweep":
            flow.sweep()
            point = "on_polling_sweep"
        elif kind == "acted_upon":
            flow.acted_upon(step["target"])
        elif kind == "replay_notification":
            flow.replay_notification()
        elif kind == "late_notification":
            flow.late_notification(step["resource"], step["version_hint"])
        elif kind == "deliver":
            t0 = time.perf_counter()
            released = flow.deliver(step["target"])
            gate_ms.append((time.perf_counter() - t0) * 1000)
            deliveries.append({"target": step["target"], "truth": step["truth"], "released": released})
            point = "at_delivery_gate"
        else:
            raise ValueError(f"Unknown benchmark step {kind!r} in case {case['id']}")
        phase = _PHASE_OF[kind]
        if phase:
            requests[phase] += gw.stats(ws).total - before
        if point:
            poll(point)

    outputs = []
    for alias, truth in case["final"].items():
        flag = flow.flag(alias)
        outputs.append({
            "alias": alias, "truth": truth, "flag_at_end": flag, "ever_flagged_stale": alias in ever_stale,
            "first_flagged": first_flag.get(alias), "follow_up": flow.follow_up(alias),
        })
    safely_delivered = {d["target"] for d in case_deliveries(case) if d["truth"] == "safe"}
    acted = {s["target"] for s in case["steps"] if s["do"] == "acted_upon"}
    return {
        "outputs": outputs,
        "deliveries": deliveries,
        "requests": {**requests, "total": sum(requests.values())},
        "gate_ms": gate_ms,
        "change_to_flag_ms": list(getattr(flow, "change_to_flag_ms", [])),
        "workload": flow.workload(),
        "exposed": sorted(a for a in safely_delivered if case["final"].get(a) == "stale"),
        "acted": sorted(a for a in acted if case["final"].get(a) == "stale"),
    }


def case_deliveries(case: dict) -> list[dict]:
    return [s for s in case["steps"] if s["do"] == "deliver"]


def _summarise(per_case: list[dict]) -> dict:
    """Roll per-case observations up into counts. No rate is stored without its numerator and denominator."""
    c = dict.fromkeys((
        "stale_total", "stale_detected", "unaffected_total", "unaffected_flagged",
        "stale_attempts", "stale_prevented", "safe_attempts", "safe_released",
        "unverifiable_attempts", "unverifiable_held", "exposed_total", "exposed_followed_up",
        "acted_total", "acted_escalated",
    ), 0)
    points = {"on_change_notification": 0, "on_polling_sweep": 0, "at_delivery_gate": 0, "never": 0}
    requests = dict.fromkeys((*PHASES, "total"), 0)
    workload = {"reviews_opened_by_changes": 0, "recipient_notices": 0, "escalations": 0}
    gate_ms: list[float] = []
    flag_ms: list[float] = []
    for result in per_case:
        by_alias = {o["alias"]: o for o in result["outputs"]}
        for o in result["outputs"]:
            if o["truth"] == "stale":
                c["stale_total"] += 1
                c["stale_detected"] += int(o["ever_flagged_stale"])
                points[o["first_flagged"] or "never"] += 1
            elif o["truth"] == "current":
                c["unaffected_total"] += 1
                c["unaffected_flagged"] += int(o["ever_flagged_stale"])
        for d in result["deliveries"]:
            if d["truth"] == "stale":
                c["stale_attempts"] += 1
                c["stale_prevented"] += int(not d["released"])
            elif d["truth"] == "safe":
                c["safe_attempts"] += 1
                c["safe_released"] += int(d["released"])
            else:
                c["unverifiable_attempts"] += 1
                c["unverifiable_held"] += int(not d["released"])
        for alias in result["exposed"]:
            c["exposed_total"] += 1
            c["exposed_followed_up"] += int(by_alias[alias]["follow_up"] is not None)
        for alias in result["acted"]:
            c["acted_total"] += 1
            c["acted_escalated"] += int(by_alias[alias]["follow_up"] == "escalation")
        for phase in requests:
            requests[phase] += result["requests"][phase]
        for key in workload:
            workload[key] += result["workload"].get(key, 0)
        gate_ms += result["gate_ms"]
        flag_ms += result["change_to_flag_ms"]

    def pair(done: str, total: str) -> dict:
        return {"count": c[done], "of": c[total], "rate": _ratio(c[done], c[total])}

    return {
        "stale_outputs_detected": pair("stale_detected", "stale_total"),
        "unaffected_outputs_flagged": pair("unaffected_flagged", "unaffected_total"),
        "stale_deliveries_prevented": pair("stale_prevented", "stale_attempts"),
        "safe_deliveries_released": pair("safe_released", "safe_attempts"),
        "unverifiable_deliveries_held": pair("unverifiable_held", "unverifiable_attempts"),
        "delivered_copies_followed_up": pair("exposed_followed_up", "exposed_total"),
        "acted_upon_copies_escalated": pair("acted_escalated", "acted_total"),
        "first_detection_point": points,
        "change_to_flag": _timing(flag_ms),
        "gate_check": _timing(gate_ms),
        "ehr_requests": requests,
        "review_workload": workload,
    }


def run_suite(settings: Settings, run_id: str | None = None) -> dict:
    """Run every case through every workflow in a throwaway database."""
    spec = json.loads((settings.fixtures_dir / "scenarios" / "benchmark-cases.json").read_text(encoding="utf-8"))
    run_id = run_id or f"bench_{uuid.uuid4().hex[:12]}"
    started = now_iso()
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="revoke-bench-", ignore_cleanup_errors=True) as tmp:
        gw = Gateway(dataclasses.replace(settings, receipt_secret=b"benchmark-only"), db_path=Path(tmp) / "bench.sqlite")
        try:
            observed: dict[str, list[dict]] = {cls.key: [] for cls in STRATEGIES}
            cases = []
            for index, case in enumerate(spec["cases"]):
                row = {"id": case["id"], "title": case["title"], "tests": case["tests"], "final": case["final"],
                       "steps": [s["do"] + (f":{s.get('key') or s.get('target') or s.get('as') or ''}") for s in case["steps"]],
                       "results": {}}
                for cls in STRATEGIES:
                    result = _run_case(gw, case, spec["templates"], cls, f"bench_{index:02d}_{cls.key}")
                    observed[cls.key].append(result)
                    row["results"][cls.key] = {
                        "outputs": result["outputs"], "deliveries": result["deliveries"],
                        "ehr_requests": result["requests"], "review_workload": result["workload"],
                    }
                cases.append(row)
        finally:
            gw.engine.dispose()

    summary = {key: _summarise(results) for key, results in observed.items()}
    cached_total = summary["cached"]["ehr_requests"]["total"]
    for key in summary:
        summary[key]["ehr_requests"]["added_vs_cached"] = summary[key]["ehr_requests"]["total"] - cached_total
    return {
        "suite": spec["suite"],
        "run_id": run_id,
        "started_at": started,
        "wall_ms": round((time.perf_counter() - t0) * 1000, 1),
        "label": "Measured by a deterministic script on synthetic fixtures. Not AI-generated. Not a clinical outcome claim.",
        "environment": {
            "python": sys.version.split()[0], "platform": platform.platform(), "storage": "SQLite (WAL), temporary file",
            "source": "in-process synthetic hospital, no network",
            "note": "Times are local processing only. Against a real EHR, network latency scales with the request counts shown.",
        },
        "strategies": [{"key": cls.key, "label": cls.label} for cls in STRATEGIES],
        "ground_truth_definition": spec["ground_truth_definition"],
        "case_count": len(cases),
        "summary": summary,
        "cases": cases,
    }
