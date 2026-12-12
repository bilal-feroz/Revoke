"""The agent driver, the REST API, and the whole judge scenario over real HTTP."""
import asyncio
import dataclasses
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.agents.driver import AgentError, run_agent
from app.config import load_settings
from app.domain import scenario
from app.main import create_app
from app.mcp.server import build_mcp_server
from app.storage.models import Artifact, Dependency

from .conftest import ENCOUNTER, PATIENT, WS


# --------------------------------------------------------------------------- agent driver (in-process MCP)
def drive(gw, role, **kwargs):
    return asyncio.run(run_agent(gw.settings, build_mcp_server(gw), role, mode="fixture", workspace_id=WS,
                                 patient_id=PATIENT, encounter_id=ENCOUNTER, **kwargs))


def test_fixture_agent_registers_through_mcp_and_is_labelled_as_a_fixture(gw, flow):
    result = drive(gw, "discharge_documentation")
    assert result["ok"] and result["mode"] == "fixture" and result["model"] is None
    assert "not AI-generated" in result["label"]
    assert result["trace_check"]["handles_missing_from_registration"] == []

    artifact = flow.rows(Artifact, artifact_id=result["artifact_id"])[0]
    assert artifact["generator"] == "fixture"
    assert artifact["content"].startswith("DETERMINISTIC FIXTURE OUTPUT")
    assert "6.8" in artifact["content"]  # the draft restates what the tool returned


def test_handover_agent_declares_nothing_and_still_gets_its_dependencies(gw, flow):
    upstream = drive(gw, "discharge_documentation")["artifact_id"]
    handover = drive(gw, "shift_handover", upstream_artifact_id=upstream)
    edges = flow.rows(Dependency, artifact_id=handover["artifact_id"])
    assert {e["dependency_type"] for e in edges} == {"EVIDENCE", "ARTIFACT"}
    assert {e["origin"] for e in edges} == {"AUTO_CAPTURED"}

    flow.change("correct_potassium")
    assert flow.state(handover["artifact_id"])[0] == "STALE"


def test_agent_regenerates_a_stale_draft_from_fresh_evidence(gw, flow):
    first = drive(gw, "discharge_documentation")["artifact_id"]
    flow.change("correct_potassium")
    second = drive(gw, "discharge_documentation", prior_artifact_id=first)
    assert second["ok"]
    artifact = flow.rows(Artifact, artifact_id=second["artifact_id"])[0]
    assert artifact["revision"] == 2 and "4.1" in artifact["content"] and "6.8" not in artifact["content"]


def test_agent_reports_a_gateway_refusal_instead_of_inventing_a_result(gw, flow):
    flow.fault("hospital_unavailable", True)
    result = drive(gw, "hematology_note")
    assert result["ok"] is False and result["artifact_id"] is None
    assert "SOURCE_UNAVAILABLE" in result["error"]
    assert flow.rows(Artifact) == []


def test_llm_mode_without_credentials_fails_honestly(gw):
    settings = dataclasses.replace(gw.settings, anthropic_api_key=None, anthropic_auth_token=None)
    with pytest.raises(AgentError, match="No Claude API credentials"):
        asyncio.run(run_agent(settings, build_mcp_server(gw), "hematology_note", mode="llm", workspace_id=WS,
                              patient_id=PATIENT, encounter_id=ENCOUNTER))


# --------------------------------------------------------------------------- REST API (in-process)
@pytest.fixture()
def api(tmp_path):
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "api.sqlite", receipt_secret=b"test-secret",
                                   demo_token=None, mcp_token=None)
    with TestClient(create_app(settings)) as client:
        yield client


def operator(client):
    return {"X-Revoke-Session": client.post("/api/session", json={}).json()["token"]}


def test_reads_are_open_and_changes_need_a_session(api):
    assert api.get("/api/health").json()["ok"] is True
    assert api.get("/api/demo/state").status_code == 200
    for path in ("/api/demo/reset", "/api/demo/events/correct_potassium", "/api/demo/sweep"):
        refused = api.post(path, json={})
        assert refused.status_code == 401 and refused.json()["error"]["code"] == "NOT_AUTHORIZED"
    assert api.post("/api/demo/reset", headers=operator(api)).status_code == 200


def test_no_endpoint_leaks_a_configured_secret(tmp_path):
    secrets = dict(anthropic_api_key="sk-ant-CANARY-1", anthropic_auth_token="tok-CANARY-2", sandcovery_api_key="ak_CANARY-3",
                   demo_token="demo-CANARY-4", mcp_token="mcp-CANARY-5")
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "leak.sqlite", receipt_secret=b"receipt-CANARY-6", **secrets)
    with TestClient(create_app(settings)) as client:
        headers = {"X-Revoke-Session": client.post("/api/session", json={"demo_token": "demo-CANARY-4"}).json()["token"]}
        pages = [client.get(path).text for path in ("/api/health", "/api/runtime", "/api/integrations", "/api/demo/state",
                                                    "/api/events", "/api/benchmarks", "/api/openapi.json")]
        pages.append(client.post("/api/demo/reset", headers=headers).text)
    assert "CANARY" not in "".join(pages)
    runtime = json.loads(pages[1])
    assert runtime["agent"]["llm_configured"] is True  # reported as a boolean, never as a value
    assert runtime["sandcovery"]["state"] == "configured" and len(runtime["mcp"]["tools"]) == 10


def test_integrations_are_reported_truthfully_without_credentials(api):
    runtime = api.get("/api/runtime").json()
    assert runtime["sandcovery"]["state"] in ("not_connected", "configured")
    assert api.get("/api/integrations").json()["oracle"]["last_check"] is None  # nothing is claimed before a real check


