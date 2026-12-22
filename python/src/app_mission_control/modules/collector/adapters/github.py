"""The ``github`` source. A placeholder until stream S2, the GitHub collector, fills it in.

That stream replaces this file (and adds what it needs beside it): ``module.py`` calls
``build_source`` with the clock and the command runner, so nothing else has to change.
"""

from typing import Literal

from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandRunner,
    SnapshotSource,
    SourceError,
)
from app_mission_control.modules.common.ports.outbound import (
    Clock,
)


class GithubSource:
    """Implements ``SnapshotSource`` for ``github``: not yet."""

    name: Literal["github"] = "github"

    def __init__(self, *, clock: Clock, runner: CommandRunner) -> None:
        self._clock = clock
        self._runner = runner

    async def collect(self, config: CollectorConfig) -> Collection | None:
        """Fail loudly: a run must never look as if it collected.

        Raises:
            SourceError: Always, until the source is implemented.
        """
        del config
        msg = "the github source is not implemented yet"
        raise SourceError(msg)


def build_source(*, clock: Clock, runner: CommandRunner) -> SnapshotSource:
    """The ``github`` source, as ``module.py`` builds it (``SourceBuilder``)."""
    return GithubSource(clock=clock, runner=runner)
