"""Driving port: the use cases the commands call. Async, so an implementation can await I/O."""

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from app_mission_control.modules.collector.domain.models import (
    CollectorConfig,
    RunReport,
)
from app_mission_control.modules.snapshots.ports.models import (
    SourceName,
)


class CollectorUseCases(Protocol):
    """What the command line can ask of this module."""

    async def config(self, path: Path | None = None) -> CollectorConfig:
        """The validated config, from ``path`` or the default place.

        Raises:
            ConfigError: The file is missing or invalid; the message names it.
        """
        ...

    async def run(
        self, path: Path | None = None, sources: Sequence[SourceName] | None = None
    ) -> RunReport:
        """Collect once from each of ``sources`` (every source when None) and send what they built.

        A source that fails does not stop the others: the report says what happened to each.

        Raises:
            ConfigError: The config file is missing or invalid; nothing is collected.
        """
        ...
