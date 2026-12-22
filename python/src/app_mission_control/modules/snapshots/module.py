"""Wires the module: its service, the driven adapters it needs, and its interfaces over it."""

from app_mission_control.module import Module
from app_mission_control.modules.common.adapters.clock import (
    SystemClock,
)
from app_mission_control.modules.snapshots.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.snapshots.adapters.json_store import (
    JsonFileSnapshotStore,
)
from app_mission_control.modules.snapshots.adapters.rest import (
    build_router,
)
from app_mission_control.modules.snapshots.application.service import (
    SnapshotsService,
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotsUseCases,
)
from app_mission_control.modules.snapshots.settings import (
    SnapshotsSettings,
)

NAME = "snapshots"
DESCRIPTION = "Validate, store and list the latest snapshot each collector source sent."


def build_service(settings: SnapshotsSettings | None = None) -> SnapshotsService:
    """Build the service over the JSON-file store in the settings' directory.

    ``registry.py`` builds it once and hands it to this module and to the modules that read
    snapshots, so all of them see one store.
    """
    settings = settings if settings is not None else SnapshotsSettings()
    return SnapshotsService(store=JsonFileSnapshotStore(settings.dir), clock=SystemClock())


def build_module(use_cases: SnapshotsUseCases) -> Module:
    """Build the module's interfaces over ``use_cases``: REST and commands, no MCP tools.

    Ingest is not an agent's tool, and what an agent reads is the ``workstreams`` module's.
    """
    return Module(
        name=NAME,
        description=DESCRIPTION,
        router=build_router(use_cases),
        cli=build_cli(use_cases),
    )
