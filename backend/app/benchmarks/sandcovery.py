"""Optional: run the benchmark suite in an isolated Sandcovery sandbox.

Endpoints, auth and request bodies follow Sandcovery's public API documentation:

    POST   /sandboxes                       {"slug", "ttl_seconds"}        -> {"id": "sbx_..."}
    PUT    /sandboxes/{id}/files/content    ?path=...  (octet-stream body)
    POST   /sandboxes/{id}/exec             {"command", "cwd", "timeout_seconds"} -> exit_code, stdout, stderr
    DELETE /sandboxes/{id}

Without SANDCOVERY_API_KEY this module reports "Sandcovery not connected" and does
nothing else. It never invents a result: every step returns what the API actually
answered, and a failed step fails the run. The command it executes is fixed here;
nothing a caller sends can change it.
"""
from __future__ import annotations

import io
import json
import tarfile
import time

import httpx

from ..config import REPO_ROOT, Settings

BASE_URL = "https://www.sandcovery.com/api/v1"
SANDBOX_SLUG = "sandcovery/2x4:cheapest"
TTL_SECONDS = 600
WORKDIR = "/tmp/revoke"
BUNDLE_PATH = "/tmp/revoke-bundle.tar.gz"

# The only commands this runner will ever execute, in order.
FIXED_STEPS: tuple[tuple[str, str, int], ...] = (
    ("unpack", f"mkdir -p {WORKDIR} && tar -xzf {BUNDLE_PATH} -C {WORKDIR}", 60),
    ("install", "python3 -m pip install --quiet --disable-pip-version-check sqlalchemy==2.1.10", 240),
    ("benchmark", f"cd {WORKDIR}/backend && python3 -m app.benchmarks --json", 240),
)


class SandcoveryError(Exception):
    """Shown to the operator as-is."""


def status(settings: Settings) -> dict:
    configured = bool(settings.sandcovery_api_key)
    return {
        "configured": configured,
        "state": "configured" if configured else "not_connected",
        "message": (
            "An API key is configured. Nothing has been sent to Sandcovery yet; a remote run is attempted only when you start one."
            if configured
            else "Sandcovery not connected. Set SANDCOVERY_API_KEY to run the benchmark suite in a remote sandbox. "
                 "The local runner needs no credentials."
        ),
        "base_url": BASE_URL,
        "fixed_command": FIXED_STEPS[-1][1],
    }


def _bundle() -> bytes:
    """Source needed to run the suite: backend/app and the synthetic fixtures. No .env, no database."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for relative in ("backend/app", "fixtures"):
            root = REPO_ROOT / relative
            for path in sorted(root.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts and path.suffix in (".py", ".json"):
                    tar.add(path, arcname=path.relative_to(REPO_ROOT).as_posix())
    return buffer.getvalue()


def _fail(step: str, response: httpx.Response) -> SandcoveryError:
    try:
        body = response.json()
        detail = body.get("error") or body.get("message") or body
    except ValueError:
        detail = response.text[:300]
    return SandcoveryError(f"Sandcovery {step} failed with HTTP {response.status_code}: {detail}")


async def run(settings: Settings, run_id: str) -> dict:
    if not settings.sandcovery_api_key:
        raise SandcoveryError("Sandcovery not connected: SANDCOVERY_API_KEY is not set on the server.")

    headers = {"Authorization": f"Bearer {settings.sandcovery_api_key}"}
    steps: list[dict] = []
    sandbox_id: str | None = None
    t0 = time.perf_counter()
    async with httpx.AsyncClient(base_url=BASE_URL, headers=headers, timeout=httpx.Timeout(300.0, connect=15.0)) as client:
        try:
            created = await client.post("/sandboxes", json={"slug": SANDBOX_SLUG, "ttl_seconds": TTL_SECONDS},
                                        headers={"Idempotency-Key": run_id})
            if created.status_code >= 400:
                raise _fail("sandbox creation", created)
            sandbox_id = created.json().get("id")
            if not sandbox_id:
                raise SandcoveryError("Sandcovery created a sandbox but the response carried no id; cannot continue.")
            steps.append({"step": "create", "ok": True, "sandbox_id": sandbox_id})

            bundle = _bundle()
            uploaded = await client.put(f"/sandboxes/{sandbox_id}/files/content", params={"path": BUNDLE_PATH},
                                        content=bundle, headers={"Content-Type": "application/octet-stream"})
            if uploaded.status_code >= 400:
                raise _fail("upload", uploaded)
            steps.append({"step": "upload", "ok": True, "bytes": len(bundle)})

            stdout = ""
            for name, command, timeout in FIXED_STEPS:
                executed = await client.post(f"/sandboxes/{sandbox_id}/exec", json={"command": command, "timeout_seconds": timeout})
                if executed.status_code >= 400:
                    raise _fail(f"exec ({name})", executed)
                body = executed.json()
                exit_code, stdout = body.get("exit_code"), body.get("stdout") or ""
                steps.append({"step": name, "ok": exit_code == 0, "exit_code": exit_code,
                              "stdout_tail": stdout[-600:] if name != "benchmark" else None,
                              "stderr_tail": (body.get("stderr") or "")[-600:]})
                if exit_code != 0:
                    raise SandcoveryError(f"The sandbox step '{name}' exited with code {exit_code}: {(body.get('stderr') or stdout)[-400:]}")
            try:
                results = json.loads(stdout)
            except ValueError as exc:
                raise SandcoveryError("The sandbox finished but did not print machine-readable results.") from exc
        except httpx.HTTPError as exc:
            raise SandcoveryError(f"Could not reach Sandcovery: {type(exc).__name__}: {exc}") from exc
        finally:
            if sandbox_id:
                try:
                    deleted = await client.delete(f"/sandboxes/{sandbox_id}")
                    steps.append({"step": "delete", "ok": deleted.status_code < 400, "http_status": deleted.status_code})
                except httpx.HTTPError as exc:
                    steps.append({"step": "delete", "ok": False, "error": type(exc).__name__})

    results["executed_in"] = {"runner": "sandcovery", "sandbox_id": sandbox_id, "slug": SANDBOX_SLUG,
                              "steps": steps, "wall_ms": round((time.perf_counter() - t0) * 1000, 1)}
    return results
