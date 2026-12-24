"""The ``[github]`` section of the collector's config file.

This file is the GitHub collector stream's (S2): it adds the options its source needs here, and
nothing else in ``domain/`` changes.
"""

from typing import Annotated, Self

from pydantic import Field, NonNegativeInt, PositiveInt, model_validator

from app_mission_control.modules.collector.domain.base import (
    Model,
)
from app_mission_control.modules.snapshots.ports.models import (
    RepoRef,
)

Owner = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]+$")]
VariableName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
"""The name of a variable of a 1Password Environment: never a token."""

WINDOW_DAYS = 14
"""Design section 4.1: closed issues, and merged or closed PRs, are sent for this long; a repo
with no open item and no activity inside the window is not detailed (D14)."""


class GithubTokens(Model):
    """Where `make collector-tokens` finds each owner's read-only token: names, never a token."""

    environment_id: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9]{10,64}$",
        description=(
            "The id of the 1Password Environment that holds the tokens (the app: Developer, "
            "View Environments, Manage environment, Copy environment ID). This or "
            "`environment_name`, not both."
        ),
    )
    environment_name: str | None = Field(
        default=None,
        pattern=r"^[^\x00-\x1f\x7f]{1,200}$",
        description=(
            "The Environment's name, in place of its id: `make collector-tokens` looks the "
            "id up with `op environment list` and stops if no Environment, or more than "
            "one, has the name."
        ),
    )
    variables: dict[Owner, VariableName] = Field(
        min_length=1,
        description=(
            "Per owner, the name of the Environment's variable that holds its token. A "
            "fine-grained token reaches one owner, so there is one per owner of a repo that "
            "is scanned."
        ),
    )

    @model_validator(mode="after")
    def _one_environment(self) -> Self:
        if (self.environment_id is None) == (self.environment_name is None):
            msg = "name the Environment once: environment_id or environment_name"
            raise ValueError(msg)
        if len({owner.lower() for owner in self.variables}) != len(self.variables):
            msg = "variables names an owner twice, in two cases"
            raise ValueError(msg)
        return self


class GithubConfig(Model):
    """What the GitHub source scans, and the rate-limit budget it leaves alone."""

    owners: tuple[Owner, ...] = Field(default=(), description="Every repo of these owners.")
    repos: tuple[RepoRef, ...] = Field(default=(), description="These repos, besides the owners'.")
    tokens: GithubTokens | None = Field(
        default=None,
        description=(
            "For the collector service of the local run (design D20): the 1Password "
            "Environment that holds each owner's read-only token, and the name of each "
            "owner's variable in it. `make collector-tokens` reads this on the host, has "
            "`op run --environment` hand the tokens to one writer process, and that writes "
            "each to the token directory, in a file named after the owner in lower case. "
            "The collector itself never reads this table, and `make collect` on the host "
            "does not use it: it runs on the host's `gh` sign-in."
        ),
    )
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
