"""The ``[sessions]`` section of the collector's config file, and how an attach rule matches.

This file is the sessions collector stream's (S3). The rules name real repos, accounts and epics,
so they stay in the host's config file (design D10): only their result, ``attached_to``, travels.
"""

from fnmatch import fnmatchcase
from typing import Annotated, Self

from pydantic import Field, PositiveInt, model_validator

from app_mission_control.modules.collector.domain.base import (
    Model,
)
from app_mission_control.modules.snapshots.ports.models import (
    ItemRef,
    RepoRef,
)

Glob = Annotated[str, Field(min_length=1)]
Name = Annotated[str, Field(min_length=1)]


class AttachRule(Model):
    """Sessions matching every matcher given are attached to ``epic`` (D6, ``attached_to``)."""

    epic: ItemRef
    name: Glob | None = Field(
        default=None, description="The session's name matches (glob, case-sensitive)."
    )
    repo: RepoRef | None = Field(
        default=None, description="The session's repo (owner/name, from git) is this, in any case."
    )
    account: Name | None = Field(default=None, description="The session's account is this one.")
    branch: Glob | None = Field(
        default=None, description="The session's branch matches (glob, case-sensitive)."
    )

    @model_validator(mode="after")
    def _matches_something(self) -> Self:
        if all(m is None for m in (self.name, self.repo, self.account, self.branch)):
            msg = "an attach rule needs at least one of name, repo, account or branch"
            raise ValueError(msg)
        return self

    def matches(
        self, *, name: str | None, repo: str | None, account: str, branch: str | None
    ) -> bool:
        """Whether a session with these values meets every matcher this rule gives.

        A matcher on a value the session does not have (no name, no repo, no branch) fails.
        """
        return (
            _globbed(self.name, name)
            and _same_repo(self.repo, repo)
            and (self.account is None or self.account == account)
            and _globbed(self.branch, branch)
        )


def _same_repo(wanted: str | None, repo: str | None) -> bool:
    """Whether ``repo`` is the one wanted: GitHub owner and repo names ignore case."""
    if wanted is None:
        return True
    return repo is not None and wanted.casefold() == repo.casefold()


def _globbed(pattern: str | None, value: str | None) -> bool:
    if pattern is None:
        return True
    return value is not None and fnmatchcase(value, pattern)


class SessionsConfig(Model):
    """What the sessions source runs and what it does with what it finds."""

    command: Name = Field(
        default="ccs",
        description=(
            "The agent-sessions command line: a name on PATH, or a path when a scheduler's PATH "
            "does not have it. It stays on the host."
        ),
    )
    interval_s: PositiveInt = Field(
        default=60,
        description=(
            "Seconds between sessions collections under --watch: local and cheap. The app's "
            "common stale limit, APP_MISSION_CONTROL_WORKSTREAMS_STALE_AFTER_S (default 900), "
            "judges this source: keep it well above this interval (design section 7)."
        ),
    )
    attach: tuple[AttachRule, ...] = Field(default=(), description="First match wins.")

    def attached_to(
        self, *, name: str | None, repo: str | None, account: str, branch: str | None
    ) -> str | None:
        """The epic of the first rule the session matches, or None when no rule does."""
        for rule in self.attach:
            if rule.matches(name=name, repo=repo, account=account, branch=branch):
                return rule.epic
        return None
