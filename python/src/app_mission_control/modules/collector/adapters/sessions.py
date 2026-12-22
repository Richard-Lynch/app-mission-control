"""The ``sessions`` source. A placeholder until stream S3, the sessions collector, fills it in.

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


class SessionsSource:
    """Implements ``SnapshotSource`` for ``sessions``: not yet."""

    name: Literal["sessions"] = "sessions"

    def __init__(self, *, clock: Clock, runner: CommandRunner) -> None:
        self._clock = clock
        self._runner = runner

    async def collect(self, config: CollectorConfig) -> Collection | None:
        """Fail loudly: a run must never look as if it collected.

        Raises:
            SourceError: Always, until the source is implemented.
        """
        del config
        msg = "the sessions source is not implemented yet"
        raise SourceError(msg)


def build_source(*, clock: Clock, runner: CommandRunner) -> SnapshotSource:
    """The ``sessions`` source, as ``module.py`` builds it (``SourceBuilder``)."""
    return SessionsSource(clock=clock, runner=runner)
