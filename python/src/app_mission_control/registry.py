"""Every module the app serves, in the order clients list them. ``make module`` adds new ones.

Seeded by template-core: yours.
"""

from app_mission_control.module import Module
from app_mission_control.modules.collector.module import build_module as build_collector
from app_mission_control.modules.hello.module import (
    build_module as build_hello,
)
from app_mission_control.modules.snapshots.module import build_module as build_snapshots
from app_mission_control.modules.snapshots.module import build_service as build_snapshots_service
from app_mission_control.modules.workstreams.module import build_module as build_workstreams

# module:imports (`make module` adds an import above this line)


def build_modules() -> tuple[Module, ...]:
    """Build every module with its real adapters."""
    # One snapshots service, so ingest and the read model see the same store.
    snapshots = build_snapshots_service()
    return (
        build_hello(),
        build_snapshots(snapshots),
        build_workstreams(snapshots),
        build_collector(),
        # module:modules (`make module` adds a call above this line)
    )
