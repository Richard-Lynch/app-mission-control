"""Wires the module: its service, the ports it drives, and its commands over it."""

import socket
from collections.abc import Sequence

from app_mission_control import __version__
from app_mission_control.module import Module
from app_mission_control.modules.collector.adapters import (
    github,
    sessions,
)
from app_mission_control.modules.collector.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.collector.adapters.command import (
    SubprocessRunner,
)
from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.adapters.http import (
    HttpSnapshotSender,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.ports.outbound import (
    SourceBuilder,
)
from app_mission_control.modules.collector.settings import (
    CollectorSettings,
)
from app_mission_control.modules.common.adapters.clock import (
    SystemClock,
)
from app_mission_control.modules.snapshots.ports.models import (
    CollectorInfo,
)

NAME = "collector"
DESCRIPTION = "Host-side collector: build one snapshot per source and send it to the app."

SOURCE_BUILDERS: tuple[SourceBuilder, ...] = (github.build_source, sessions.build_source)
"""One builder per source, in the contract's order. A source stream changes its own adapter
file behind its ``build_source``; this file stays as it is."""


def build_module(
    settings: CollectorSettings | None = None,
    builders: Sequence[SourceBuilder] = SOURCE_BUILDERS,
) -> Module:
    """Build the module with its real adapters (``registry.py`` calls this); commands only.

    ``builders`` is for tests, which wire the module over sources of their own.
    """
    settings = settings if settings is not None else CollectorSettings()
    clock = SystemClock()
    runner = SubprocessRunner()
    service = CollectorService(
        loader=TomlConfigLoader(
            settings.config,
            app_url=str(settings.app_url) if settings.app_url is not None else None,
        ),
        sources=tuple(build(clock=clock, runner=runner) for build in builders),
        sender=HttpSnapshotSender(),
        clock=clock,
        collector=CollectorInfo(host=socket.gethostname() or "unknown", version=__version__),
    )
    return Module(
        name=NAME,
        description=DESCRIPTION,
        cli=build_cli(service),
    )
