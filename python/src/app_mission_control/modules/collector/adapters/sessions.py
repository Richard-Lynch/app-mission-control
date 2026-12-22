"""The ``sessions`` source. A placeholder until stream S3, the sessions collector, fills it in.

That stream replaces ``collect`` (and adds what it needs beside it); ``module.py`` already lists
this source, so nothing else has to change.
"""

from typing import Literal

from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
)
from app_mission_control.modules.collector.ports.outbound import (
    SourceError,
)


class SessionsSource:
    """Implements ``SnapshotSource`` for ``sessions``: not yet."""

    name: Literal["sessions"] = "sessions"

    async def collect(self, config: CollectorConfig) -> Collection | None:
        """Fail loudly: a run must never look as if it collected.

        Raises:
            SourceError: Always, until the source is implemented.
        """
        del config
        msg = "the sessions source is not implemented yet"
        raise SourceError(msg)
