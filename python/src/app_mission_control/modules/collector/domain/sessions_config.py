"""The ``[sessions]`` section of the collector's config file.

This file is the sessions collector stream's (S3): it adds the options its source needs here, and
nothing else in ``domain/`` changes.
"""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app_mission_control.modules.collector.domain.base import (
    Model,
)
from app_mission_control.modules.snapshots.ports.models import (
    ItemRef,
    RepoRef,
)

Glob = Annotated[str, Field(min_length=1)]


class AttachRule(Model):
    """Sessions matching every matcher given are attached to ``epic`` (D6, ``attached_to``)."""

    epic: ItemRef
    repo: RepoRef | None = Field(default=None, description="The session's repo is this one.")
    branch: Glob | None = Field(default=None, description="The session's branch matches (glob).")
    name: Glob | None = Field(default=None, description="The session's name matches (glob).")

    @model_validator(mode="after")
    def _matches_something(self) -> Self:
        if self.repo is None and self.branch is None and self.name is None:
            msg = "an attach rule needs at least one of repo, branch or name"
            raise ValueError(msg)
        return self


class SessionsConfig(Model):
    """What the sessions source does with what it finds (the sessions collector stream owns how)."""

    attach: tuple[AttachRule, ...] = Field(default=(), description="First match wins.")
