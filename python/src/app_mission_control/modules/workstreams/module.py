"""Wires the module: its service, the ports it reads through, and its interfaces over it."""

from app_mission_control.module import Module
from app_mission_control.modules.common.adapters.clock import (
    SystemClock,
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotsUseCases,
)
from app_mission_control.modules.workstreams.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.workstreams.adapters.mcp import (
    build_mcp_server,
)
from app_mission_control.modules.workstreams.adapters.rest import (
    build_router,
)
from app_mission_control.modules.workstreams.application.service import (
    WorkstreamsService,
)
from app_mission_control.modules.workstreams.settings import (
    WorkstreamsSettings,
)

NAME = "workstreams"
DESCRIPTION = (
    "Workstreams, sessions, milestones and pull requests joined from the latest snapshots."
)


def build_module(
    snapshots: SnapshotsUseCases, settings: WorkstreamsSettings | None = None
) -> Module:
    """Build the module over the latest ``snapshots`` (``registry.py`` calls this)."""
    settings = settings if settings is not None else WorkstreamsSettings()
    service = WorkstreamsService(
        snapshots=snapshots,
        clock=SystemClock(),
        stale_after_s=settings.stale_after_s,
        github_stale_after_s=settings.github_stale_after_s,
        system_stale_after_s=settings.system_stale_after_s,
    )
    return Module(
        name=NAME,
        description=DESCRIPTION,
        router=build_router(service),
        mcp=build_mcp_server(service),
        cli=build_cli(service),
    )
