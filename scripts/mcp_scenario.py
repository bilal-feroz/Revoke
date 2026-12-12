"""Run the whole REVOKE scenario from the command line, as an MCP client.

    backend/.venv/Scripts/python scripts/mcp_scenario.py            (Windows)
    backend/.venv/bin/python scripts/mcp_scenario.py                (macOS, Linux)

The agent's side goes over MCP (Streamable HTTP) with the official SDK client: begin a run, read
evidence, register a draft, ask the gate. The parts that are not an agent's to do go over REST, as
they would in a hospital: the chart changes, and a person approves. Approval is deliberately not an
MCP tool.

Everything printed comes from the running gateway. The script exits non-zero if a step does not
behave as documented. Synthetic data only.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid

import httpx
from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

WORKSPACE, PATIENT, ENCOUNTER = "ws_demo", "SYN-104", "ENC-9001"
failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{f'  ({detail})' if detail else ''}")
    if not ok:
        failures.append(label)


def step(number: int, title: str) -> None:
    print(f"\n{number}. {title}")


async def main(base: str) -> int:
    rest = httpx.AsyncClient(base_url=base, timeout=30)
    token = (await rest.post("/api/session", json={"demo_token": os.environ.get("REVOKE_DEMO_TOKEN")})).json()["token"]
    rest.headers["X-Revoke-Session"] = token
    await rest.post("/api/demo/reset")

    target: object = f"{base}/mcp"
    if os.environ.get("REVOKE_MCP_TOKEN"):
        http = create_mcp_http_client(headers={"Authorization": f"Bearer {os.environ['REVOKE_MCP_TOKEN']}"})
        target = streamable_http_client(f"{base}/mcp", http_client=http)

    async with Client(target) as mcp:
        async def call(tool: str, **arguments) -> dict:
            result = await mcp.call_tool(tool, {"workspace_id": WORKSPACE, **arguments})
            return result.structured_content

        async def draft(prior: str | None = None) -> str:
            """One agent run: read what the draft relies on, then register it. No dependency list is sent."""
            run = (await call("revoke_begin_run", patient_id=PATIENT, encounter_id=ENCOUNTER, agent_id="cli-agent",
                              purpose="discharge_documentation", runner="external"))["data"]["run_id"]
            potassium = (await call("revoke_read_evidence", run_id=run, resource_type="Observation", resource_id="OBS-17"))["data"]
            creatinine = (await call("revoke_read_evidence", run_id=run, resource_type="Observation", resource_id="OBS-18"))["data"]
            allergies = (await call("revoke_search_evidence", run_id=run, resource_type="AllergyIntolerance",
                                    params={"clinical-status": "active"}))["data"]
            value = lambda e: f"{e['fields'].get('value')} {e['fields'].get('unit') or ''}".strip()  # noqa: E731
            text = (f"CLI client draft, not AI-generated, synthetic data. Potassium {value(potassium)}. "
                    f"Creatinine {value(creatinine)}. Active allergies on record: {allergies['result_count']}.")
            key = f"cli-{uuid.uuid4().hex}"
            if prior:
                registered = await call("revoke_register_replacement", run_id=run, prior_artifact_id=prior, draft_content=text, idempotency_key=key)
            else:
                registered = await call("revoke_register_artifact", run_id=run, artifact_type="discharge_documentation_draft",
                                        draft_content=text, idempotency_key=key)
            if not registered["ok"]:
                raise SystemExit(f"registration failed: {registered['error']}")
            data = registered["data"]
            print(f"       {text}")
            print(f"       registered {data['artifact_id']} rev {data.get('revision')} with {len(data.get('dependencies', []))} dependencies attached by the gateway")
            return data["artifact_id"]

        step(1, "Tools the gateway exposes")
        tools = [t.name for t in (await mcp.list_tools()).tools]
        print("       " + ", ".join(t.removeprefix("revoke_") for t in tools))
        check("no approval tool is exposed to agents", not any("approv" in t or "decision" in t for t in tools))

        step(2, "Agent reads the chart and registers a draft")
        first = await draft()
        verdict = (await call("revoke_validate_artifact", artifact_id=first, requested_use="export"))["data"]
        check("evidence is current", verdict["evidence_state"] == "CURRENT", verdict["evidence_state"])
        check("export is refused until a person approves", not verdict["permitted"], ", ".join(verdict["reason_codes"]))

        step(3, "The lab corrects potassium at the source")
        changed = (await rest.post("/api/demo/events/correct_potassium", json={"notify": True})).json()
        hit = [a for outcome in changed.get("outcomes", []) for a in outcome.get("impacted_artifact_ids", [])]
        check("the gateway flags the draft without being asked", first in hit, f"{len(hit)} impacted")
        verdict = (await call("revoke_validate_artifact", artifact_id=first, requested_use="export"))["data"]
        check("the draft is now stale", verdict["evidence_state"] == "STALE", ", ".join(verdict["reason_codes"]))

        step(4, "Agent host asks to deliver the stale draft")
        refused = await call("revoke_request_delivery", artifact_id=first)
        check("delivery is refused", not refused["ok"] and refused["error"]["code"] == "DELIVERY_DENIED",
              (refused.get("error") or {}).get("code", "released"))

        step(5, "What changed")
        diffs = [d for impact in (await call("revoke_get_impacts", artifact_id=first))["data"]["impacts"] for d in impact.get("diff", [])]
        for diff in diffs:
            print(f"       {diff['label']}: {diff['old']} -> {diff['new']}")
        check("the old and new value are both reported", any(str(d["old"]) == "6.8" and str(d["new"]) == "4.1" for d in diffs), f"{len(diffs)} field(s) differ")

        step(6, "Agent regenerates from fresh evidence")
        second = await draft(prior=first)
        verdict = (await call("revoke_validate_artifact", artifact_id=second, requested_use="deliver"))["data"]
        check("the replacement is current but not approved", verdict["evidence_state"] == "CURRENT" and not verdict["permitted"],
              ", ".join(verdict["reason_codes"]))

        step(7, "A person approves the new revision (console action, over REST)")
        # Taking the reviewer role returns a new signed token; the operator token stays an operator.
        rest.headers["X-Revoke-Session"] = (await rest.post("/api/session/reviewer")).json()["token"]
        packet = (await rest.post(f"/api/artifacts/{second}/review-packet", json={})).json()
        decided = await rest.post(f"/api/reviews/{packet['review']['review_id']}/decision", json={"decision": "approve", "note": "CLI walkthrough"})
        check("approval recorded", decided.status_code == 200, f"HTTP {decided.status_code}")

        step(8, "Delivery through the gate")
        released = await call("revoke_request_delivery", artifact_id=second)
        check("released with a signed receipt", released["ok"] and bool(released["data"].get("receipt")),
              (released.get("error") or {}).get("code", ""))
        if not released["ok"]:
            return 1
        delivery_id, receipt = released["data"]["delivery_id"], released["data"]["receipt"]
        sink = (await rest.post("/api/gate/check-receipt", json={"delivery_id": delivery_id, "receipt": receipt})).json()
        check("the receiving system can verify the receipt", sink["signature_valid"] and sink["accept"])
        forged = (await rest.post("/api/gate/check-receipt", json={"delivery_id": delivery_id, "receipt": "0" * len(receipt)})).json()
        check("a forged receipt is rejected", not forged["accept"])

        step(9, "A new allergy is recorded after delivery")
        await rest.post("/api/demo/events/add_allergy", json={"notify": True})
        verdict = (await call("revoke_validate_artifact", artifact_id=second, requested_use="export"))["data"]
        check("the delivered draft is stale although no record it read was edited",
              verdict["evidence_state"] == "STALE" and "QUERY_RESULT_SET_CHANGED" in verdict["reason_codes"], ", ".join(verdict["reason_codes"]))
        sink = (await rest.post("/api/gate/check-receipt", json={"delivery_id": delivery_id, "receipt": receipt})).json()
        check("the receipt no longer clears the copy for use", not sink["accept"], f"revoked={sink['revoked']}")
        notices = (await rest.get("/api/demo/state")).json()["notices"]
        check("the recipient has a notice to acknowledge", any(n["artifact_id"] == second for n in notices), f"{len(notices)} notice(s)")

    await rest.aclose()
    print(f"\n{'All steps behaved as documented.' if not failures else f'{len(failures)} step(s) failed: ' + '; '.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default=os.environ.get("REVOKE_BASE_URL", "http://127.0.0.1:8000"), help="gateway address")
    args = parser.parse_args()
    try:
        sys.exit(asyncio.run(main(args.base.rstrip("/"))))
    except httpx.ConnectError:
        sys.exit(f"Could not reach the gateway at {args.base}. Start it first with scripts/run-demo.")
