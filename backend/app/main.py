"""Application entry point: one process serving the MCP endpoint, the REST API and the console.

    uvicorn app.main:app --host 127.0.0.1 --port 8000

/mcp        Streamable HTTP MCP endpoint (what agents connect to)
/api/...    REST API used by the console and by delivery sinks
/           the built console, when frontend/dist exists
"""
from __future__ import annotations

import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.routes import AppState, build_router, build_wellknown_router, error_response
from .config import Settings, load_settings
from .domain import scenario
from .domain.errors import DomainError
from .domain.gateway import Gateway
from .mcp.server import build_mcp_server

MCP_PATH = "/mcp"


class McpTokenGuard:
    """Optional bearer token in front of /mcp. Off unless REVOKE_MCP_TOKEN is set."""

    def __init__(self, app, token: str | None):  # noqa: ANN001
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if self.token and scope["type"] == "http" and scope["path"].rstrip("/") == MCP_PATH and scope["method"] != "OPTIONS":
            supplied = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            if not secrets.compare_digest(supplied, f"Bearer {self.token}"):
                response = JSONResponse(
                    status_code=401,
                    content={"ok": False, "error": {"code": "NOT_AUTHORIZED", "message": "A bearer token is required for the MCP endpoint."}},
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    gw = Gateway(settings)
    scenario.ensure_workspace(gw)

    mcp_server = build_mcp_server(gw)
    if settings.hosted:
        # Behind a serverless host: the public hostname is not localhost, and consecutive requests may reach
        # different instances, so every MCP request stands alone (no session kept in memory).
        mcp_app = mcp_server.streamable_http_app(streamable_http_path=MCP_PATH, host="0.0.0.0",
                                                 stateless_http=True, json_response=True)
    else:
        mcp_app = mcp_server.streamable_http_app(streamable_http_path=MCP_PATH, host=settings.host)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        async with mcp_server.session_manager.run():
            yield
        gw.engine.dispose()

    app = FastAPI(
        title="REVOKE", version="0.1.0", lifespan=lifespan,
        description="Clinical AI evidence integrity and revocation gateway. Synthetic data only.",
        docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None,
    )
    app.state.gateway = gw
    app.state.settings = settings

    app.add_middleware(McpTokenGuard, token=settings.mcp_token)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["content-type", "x-revoke-session", "authorization", "mcp-session-id", "mcp-protocol-version", "last-event-id"],
        expose_headers=["mcp-session-id"],
    )

    @app.exception_handler(DomainError)
    async def _domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [{"field": ".".join(str(p) for p in e["loc"][1:]), "problem": e["msg"]} for e in exc.errors()][:10]
        return JSONResponse(
            status_code=422,
            content={"ok": False, "error": {"code": "INVALID_INPUT", "message": "The request was not valid.",
                                             "remediation": "Correct the listed fields and retry.", "detail": {"fields": problems}}},
        )

    # A hosted instance has no local port to call itself on, so its demo agents reach an MCP server in-process.
    agent_server = (lambda: build_mcp_server(gw)) if settings.hosted else None
    app.include_router(build_router(AppState(gw=gw, settings=settings, agent_server=agent_server)))
    app.include_router(build_wellknown_router(gw, settings))

    # The MCP endpoint is served by the SDK's own ASGI handler; its session manager runs in our lifespan.
    app.router.routes.extend(mcp_app.routes)

    dist = settings.frontend_dist
    if (dist / "index.html").exists():
        if (dist / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def console(path: str):  # noqa: ANN202
            if path.startswith(("api/", "mcp")):
                return JSONResponse(status_code=404, content={"ok": False, "error": {"code": "RESOURCE_NOT_FOUND", "message": "Not found."}})
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and dist.resolve() in candidate.parents and candidate.name != "index.html":
                return FileResponse(candidate)
            # Not a FileResponse: its ETag comes from size and modification time, and Vercel gives every deployed
            # file the same time. A new index.html of the same length then answers 304, and the browser keeps the
            # old page, whose hashed assets the new deployment no longer has. The page is small; never cache it.
            return HTMLResponse((dist / "index.html").read_text(encoding="utf-8"), headers={"cache-control": "no-store"})

    return app


app = create_app()
