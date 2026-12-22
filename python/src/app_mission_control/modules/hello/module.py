"""Wires the module: its service, the driven adapters it needs, and its interfaces over it."""

from app_mission_control.module import Module
from app_mission_control.modules.common.adapters.clock import (
    SystemClock,
)
from app_mission_control.modules.hello.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.hello.adapters.mcp import (
    build_mcp_server,
)
from app_mission_control.modules.hello.adapters.rest import (
    build_router,
)
from app_mission_control.modules.hello.application.service import (
    HelloService,
)

NAME = "hello"
DESCRIPTION = "A hello-world module: replace its echo tool with your own."


def build_module() -> Module:
    """Build the module with its real adapters (``registry.py`` calls this)."""
    service = HelloService(clock=SystemClock())
    return Module(
        name=NAME,
        description=DESCRIPTION,
        router=build_router(service),
        mcp=build_mcp_server(service),
        cli=build_cli(service),
    )