def test_unknown_inputs_get_the_error_envelope(api):
    headers = operator(api)
    assert api.post("/api/demo/events/drop_tables", json={}, headers=headers).json()["error"]["code"] == "INVALID_INPUT"
    assert api.get("/api/artifacts/art_nope").status_code == 404
    bad = api.post("/api/artifacts/art_nope/deliver", json={"channel": "fax"}, headers=headers)
    assert bad.status_code == 422 and bad.json()["error"]["detail"]["fields"][0]["field"] == "channel"
    assert api.post("/api/demo/run-agent", json={"role": "discharge_documentation", "mode": "llm"}, headers=headers).status_code in (422, 502)


def test_demo_token_gates_session_creation(tmp_path):
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "token.sqlite", demo_token="let-me-in")
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/session", json={}).status_code == 401
        assert client.post("/api/session", json={"demo_token": "wrong"}).status_code == 401
        assert client.post("/api/session", json={"demo_token": "let-me-in"}).status_code == 200


def test_mcp_endpoint_can_be_put_behind_a_bearer_token(tmp_path):
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "mcp.sqlite", mcp_token="agent-host-token")
    with TestClient(create_app(settings)) as client:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        assert client.post("/mcp", json=body).status_code == 401
        allowed = client.post("/mcp", json=body, headers={"Authorization": "Bearer agent-host-token",
                                                          "Accept": "application/json, text/event-stream"})
        assert allowed.status_code != 401


# --------------------------------------------------------------------------- the judge scenario over real HTTP
@pytest.fixture()
def live(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "live.sqlite", host="127.0.0.1", port=port,
                                   receipt_secret=b"test-secret", demo_token=None, mcp_token=None)
    server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "server did not start"
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60) as client:
        yield client
    server.should_exit = True
    thread.join(timeout=10)


def test_judge_scenario_end_to_end_over_http_and_streamable_mcp(live):
    headers = {"X-Revoke-Session": live.post("/api/session", json={}).json()["token"]}
    live.post("/api/demo/reset", headers=headers)

    # 1. Three agents draft through MCP over Streamable HTTP.
    ids = {}
    for role in ("discharge_documentation", "shift_handover", "hematology_note"):
        run = live.post("/api/demo/run-agent", json={"role": role, "mode": "fixture"}, headers=headers).json()
        assert run["ok"] and run["transport"] == "streamable-http", run
        ids[role] = run["artifact_id"]
    discharge, handover, hematology = ids.values()

    def states():
        return {a["artifact_id"]: (a["evidence_state"], a["review_state"], a["delivery_state"])
                for a in live.get("/api/demo/state").json()["artifacts"]}

    # 2. The laboratory corrects potassium. Exactly the two dependent drafts go stale.
    event = live.post("/api/demo/events/correct_potassium", json={}, headers=headers).json()
    assert set(event["outcomes"][0]["impacted_artifact_ids"]) == {discharge, handover}
    now = states()
    assert now[discharge][0] == now[handover][0] == "STALE" and now[hematology][0] == "CURRENT"

    # 3. The diff is inspectable and the gate refuses the stale draft.
    impact = live.get("/api/impacts", params={"artifact_id": discharge}).json()["impacts"][0]
    assert {d["path"] for d in impact["diff"]} >= {"value.value", "status"}
    refused = live.post(f"/api/artifacts/{discharge}/deliver", json={}, headers=headers)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "DELIVERY_DENIED"

    # 4. The agent regenerates from fresh evidence; a human reviewer approves; the gate releases it.
    fresh = live.post(f"/api/artifacts/{discharge}/regenerate", json={"mode": "fixture"}, headers=headers).json()
    assert fresh["ok"], fresh
    review = next(r for r in live.get("/api/reviews").json()["reviews"] if r["artifact_id"] == fresh["artifact_id"] and r["state"] == "OPEN")
    decision_url = f"/api/reviews/{review['review_id']}/decision"
    assert live.post(decision_url, json={"decision": "approve"}, headers=headers).status_code == 401  # operator is not a reviewer
    live.post("/api/session/reviewer", headers=headers)
    assert live.post(decision_url, json={"decision": "approve"}, headers=headers).json()["review_state"] == "APPROVED"
    released = live.post(f"/api/artifacts/{fresh['artifact_id']}/deliver", json={}, headers=headers).json()
    check = live.post("/api/gate/check-receipt", json={"delivery_id": released["delivery_id"], "receipt": released["receipt"]}).json()
    assert check["accept"] is True

    # 5. The unrelated draft was never touched.
    assert states()[hematology] == ("CURRENT", "DRAFT", "NOT_DELIVERED")

    # 6. A new allergy arrives after delivery: the delivered copy is flagged and a notice is raised.
    live.post("/api/demo/events/add_allergy", json={}, headers=headers)
    assert states()[fresh["artifact_id"]] == ("STALE", "REVIEW_REQUIRED", "DELIVERED")
    notices = live.get("/api/demo/state").json()["notices"]
    assert [(n["kind"], n["state"]) for n in notices] == [("RECIPIENT_NOTICE", "OPEN")]
    assert live.post("/api/gate/check-receipt", json={"delivery_id": released["delivery_id"], "receipt": released["receipt"]}).json()["revoked"] is True
    acknowledged = live.post(f"/api/notices/{notices[0]['notice_id']}/acknowledge", json={"note": "ward informed"}, headers=headers).json()
    assert acknowledged["state"] == "ACKNOWLEDGED"
