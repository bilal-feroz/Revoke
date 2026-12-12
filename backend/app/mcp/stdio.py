"""stdio entry point for MCP clients that launch the server as a subprocess.

    python -m app.mcp.stdio

It opens the same database as the HTTP server (SQLite in WAL mode), so a desktop
MCP client and the console see the same workspace. Nothing is written to stdout
except protocol messages.
"""
from __future__ import annotations

from ..config import load_settings
from ..domain import scenario
from ..domain.gateway import Gateway
from .server import build_mcp_server


def main() -> None:
    gw = Gateway(load_settings())
    scenario.ensure_workspace(gw)
    build_mcp_server(gw).run(transport="stdio")


if __name__ == "__main__":
    main()
