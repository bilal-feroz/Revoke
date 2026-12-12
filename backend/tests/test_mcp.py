"""The MCP surface, exercised with the SDK's real client (in-process and over stdio)."""
import asyncio
import os
import sys
import uuid
from pathlib import Path

from mcp import Client, StdioServerParameters

from app.domain import scenario
from app.mcp.server import TOOL_NAMES, build_mcp_server
from app.storage.models import McpCall

from .conftest import ENCOUNTER, PATIENT, WS

BACKEND = Path(__file__).resolve().parents[1]


def session(gw, script):
    """Run ``script(call)`` against an in-process server; ``call`` returns (envelope, is_error)."""

    async def main():
        async with Client(build_mcp_server(gw)) as client:
            async def call(tool, **arguments):
                result = await client.call_tool(tool, arguments)
                return result.structured_content, bool(result.is_error)

            return await script(client, call)

    return asyncio.run(main())


async def begin(call, patient=PATIENT, encounter=ENCOUNTER):
    envelope, _ = await call("revoke_begin_run", workspace_id=WS, patient_id=patient, encounter_id=encounter,
                             agent_id="mcp-test-agent", purpose="test", runner="external")
    return envelope["data"]["run_id"]


def test_tool_list_is_exactly_the_documented_surface(gw):
    async def script(client, _call):
        return (await client.list_tools()).tools

    tools = session(gw, script)
    assert sorted(t.name for t in tools) == sorted(TOOL_NAMES)
    assert all(t.description and t.input_schema and t.output_schema for t in tools)


def test_no_tool_lets_an_agent_approve_or_change_the_chart(gw):
    async def script(client, _call):
        return [t.name for t in (await client.list_tools()).tools]

    names = " ".join(session(gw, script))
    for forbidden in ("approve", "decide", "review_decision", "reset", "event", "fault", "write", "fetch", "exec"):
        assert forbidden not in names


def test_full_agent_path_over_mcp(gw):
    async def script(_client, call):
        run_id = await begin(call)
        read, read_error = await call("revoke_read_evidence", workspace_id=WS, run_id=run_id,
                                      resource_type="Observation", resource_id="OBS-17")
        found, _ = await call("revoke_search_evidence", workspace_id=WS, run_id=run_id,
                              resource_type="AllergyIntolerance", params={})
        registered, _ = await call("revoke_register_artifact", workspace_id=WS, run_id=run_id,
                                   artifact_type="handover_draft", draft_content="Potassium as retrieved.",
                                   idempotency_key=f"mcp-{uuid.uuid4().hex}")
        artifact_id = registered["data"]["artifact_id"]
        verdict, _ = await call("revoke_validate_artifact", workspace_id=WS, artifact_id=artifact_id, requested_use="export")
        denied, denied_error = await call("revoke_request_delivery", workspace_id=WS, artifact_id=artifact_id)
        return read, read_error, found, registered, verdict, denied, denied_error

    read, read_error, found, registered, verdict, denied, denied_error = session(gw, script)
    assert read["ok"] and not read_error and read["trace_id"]
    assert read["data"]["fields"]["value"] == 6.8
    assert found["data"]["result_count"] == 1
    assert registered["data"]["evidence_count"] == 2 and registered["data"]["query_count"] == 1
    assert verdict["data"]["permitted"] is False and verdict["data"]["reason_codes"] == ["REVIEW_NOT_APPROVED"]
    assert denied_error and denied["error"]["code"] == "DELIVERY_DENIED"


def test_refusals_come_back_as_structured_errors(gw):
    async def script(_client, call):
        run_id = await begin(call)
        return [
            await call("revoke_read_evidence", workspace_id=WS, run_id=run_id, resource_type="Observation", resource_id="OBS-90"),
            await call("revoke_read_evidence", workspace_id=WS, run_id=run_id, resource_type="MedicationRequest", resource_id="MR-1"),
            await call("revoke_read_evidence", workspace_id="ws_nope", run_id=run_id, resource_type="Observation", resource_id="OBS-17"),
            await call("revoke_register_artifact", workspace_id=WS, run_id=run_id, artifact_type="note_draft",
                       draft_content="x", idempotency_key="mcp-key-0001"),
            await call("revoke_search_evidence", workspace_id=WS, run_id=run_id, resource_type="Observation",
                       params={"_include": "Observation:patient"}),
        ]

    results = session(gw, script)
    codes = [envelope["error"]["code"] for envelope, _ in results]
    assert codes == ["SCOPE_MISMATCH", "UNSUPPORTED_RESOURCE", "WORKSPACE_NOT_FOUND", "MISSING_DEPENDENCIES", "UNSUPPORTED_RESOURCE"]
    assert results[4][0]["error"]["detail"]["allowed_params"] == ["category", "code"]  # an agent cannot widen a search
    assert all(is_error and envelope["ok"] is False and envelope["error"]["remediation"] for envelope, is_error in results)


