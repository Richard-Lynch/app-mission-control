"""Wires the module: its service, the ports it drives, and its commands over it."""

import socket
from collections.abc import Sequence

from app_mission_control import __version__
from app_mission_control.module import Module
from app_mission_control.modules.collector.adapters import (
    github,
    sessions,
    system,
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
from app_mission_control.modules.collector.adapters.github_api import (
    GithubApiRunner,
)
from app_mission_control.modules.collector.adapters.github_tokens import (
    TokenDirectory,
)
from app_mission_control.modules.collector.adapters.http import (
    HttpSnapshotSender,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandRunner,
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
DESCRIPTION = (
    "Collector, on the host or as the local run's service: build one snapshot per source and "
    "send it to the app."
)

SOURCE_BUILDERS: tuple[SourceBuilder, ...] = (github.build_source, sessions.build_source)
"""One builder per source that runs the host's tools, in the contract's order. A source stream
changes its own adapter file behind its ``build_source``; this file stays as it is. The system
source needs an SSH key and its probe besides, so ``build_module`` builds it itself."""


def build_module(
    settings: CollectorSettings | None = None,
    builders: Sequence[SourceBuilder] = SOURCE_BUILDERS,
) -> Module:
    """Build the module with its real adapters (``registry.py`` calls this); commands only.

    ``builders`` is for tests, which wire the module over sources of their own.
    """
    settings = settings if settings is not None else CollectorSettings()
    clock = SystemClock()
    runner = build_runner(settings)
    service = CollectorService(
        loader=TomlConfigLoader(
            settings.config,
            app_url=str(settings.app_url) if settings.app_url is not None else None,
        ),
        sources=(
            *(build(clock=clock, runner=runner) for build in builders),
            system.SystemSource(
                runner=SubprocessRunner(stdin=system.PROBE.read_bytes()),
                ssh_dir=settings.system_ssh_dir,
                proxy=settings.system_proxy,
            ),
        ),
        sender=HttpSnapshotSender(
            via=str(settings.app_via) if settings.app_via is not None else None
        ),
        clock=clock,
        collector=CollectorInfo(host=socket.gethostname() or "unknown", version=__version__),
    )
    return Module(
        name=NAME,
        description=DESCRIPTION,
        cli=build_cli(service),
    )


def build_runner(settings: CollectorSettings) -> CommandRunner:
    """What runs the sources' commands: the host's own, unless a token directory is named.

    On the host (no ``github_tokens_dir``) every command is a child process, ``gh`` included,
    on the host's sign-in. In the collector service the GitHub source's ``gh api`` commands
    are answered from GitHub's API with the directory's tokens (design D20).
    """
    host = SubprocessRunner()
    if settings.github_tokens_dir is None:
        return host
    return GithubApiRunner(
        tokens=TokenDirectory(settings.github_tokens_dir),
        api_url=str(settings.github_api_url),
        proxy=str(settings.github_proxy) if settings.github_proxy is not None else None,
        fallback=host,
    )
