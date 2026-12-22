"""Wires the module: its service, the ports it drives, and its commands over it."""

import socket

from app_mission_control import __version__
from app_mission_control.module import Module
from app_mission_control.modules.collector.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.adapters.github import (
    GithubSource,
)
from app_mission_control.modules.collector.adapters.http import (
    HttpSnapshotSender,
)
from app_mission_control.modules.collector.adapters.sessions import (
    SessionsSource,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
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


def build_module(settings: CollectorSettings | None = None) -> Module:
    """Build the module with its real adapters (``registry.py`` calls this); commands only."""
    settings = settings if settings is not None else CollectorSettings()
    service = CollectorService(
        loader=TomlConfigLoader(settings.config),
        # One line per source: each source stream fills in its own adapter file.
        sources=(
            GithubSource(),
            SessionsSource(),
        ),
        sender=HttpSnapshotSender(),
        clock=SystemClock(),
        collector=CollectorInfo(host=socket.gethostname() or "unknown", version=__version__),
    )
    return Module(
        name=NAME,
        description=DESCRIPTION,
        cli=build_cli(service),
    )
