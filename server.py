"""Entry point for a serverless host (Vercel). Locally, use scripts/run-demo instead.

The host imports ``app`` from this file. It is the same application as ``backend/app/main.py``, switched to
hosted mode: SQLite in the instance's temporary directory, MCP requests that each stand alone, and demo
agents that reach the MCP server in-process because there is no local port to call. See docs/deployment.md.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("REVOKE_HOSTED", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

from app.main import app  # noqa: E402

__all__ = ["app"]
