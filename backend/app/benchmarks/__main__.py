"""Command line entry:  python -m app.benchmarks [--json] [--out FILE]"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..config import load_settings
from .runner import run_suite

ROWS = (
    ("Stale outputs detected", "stale_outputs_detected"),
    ("Unaffected outputs flagged", "unaffected_outputs_flagged"),
    ("Stale deliveries prevented", "stale_deliveries_prevented"),
    ("Safe deliveries released", "safe_deliveries_released"),
    ("Unverifiable deliveries held", "unverifiable_deliveries_held"),
    ("Delivered copies followed up", "delivered_copies_followed_up"),
    ("Acted-upon copies escalated", "acted_upon_copies_escalated"),
)


def _pair(value: dict) -> str:
    rate = "N/A" if value["rate"] is None else f"{value['rate'] * 100:.0f}%"
    return f"{value['count']}/{value['of']} ({rate})"


def _ms(value: dict) -> str:
    return "N/A" if value["median_ms"] is None else f"{value['median_ms']:.1f} ms (n={value['samples']})"


def render(results: dict) -> str:
    keys = [s["key"] for s in results["strategies"]]
    labels = [s["label"] for s in results["strategies"]]
    width, col = 30, 40
    lines = [
        f"REVOKE benchmark  {results['suite']}  {results['case_count']} cases  {results['wall_ms']:.0f} ms",
        results["label"],
        "",
        "".ljust(width) + "".join(label.ljust(col) for label in labels),
    ]
    summary = results["summary"]
    for title, field in ROWS:
        lines.append(title.ljust(width) + "".join(_pair(summary[k][field]).ljust(col) for k in keys))
    lines.append("First detection point".ljust(width) + "".join(
        ", ".join(f"{name.split('_')[-1]} {count}" for name, count in summary[k]["first_detection_point"].items() if count).ljust(col)
        for k in keys))
    lines.append("Change to flag (median)".ljust(width) + "".join(_ms(summary[k]["change_to_flag"]).ljust(col) for k in keys))
    lines.append("Gate check (median)".ljust(width) + "".join(_ms(summary[k]["gate_check"]).ljust(col) for k in keys))
    lines.append("EHR requests (total)".ljust(width) + "".join(str(summary[k]["ehr_requests"]["total"]).ljust(col) for k in keys))
    for phase in ("generation", "approval", "change_handling", "delivery_gate", "added_vs_cached"):
        lines.append(f"  {phase.replace('_', ' ')}".ljust(width) + "".join(str(summary[k]["ehr_requests"][phase]).ljust(col) for k in keys))
    lines.append("Reviews opened by changes".ljust(width) + "".join(
        str(summary[k]["review_workload"]["reviews_opened_by_changes"]).ljust(col) for k in keys))
    lines.append("Notices / escalations".ljust(width) + "".join(
        f"{summary[k]['review_workload']['recipient_notices']} / {summary[k]['review_workload']['escalations']}".ljust(col) for k in keys))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.benchmarks", description="Run the REVOKE benchmark suite on synthetic data.")
    parser.add_argument("--json", action="store_true", help="print machine-readable results only")
    parser.add_argument("--out", type=Path, help="also write the results as JSON to this file")
    args = parser.parse_args()

    results = run_suite(load_settings())
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results) if args.json else render(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
