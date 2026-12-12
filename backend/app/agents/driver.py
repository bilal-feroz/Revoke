"""The one agent driver. It talks to REVOKE only through a real MCP client.

Two interchangeable "brains" decide which tools to call:

* ``llm``      Claude chooses the calls and writes the draft (needs credentials).
* ``fixture``  a deterministic script makes the same kind of calls and fills a
               fixed template from what the tools return. Its output is labelled
               as fixture output and is never presented as AI-generated.

Both go through the same MCP session, the same tools and the same server-side
rules. Neither can register a dependency the server did not issue.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.types import Implementation

from ..config import Settings
from .roles import ROLES, SYSTEM_PROMPT, Role

AGENT_TOOLS = (
    "revoke_begin_run",
    "revoke_read_evidence",
    "revoke_search_evidence",
    "revoke_read_artifact",
    "revoke_register_artifact",
    "revoke_register_replacement",
    "revoke_validate_artifact",
)
MAX_TURNS = 16


class AgentError(Exception):
    """The agent run could not be completed. The message is shown to the operator as-is."""


@dataclass
class Task:
    role: Role
    workspace_id: str
    patient_id: str
    encounter_id: str | None
    upstream_artifact_id: str | None = None
    prior_artifact_id: str | None = None


@dataclass
class ToolSession:
    """Thin wrapper over the MCP client that keeps the client-side trace of every call."""

    client: Client
    trace: list[dict] = field(default_factory=list)

    async def call(self, tool: str, arguments: dict) -> dict:
        t0 = time.perf_counter()
        result = await self.client.call_tool(tool, arguments)
        envelope = result.structured_content
        if not isinstance(envelope, dict) or "ok" not in envelope:
            # The SDK rejected the call before it reached the gateway (schema validation).
            text = result.content[0].text if result.content else "tool call rejected"
            envelope = {
                "ok": False, "trace_id": None, "data": {}, "warnings": [],
                "error": {"code": "PROTOCOL_REJECTED", "message": text[:500], "remediation": "Fix the arguments.", "detail": {}},
            }
        self.trace.append(
            {
                "tool": tool,
                "arguments": arguments,
                "ok": bool(envelope["ok"]),
                "is_error": bool(result.is_error),
                "error_code": (envelope.get("error") or {}).get("code"),
                "trace_id": envelope.get("trace_id"),
                "duration_ms": round((time.perf_counter() - t0) * 1000, 3),
                "data": envelope.get("data") or {},
                "warnings": envelope.get("warnings") or [],
            }
        )
        return envelope


# --------------------------------------------------------------------------- deterministic fixture brain
def _line(handle: dict) -> str:
    f = handle["fields"]
    label = f.get("display") or handle["source_identity"]["resource_id"]
    if f.get("resource_type") == "AllergyIntolerance":
        detail = f"clinical status {f.get('clinical_status')}, criticality {f.get('criticality')}, recorded {f.get('recorded')}"
    elif f.get("resource_type") == "DiagnosticReport":
        detail = f"status {f.get('source_status')}, conclusion as recorded: \"{f.get('conclusion')}\""
    else:
        detail = f"{f.get('value')} {f.get('unit')}, status {f.get('source_status')}, effective {f.get('effective')}"
    return f"- {label}: {detail} [{handle['evidence_id']}]"


async def fixture_brain(session: ToolSession, task: Task) -> str | None:
    role, ws = task.role, task.workspace_id

    async def must(tool: str, arguments: dict) -> dict:
        envelope = await session.call(tool, arguments)
        if not envelope["ok"]:
            error = envelope["error"]
            raise AgentError(f"{tool} was refused: {error['code']} - {error['message']}")
        return envelope["data"]

    run = await must(
        "revoke_begin_run",
        {"workspace_id": ws, "patient_id": task.patient_id, "encounter_id": task.encounter_id,
         "agent_id": role.agent_id, "purpose": role.key, "runner": "fixture"},
    )
    run_id = run["run_id"]

    handles = []
    for resource_type, resource_id in role.reads:
        handles.append(await must("revoke_read_evidence", {"workspace_id": ws, "run_id": run_id,
                                                           "resource_type": resource_type, "resource_id": resource_id}))
    query_lines = []
    for resource_type, params in role.searches:
        found = await must("revoke_search_evidence", {"workspace_id": ws, "run_id": run_id,
                                                      "resource_type": resource_type, "params": params})
        query_lines.append(f"{resource_type} on record at retrieval ({found['result_count']}) [{found['query_id']}]:")
        query_lines += [_line(h) for h in found["records"]] or ["- none returned"]
        handles += found["records"]

    upstream_lines = []
    if task.upstream_artifact_id:
        upstream = await must("revoke_read_artifact", {"workspace_id": ws, "run_id": run_id,
                                                       "artifact_id": task.upstream_artifact_id})
        upstream_lines = [
            f"Builds on {upstream['artifact_type']} revision {upstream['revision']} [{upstream['artifact_id']}], "
            f"whose evidence was {upstream['evidence_state']} when read."
        ]

    direct = [h for h in handles[: len(role.reads)]]
    text = "\n".join(
        [
            "DETERMINISTIC FIXTURE OUTPUT - fixed template, not AI-generated",
            "DRAFT - not reviewed - synthetic data",
            f"{role.title}. Patient {task.patient_id}, encounter {task.encounter_id}.",
            "",
            "Records as retrieved:",
            *[_line(h) for h in direct],
            *([""] + query_lines if query_lines else []),
            *([""] + upstream_lines if upstream_lines else []),
            "",
            "This draft restates retrieved records only and contains no clinical decision.",
        ]
    )

    key = f"fixture-{role.key}-{uuid.uuid4().hex[:16]}"
    if task.prior_artifact_id:
        registered = await must(
            "revoke_register_replacement",
            {"workspace_id": ws, "run_id": run_id, "prior_artifact_id": task.prior_artifact_id,
             "draft_content": text, "idempotency_key": key},
        )
    else:
        arguments = {"workspace_id": ws, "run_id": run_id, "artifact_type": role.artifact_type,
                     "draft_content": text, "idempotency_key": key}
        # The handover fixture deliberately declares nothing, to show that the gateway does not
        # rely on the agent's declarations.
        arguments["declared_evidence_ids"] = [h["evidence_id"] for h in handles] if role.declares_dependencies else []
        registered = await must("revoke_register_artifact", arguments)
    return registered["artifact_id"]


# --------------------------------------------------------------------------- LLM brain (Claude)
def _task_message(task: Task) -> str:
    lines = [
        f"workspace_id: {task.workspace_id}",
        f"patient_id: {task.patient_id}",
        f"encounter_id: {task.encounter_id}",
        f"agent_id: {task.role.agent_id}",
        f"purpose: {task.role.key}",
        'runner: "llm"',
        "",
        f"Task: {task.role.brief}",
    ]
    if task.upstream_artifact_id:
        lines.append(f"Upstream draft id to read: {task.upstream_artifact_id}")
    if task.prior_artifact_id:
        lines.append(
            f"This replaces a stale draft. Read fresh evidence in a new run, then register with "
            f"revoke_register_replacement and prior_artifact_id {task.prior_artifact_id}."
        )
    else:
        lines.append(f"Register with revoke_register_artifact and artifact_type {task.role.artifact_type}.")
    return "\n".join(lines)


async def llm_brain(session: ToolSession, task: Task, settings: Settings) -> str | None:
    import anthropic

    listed = await session.client.list_tools()
    tools = [
        {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
        for t in listed.tools
        if t.name in AGENT_TOOLS
    ]
    client = anthropic.AsyncAnthropic()  # credentials come from the environment, never from the browser
    messages: list[dict[str, Any]] = [{"role": "user", "content": _task_message(task)}]
    artifact_id: str | None = None

    for _turn in range(MAX_TURNS):
        try:
            # Server-side refusal fallback is enabled so a classifier decline is retried on a
            # fallback model inside the same call instead of silently ending the run.
            response = await client.beta.messages.create(
                model=settings.llm_model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                tools=tools,
                messages=messages,
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as exc:
            raise AgentError("Claude API rejected the credentials. Check ANTHROPIC_API_KEY or run `ant auth login`.") from exc
        except anthropic.RateLimitError as exc:
            raise AgentError("Claude API rate limit reached. Try again shortly.") from exc
        except anthropic.APIStatusError as exc:
            raise AgentError(f"Claude API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise AgentError("Could not reach the Claude API.") from exc

        if response.stop_reason == "refusal":
            raise AgentError("The model declined this request (stop_reason: refusal). No artifact was registered.")
        if response.stop_reason == "max_tokens":
            raise AgentError("The model hit max_tokens before finishing. No artifact was registered.")

        messages.append({"role": "assistant", "content": response.content})
        calls = [block for block in response.content if block.type == "tool_use"]
        if not calls:
            break

        results = []
        for block in calls:
            if block.name not in AGENT_TOOLS:
                results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                                "content": "This tool is not available to the drafting agent."})
                continue
            envelope = await session.call(block.name, dict(block.input))
            if envelope["ok"] and block.name in ("revoke_register_artifact", "revoke_register_replacement"):
                artifact_id = envelope["data"].get("artifact_id")
            results.append(
                {"type": "tool_result", "tool_use_id": block.id, "is_error": not envelope["ok"],
                 "content": json.dumps(envelope, ensure_ascii=False)}
            )
        # All results for one assistant turn go back in a single user message.
        messages.append({"role": "user", "content": results})
    else:
        raise AgentError(f"The agent did not finish within {MAX_TURNS} turns.")
    return artifact_id


# --------------------------------------------------------------------------- entry point
async def run_agent(
    settings: Settings,
    mcp_target: Any,
    role_key: str,
    *,
    mode: str,
    workspace_id: str,
    patient_id: str,
    encounter_id: str | None,
    upstream_artifact_id: str | None = None,
    prior_artifact_id: str | None = None,
) -> dict:
    """Run one role through MCP. ``mcp_target`` is a Streamable HTTP URL, or a server object in tests."""
    if role_key not in ROLES:
        raise AgentError(f"Unknown role {role_key!r}.")
    if mode not in ("fixture", "llm"):
        raise AgentError("mode must be fixture or llm.")
    if mode == "llm" and not settings.llm_configured:
        raise AgentError("No Claude API credentials are configured, so an LLM run is not possible. Use the fixture runner.")

    task = Task(ROLES[role_key], workspace_id, patient_id, encounter_id, upstream_artifact_id, prior_artifact_id)
    t0 = time.perf_counter()
    error: str | None = None
    artifact_id: str | None = None
    info = Implementation(name=f"revoke-demo-agent-{mode}", version="0.1.0")
    target = mcp_target
    if isinstance(mcp_target, str) and settings.mcp_token:
        # The gateway's MCP endpoint is token-protected; present the token like any other MCP client would.
        http_client = create_mcp_http_client(headers={"Authorization": f"Bearer {settings.mcp_token}"})
        target = streamable_http_client(mcp_target, http_client=http_client)
    async with Client(target, client_info=info) as client:
        session = ToolSession(client)
        try:
            if mode == "llm":
                artifact_id = await llm_brain(session, task, settings)
            else:
                artifact_id = await fixture_brain(session, task)
        except AgentError as exc:
            error = str(exc)

    # Client-side cross-check: every handle the agent was given versus what got registered.
    seen: list[str] = []
    registered_refs: list[str] = []
    for entry in session.trace:
        if not entry["ok"]:
            continue
        if entry["tool"] == "revoke_read_evidence":
            seen.append(entry["data"]["evidence_id"])
        elif entry["tool"] == "revoke_search_evidence":
            seen += [r["evidence_id"] for r in entry["data"].get("records", [])]
        elif entry["tool"] in ("revoke_register_artifact", "revoke_register_replacement"):
            registered_refs = [d["ref"] for d in entry["data"].get("dependencies", [])]
    seen = list(dict.fromkeys(seen))

    return {
        "ok": error is None and artifact_id is not None,
        "error": error or (None if artifact_id else "The agent finished without registering an artifact."),
        "mode": mode,
        "label": "Claude via MCP" if mode == "llm" else "Deterministic fixture runner via MCP (not AI-generated)",
        "model": settings.llm_model if mode == "llm" else None,
        "role": role_key,
        "artifact_id": artifact_id,
        "transport": "streamable-http" if isinstance(mcp_target, str) else "in-process",
        "mcp_calls": len(session.trace),
        "refused_calls": sum(1 for e in session.trace if not e["ok"]),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "trace_check": {
            "evidence_handles_received": len(seen),
            "handles_missing_from_registration": [e for e in seen if e not in registered_refs] if artifact_id else [],
        },
        "calls": [
            {k: e[k] for k in ("tool", "ok", "error_code", "trace_id", "duration_ms", "warnings")}
            for e in session.trace
        ],
    }
