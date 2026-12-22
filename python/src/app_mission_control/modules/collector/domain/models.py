"""The collector's own shapes: its config file, what a source gathered and what a run did.

The snapshots it builds are the snapshot contract's (the ``snapshots`` module's ``ports/models``).
"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, PositiveInt, model_validator

from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
    ItemRef,
    RepoRef,
    SessionsData,
    SnapshotError,
    SourceName,
)

Owner = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]+$")]
Glob = Annotated[str, Field(min_length=1)]


class Model(BaseModel):
    """Base of the collector's models: unknown fields are refused, values are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# The config file: on the host, outside git (D10). `docs/collector.example.toml` is an invented one.


class GithubConfig(Model):
    """What the GitHub source scans (the GitHub collector stream owns how)."""

    owners: tuple[Owner, ...] = Field(default=(), description="Every repo of these owners.")
    repos: tuple[RepoRef, ...] = Field(default=(), description="These repos, besides the owners'.")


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


class CollectorConfig(Model):
    """The collector's config file."""

    app_url: HttpUrl = Field(description="Where the app is: snapshots go to <app_url>/api/...")
    interval_s: PositiveInt = Field(
        default=300, description="Seconds between collections under --watch."
    )
    github: GithubConfig = Field(default_factory=GithubConfig)
    sessions: SessionsConfig = Field(default_factory=SessionsConfig)


# What a source hands back, and what a run reports.


class Collection(Model):
    """What one source gathered in one cycle: the snapshot's ``data``, and how whole it is."""

    data: GithubData | SessionsData
    complete: bool
    errors: tuple[SnapshotError, ...] = ()


class SourceResult(Model):
    """What happened to one source in one cycle."""

    source: SourceName
    outcome: Literal["sent", "skipped", "failed"] = Field(
        description=(
            "sent: the app stored the snapshot. skipped: the source chose to send nothing this "
            "cycle (D14). failed: nothing was stored; detail says why."
        )
    )
    detail: str | None


class RunReport(Model):
    """What one collection cycle did, per source."""

    results: tuple[SourceResult, ...]

    @property
    def ok(self) -> bool:
        """Whether no source failed."""
        return all(result.outcome != "failed" for result in self.results)
