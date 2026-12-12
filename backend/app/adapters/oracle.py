"""Read-only connectivity check against Oracle Health's public open FHIR R4 sandbox.

This is an integration proof, not an integration. It issues three GET requests
to the one allowlisted service root that Oracle documents as open and
read-only, and reports exactly what came back, including failures. It never
writes, never sends credentials, and its results are never mixed into the
synthetic workspace.

Service root as documented by Oracle (checked 2026-12-12):
https://docs.oracle.com/en/industries/health/millennium-platform-apis/mfrap/srv_root_url.html
"""
from __future__ import annotations

import time

import httpx

from ..domain import projection as proj

ORACLE_OPEN_ROOT = "https://fhir-open.cerner.com/r4/ec2458f2-1e24-41c8-b71b-0e701af7583d"
# A patient id present in the public sandbox's test data set. Not a real person.
SANDBOX_PATIENT = "12724066"
TIMEOUT_SECONDS = 20.0
_HEADERS = {"Accept": "application/fhir+json", "User-Agent": "revoke-prototype/0.1 (read-only sandbox check)"}


async def _get(client: httpx.AsyncClient, path: str, params: dict | None = None) -> dict:
    t0 = time.perf_counter()
    step = {"method": "GET", "path": path + ("?" + "&".join(f"{k}={v}" for k, v in (params or {}).items()) if params else "")}
    try:
        response = await client.get(f"{ORACLE_OPEN_ROOT}/{path}", params=params)
        step["http_status"] = response.status_code
        step["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        step["ok"] = response.status_code == 200
        step["body"] = response.json() if step["ok"] else None
        if not step["ok"]:
            step["error"] = f"HTTP {response.status_code}"
    except httpx.TimeoutException:
        step.update(ok=False, http_status=None, error=f"timed out after {TIMEOUT_SECONDS:.0f}s",
                    elapsed_ms=round((time.perf_counter() - t0) * 1000, 1), body=None)
    except (httpx.HTTPError, ValueError) as exc:
        step.update(ok=False, http_status=None, error=f"{type(exc).__name__}: {exc}"[:300],
                    elapsed_ms=round((time.perf_counter() - t0) * 1000, 1), body=None)
    return step


async def check_oracle_sandbox() -> dict:
    """Run the check. Returns a report whose ``ok`` is true only if every step really succeeded."""
    steps: list[dict] = []
    summary: dict = {}
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, headers=_HEADERS, follow_redirects=False) as client:
        # 1. CapabilityStatement
        step = await _get(client, "metadata")
        body = step.pop("body")
        if step["ok"] and isinstance(body, dict):
            software = body.get("software") or {}
            rest = (body.get("rest") or [{}])[0]
            supported = {r.get("type"): [i.get("code") for i in r.get("interaction", [])] for r in rest.get("resource", [])}
            step["result"] = {
                "resourceType": body.get("resourceType"),
                "fhirVersion": body.get("fhirVersion"),
                "software": software.get("name"),
                "observation_interactions": supported.get("Observation"),
                "diagnostic_report_interactions": supported.get("DiagnosticReport"),
                "allergy_intolerance_interactions": supported.get("AllergyIntolerance"),
            }
            summary["fhir_version"] = body.get("fhirVersion")
            summary["observation_history_supported"] = any(
                code in (supported.get("Observation") or []) for code in ("vread", "history-instance")
            )
        steps.append({"name": "Capability statement", **step})

        # 2. One laboratory Observation search
        step = await _get(client, "Observation", {"patient": SANDBOX_PATIENT, "category": "laboratory", "_count": "1"})
        body = step.pop("body")
        observation = None
        if step["ok"] and isinstance(body, dict):
            entries = [e.get("resource") for e in body.get("entry", []) if (e.get("resource") or {}).get("resourceType") == "Observation"]
            step["result"] = {"bundle_type": body.get("type"), "observations_returned": len(entries)}
            observation = entries[0] if entries else None
            if observation is None:
                step["ok"] = False
                step["error"] = "search succeeded but returned no Observation"
        steps.append({"name": "Laboratory observation search", **step})

        # 3. Read that Observation by id and run REVOKE's own projection over it
        if observation is not None:
            step = await _get(client, f"Observation/{observation['id']}")
            body = step.pop("body")
            if step["ok"] and isinstance(body, dict):
                try:
                    projection = proj.project(body)
                    meta = body.get("meta") or {}
                    step["result"] = {
                        "resource": f"Observation/{body.get('id')}",
                        "source_version": meta.get("versionId"),
                        "source_last_updated": meta.get("lastUpdated"),
                        "source_status": proj.source_status(projection),
                        "subject_verifiable": proj.subject_patient_id(projection) is not None,
                        "revoke_projection_sha256": proj.projection_hash(projection),
                        "projected_fields": sorted(projection.keys()),
                    }
                    summary["projection_ok"] = True
                except proj.ProjectionError as exc:
                    step["ok"] = False
                    step["error"] = f"projection failed: {exc}"
            steps.append({"name": "Observation read and REVOKE projection", **step})

    ok = len(steps) == 3 and all(s["ok"] for s in steps)
    return {
        "ok": ok,
        "status": "connected" if ok else "unavailable",
        "service_root": ORACLE_OPEN_ROOT,
        "mode": "read-only public sandbox",
        "writes_performed": 0,
        "steps": steps,
        "summary": summary,
        "caveat": "Public sandbox test data only. This proves read connectivity and that REVOKE's projection "
                  "accepts Oracle-served FHIR R4. It is not a hospital integration.",
    }
