"""The ``github`` source. A placeholder until stream S2, the GitHub collector, fills it in.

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


class GithubSource:
    """Implements ``SnapshotSource`` for ``github``: not yet."""

    name: Literal["github"] = "github"

    async def collect(self, config: CollectorConfig) -> Collection | None:
        """Fail loudly: a run must never look as if it collected.

        Raises:
            SourceError: Always, until the source is implemented.
        """
        del config
        msg = "the github source is not implemented yet"
        raise SourceError(msg)
