"""The ``[github]`` section of the collector's config file.

This file is the GitHub collector stream's (S2): it adds the options its source needs here, and
nothing else in ``domain/`` changes.
"""

from typing import Annotated

from pydantic import Field

from app_mission_control.modules.collector.domain.base import (
    Model,
)
from app_mission_control.modules.snapshots.ports.models import (
    RepoRef,
)

Owner = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]+$")]


class GithubConfig(Model):
    """What the GitHub source scans (the GitHub collector stream owns how)."""

    owners: tuple[Owner, ...] = Field(default=(), description="Every repo of these owners.")
    repos: tuple[RepoRef, ...] = Field(default=(), description="These repos, besides the owners'.")
