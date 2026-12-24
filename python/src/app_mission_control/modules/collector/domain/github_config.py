"""The ``[github]`` section of the collector's config file.

This file is the GitHub collector stream's (S2): it adds the options its source needs here, and
nothing else in ``domain/`` changes.
"""

from typing import Annotated

from pydantic import Field, NonNegativeInt, PositiveInt

from app_mission_control.modules.collector.domain.base import (
    Model,
)
from app_mission_control.modules.snapshots.ports.models import (
    RepoRef,
)

Owner = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]+$")]

WINDOW_DAYS = 14
"""Design section 4.1: closed issues, and merged or closed PRs, are sent for this long; a repo
with no open item and no activity inside the window is not detailed (D14)."""


class GithubConfig(Model):
    """What the GitHub source scans, and the rate-limit budget it leaves alone."""

    owners: tuple[Owner, ...] = Field(default=(), description="Every repo of these owners.")
    repos: tuple[RepoRef, ...] = Field(default=(), description="These repos, besides the owners'.")
    interval_s: PositiveInt = Field(
        default=900,
        description=(
            "Seconds between GitHub collections under --watch. A cycle costs rate-limit points "
            "that everything else using the host's gh sign-in shares, so it is the slow clock. "
            "Paired with the app's GitHub stale limit, APP_MISSION_CONTROL_WORKSTREAMS_"
            "GITHUB_STALE_AFTER_S (default 1800): keep that at twice this interval, or a healthy "
            "source is shown stale between two snapshots (design section 7). The watch waits "
            "this long after a cycle ends; a cycle whose cost, at this interval plus its own "
            "duration, comes to more in an hour than GitHub allows less the floor is logged "
            "(github_interval_over_budget): the interval is then too short."
        ),
    )
    rate_limit_floor: NonNegativeInt = Field(
        default=1000,
        description=(
            "GraphQL points to leave for everything else that uses the host's gh sign-in (D14): "
            "a cycle that starts below it, that the last completed cycle's cost would take below "
            "it, or that reaches it part-way is skipped: nothing is sent and the app keeps its "
            "last snapshot. Inside a cycle it is held against the lowest number any answer gave; "
            "the look before one sees a single counter (D19)."
        ),
    )
