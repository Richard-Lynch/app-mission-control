"""Composition root. Run: uvicorn app_mission_control.main:app.

Seeded by template-core: yours.
"""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastmcp import FastMCP
from pydantic import BaseModel
from starlette.routing import Route

from app_mission_control import __version__, observability
from app_mission_control.guard import RequestGuard
from app_mission_control.module import Module
from app_mission_control.registry import build_modules
from app_mission_control.settings import Settings
from app_mission_control.validation import validation_refusal
from app_mission_control.web import serve_web_app

SERVICE = "app-mission-control"
MCP_PATH = "/mcp"
API_PREFIX = "/api"


class Health(BaseModel):
    """Liveness payload."""

    status: Literal["ok"] = "ok"


def build_mcp_server(modules: Sequence[Module]) -> FastMCP:
    """One MCP server: every module's tools mounted under its name (``<module>_<tool>``)."""
    groups = "\n".join(
        f"- {module.name}_*: {module.description}"
        for module in modules
        if module.mcp is not None  # a command-only module has no tools
    )
    server = FastMCP(
        name=SERVICE,
        version=__version__,
        instructions=f"Tools are grouped by module:\n{groups}",
    )
    for module in modules:
        if module.mcp is not None:
            server.mount(module.mcp, namespace=module.name)
    return server


def create_app(
    settings: Settings | None = None,
    modules: Sequence[Module] | None = None,
) -> FastAPI:
    """Wire every module's interfaces into one ASGI app."""
    settings = settings if settings is not None else Settings()
    modules = tuple(modules) if modules is not None else build_modules()
    names = [module.name for module in modules]
    if len(set(names)) != len(names):
        msg = f"module names must be unique: {names}"
        raise ValueError(msg)

    # Stateless with plain JSON responses: no session state, so no sticky routing or SSE needed.
    mcp_app = build_mcp_server(modules).http_app(
        path=MCP_PATH, stateless_http=True, json_response=True
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        observability.configure(service=SERVICE, level=settings.log_level)
        # FastMCP's session manager only runs inside its own app's lifespan, which a
        # mounted sub-app never receives; drive it from the parent.
        async with mcp_app.lifespan(mcp_app):
            yield

    app = FastAPI(title=SERVICE, version=__version__, lifespan=lifespan)
    # Design D7: one guard in front of every route below (REST, MCP, docs, static). No CORS
    # middleware, ever: the browser reaches the app through its own origin.
    app.add_middleware(
        RequestGuard,
        allowed_hosts=settings.allowed_hosts,
        max_body_bytes=settings.max_body_bytes,
    )
    # A 422 says what is wrong and where, bounded, and never sends the request's values back.
    app.add_exception_handler(RequestValidationError, validation_refusal)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> Health:
        return Health()

    for module in modules:
        if module.router is not None:  # a command-only module serves no routes
            app.include_router(
                module.router, prefix=f"{API_PREFIX}/{module.name}", tags=[module.name]
            )

    # Routed, not mounted: Mount("/mcp") would serve /mcp/ behind a 307, and Mount("/") would
    # swallow FastAPI's JSON 404s. A Route whose endpoint is an ASGI app is exactly /mcp.
    app.router.routes.append(Route(MCP_PATH, endpoint=mcp_app))
    if settings.web_dir is not None:  # last: every route above wins over a file's path
        serve_web_app(app, settings.web_dir)
    return app


app = create_app()