def test_an_agent_cannot_register_against_a_version_it_made_up(gw):
    async def script(_client, call):
        run_id = await begin(call)
        await call("revoke_read_evidence", workspace_id=WS, run_id=run_id, resource_type="Observation", resource_id="OBS-17")
        return await call("revoke_register_artifact", workspace_id=WS, run_id=run_id, artifact_type="note_draft",
                          draft_content="claims a newer potassium", idempotency_key=f"mcp-{uuid.uuid4().hex}",
                          declared_evidence_ids=["ev_000000000042"])

    envelope, is_error = session(gw, script)
    assert is_error and envelope["error"]["code"] == "INVALID_EVIDENCE"


def test_change_made_through_the_hospital_is_visible_to_the_agent_tools(gw):
    async def script(_client, call):
        run_id = await begin(call)
        await call("revoke_read_evidence", workspace_id=WS, run_id=run_id, resource_type="Observation", resource_id="OBS-17")
        registered, _ = await call("revoke_register_artifact", workspace_id=WS, run_id=run_id, artifact_type="note_draft",
                                   draft_content="potassium note", idempotency_key=f"mcp-{uuid.uuid4().hex}")
        artifact_id = registered["data"]["artifact_id"]
        scenario.apply_source_event(gw, WS, "correct_potassium")
        impacts, _ = await call("revoke_get_impacts", workspace_id=WS, artifact_id=artifact_id)
        packet, _ = await call("revoke_get_review_packet", workspace_id=WS, artifact_id=artifact_id)
        verdict, _ = await call("revoke_validate_artifact", workspace_id=WS, artifact_id=artifact_id, requested_use="export")

        fresh_run = await begin(call)
        fresh, _ = await call("revoke_read_evidence", workspace_id=WS, run_id=fresh_run, resource_type="Observation", resource_id="OBS-17")
        replacement, _ = await call("revoke_register_replacement", workspace_id=WS, run_id=fresh_run, prior_artifact_id=artifact_id,
                                    draft_content="potassium note, corrected", idempotency_key=f"mcp-{uuid.uuid4().hex}")
        return impacts, packet, verdict, fresh, replacement

    impacts, packet, verdict, fresh, replacement = session(gw, script)
    assert impacts["data"]["impacts"][0]["reason_code"] == "EVIDENCE_SUPERSEDED"
    assert packet["data"]["can_approve"] is False
    assert verdict["data"]["evidence_state"] == "STALE"
    assert fresh["data"]["fields"]["value"] == 4.1 and fresh["data"]["source_version"] == "2"
    assert replacement["data"]["revision"] == 2 and replacement["data"]["review_state"] == "REVIEW_REQUIRED"


def test_every_call_is_logged_with_its_trace_id(gw, flow):
    async def script(_client, call):
        run_id = await begin(call)
        ok, _ = await call("revoke_read_evidence", workspace_id=WS, run_id=run_id, resource_type="Observation", resource_id="OBS-17")
        bad, _ = await call("revoke_read_evidence", workspace_id=WS, run_id=run_id, resource_type="Observation", resource_id="OBS-90")
        return ok["trace_id"], bad["trace_id"]

    ok_trace, bad_trace = session(gw, script)
    logged = {c["trace_id"]: c for c in flow.rows(McpCall)}
    assert logged[ok_trace]["ok"] is True and logged[ok_trace]["tool"] == "revoke_read_evidence"
    assert logged[bad_trace]["ok"] is False and logged[bad_trace]["error_code"] == "SCOPE_MISMATCH"


def test_stdio_server_speaks_mcp_to_a_subprocess_client(tmp_path):
    """Launch `python -m app.mcp.stdio` the way a desktop MCP client would."""
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "app.mcp.stdio"], cwd=str(BACKEND),
        env={**os.environ, "REVOKE_DB_PATH": str(tmp_path / "stdio.sqlite")},
    )

    async def main():
        async with Client(params) as client:
            tools = [t.name for t in (await client.list_tools()).tools]
            begun = await client.call_tool("revoke_begin_run", {
                "workspace_id": scenario.DEMO_WORKSPACE, "patient_id": PATIENT, "encounter_id": ENCOUNTER,
                "agent_id": "stdio-test-agent", "purpose": "test", "runner": "external"})
            read = await client.call_tool("revoke_read_evidence", {
                "workspace_id": scenario.DEMO_WORKSPACE, "run_id": begun.structured_content["data"]["run_id"],
                "resource_type": "Observation", "resource_id": "OBS-17"})
            return tools, read.structured_content

    tools, read = asyncio.run(main())
    assert sorted(tools) == sorted(TOOL_NAMES)
    assert read["ok"] and read["data"]["source_identity"]["resource_id"] == "OBS-17"
