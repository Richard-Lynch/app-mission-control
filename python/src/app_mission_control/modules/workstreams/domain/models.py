"""The read API's contract: every shape of design section 5 (``docs/design/mission-control-v1.md``).

The single source of truth for what ``/api/workstreams/*`` and the ``workstreams_*`` MCP tools
answer. Field types are the snapshot contract's (section 4) unless said; one invented example per
endpoint is committed in ``contract/examples/`` and validated against these models by the tests.
A change to a shape is a change to this file and those examples, reviewed as such.
"""

from typing import Annotated, Literal

from pydantic import Field, NonNegativeInt, PositiveInt

from app_mission_control.modules.snapshots.ports.models import (
    Contract,
    GithubMilestone,
    GithubPull,
    GithubUrl,
    ItemRef,
    Percent,
    RepoRef,
    SafeName,
    SessionCount,
    SessionFields,
    SessionName,
    SnapshotError,
    SystemMachine,
    SystemSession,
    SystemUsage,
    Timestamp,
)

WorkstreamId = Annotated[ItemRef, Field(description="A workstream's id: its epic's ref.")]
SessionId = Annotated[str, Field(min_length=1, description="A session's session_id.")]

# Freshness sits beside the payload of every response.


class SourceFreshness(Contract):
    """How current one source's latest snapshot is."""

    collected_at: Timestamp
    age_s: NonNegativeInt = Field(description="Seconds since collected_at, when answering.")
    stale: bool = Field(description="Older than the source's limit: age_s above stale_after_s.")
    stale_after_s: PositiveInt = Field(
        description=(
            "The source's stale limit in seconds when answering (rule R1): what `stale` was "
            "judged against, so a reader can tell when what it holds goes stale."
        )
    )
    complete: bool
    errors: list[SnapshotError]


class Freshness(Contract):
    """Each source's freshness; null for a source that has never reported."""

    github: SourceFreshness | None
    sessions: SourceFreshness | None
    system: SourceFreshness | None = Field(
        description="An optional source: null is a Mac that is not set up to report it (D21)."
    )


class Response(Contract):
    """Base of every response: its payload sits beside ``freshness``."""

    freshness: Freshness


class NotFoundResponse(Response):
    """A2's 404: what was asked for is not a workstream in the latest GitHub snapshot.

    ``freshness`` is what tells "it is not a workstream" from "the GitHub data is missing, stale
    or partial, so the app cannot know".
    """

    detail: str


# Attention items.

type AttentionRule = Literal[
    "stale-source",
    "partial-source",
    "pr-failing",
    "pr-ready",
    "session-waiting",
    "session-failed",
    "issue-ready",
    "issue-orphan",
]
"""R1 to R8 of the design, in its order."""

type Severity = Literal["act", "watch"]

ATTENTION_REF_PATTERN = (
    r"^(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*|session:.+"
    r"|source:(?:github|sessions|system))$"
)


class AttentionItem(Contract):
    """One thing that needs the reader, or is stuck."""

    rule: AttentionRule
    severity: Severity
    title: str
    ref: Annotated[str, Field(pattern=ATTENTION_REF_PATTERN)] = Field(
        description="An issue or PR ref, session:<session_id> or source:<name>."
    )
    url: GithubUrl | None = Field(description="Null for sessions and sources.")
    workstream: WorkstreamId | None


class AttentionCounts(Contract):
    act: NonNegativeInt
    watch: NonNegativeInt


# The overview, A1.


class Progress(Contract):
    """Issues over the whole tree below the epic (the epic itself is not counted).

    ``total`` and ``completed`` count the issues the snapshot holds. ``missing`` is the gap: an
    epic whose children are not in the snapshot is ``0`` of ``0`` with ``missing`` above 0, which
    is "not known", never "nothing to do" (design G10).
    """

    total: NonNegativeInt
    completed: NonNegativeInt
    missing: NonNegativeInt = Field(
        description=(
            "Sub-issues GitHub counts in the tree that the snapshot does not hold: over the epic "
            "and every issue below it, sub_issues_total minus its children in the snapshot, "
            "never below 0. What is below a missing issue is not known at all."
        )
    )


class SessionCounts(Contract):
    busy: NonNegativeInt
    idle: NonNegativeInt
    ended: NonNegativeInt


class Card(Contract):
    """One workstream: an open issue with sub-issues and no parent (D5)."""

    id: WorkstreamId
    title: str
    url: GithubUrl
    repo: RepoRef
    progress: Progress
    open_pulls: NonNegativeInt
    failing_pulls: NonNegativeInt
    sessions: SessionCounts
    ready: NonNegativeInt = Field(
        description=(
            "Open issues in the tree with no open child, blocker or PR and no live session (G1)."
        )
    )
    blocked: NonNegativeInt = Field(
        description="Open issues in the tree with an open blocker (G2)."
    )
    last_activity_at: Timestamp
    attention: AttentionCounts


class Counts(Contract):
    workstreams: NonNegativeInt
    open_issues: NonNegativeInt
    open_pulls: NonNegativeInt
    live_sessions: NonNegativeInt
    attention_act: NonNegativeInt
    attention_watch: NonNegativeInt


class Unattached(Contract):
    """What one repo has in no workstream; a row with all zeros is omitted."""

    repo: RepoRef | None = Field(
        description=(
            "Null for the live sessions in no workstream that have no repo: that row comes last."
        )
    )
    open_issues: NonNegativeInt
    open_pulls: NonNegativeInt
    live_sessions: NonNegativeInt


class OverviewResponse(Response):
    """A1, ``/overview``."""

    counts: Counts
    attention: list[AttentionItem] = Field(description="act first, then by title.")
    workstreams: list[Card] = Field(description="By last_activity_at, newest first.")
    unattached: list[Unattached]


# One workstream, A2.


class MilestoneRef(Contract):
    repo: RepoRef
    number: PositiveInt
    title: str


class Blocker(Contract):
    ref: ItemRef
    open: bool = Field(description="True too for a blocker outside the snapshot.")


class IssueNode(Contract):
    """An issue in a workstream's tree, with its sub-issues."""

    ref: ItemRef
    title: str
    state: Literal["open", "closed"]
    state_reason: Literal["completed", "not_planned", "duplicate", "reopened"] | None
    url: GithubUrl
    labels: list[str]
    milestone: MilestoneRef | None
    blocked_by: list[Blocker]
    pulls: list[ItemRef] = Field(description="The PRs that close it.")
    sessions: list[SessionId] = Field(
        description="Sessions on the head branch of a PR that closes it."
    )
    children: list[IssueNode] = Field(description="In issue-number order.")


class Pull(GithubPull):
    """A PR (section 4.1), placed in its workstream."""

    workstream: WorkstreamId | None = Field(
        description="The workstream of the first issue it closes that is in one."
    )
    sessions: list[SessionId] = Field(
        description="Sessions on its head branch, in its head repo (G5)."
    )


type AttachReason = Literal["explicit", "branch", "branch-ref", "name-ref", "lineage"]
"""The kinds of evidence that attach a session, strongest first (D6)."""


class SessionResources(SystemUsage):
    """What a live session's processes used when the Mac was last measured (D21)."""

    measured_at: Timestamp


class Session(SessionFields):
    """A session (section 4.2 without ``attached_to``), placed in its workstream (D6)."""

    last_activity_at: Timestamp = Field(
        description="The later of last_agent_at and last_user_at; started_at when both are null."
    )
    workstream: WorkstreamId | None
    attach_reason: AttachReason | None = Field(
        description=(
            "The evidence that attached it, the first of these that holds (D6): explicit (the "
            "host's attach rules), branch (it is on the head branch of a pull request in the "
            "workstream), branch-ref (its branch names an issue or pull request of its repo "
            "that is in the workstream), name-ref (its name does), lineage (its nearest "
            "attached ancestor). Null when it is in no workstream: its repo, when it has one, "
            "is then all that is known of where it works."
        )
    )
    resources: SessionResources | None = Field(
        description=(
            "Null when it is not known: the session is not live, the system source never "
            "reported, is stale or could not read the sessions, or it saw no process of this one."
        )
    )


class SessionNode(Session):
    """A session and the sessions it started."""

    children: list[SessionNode] = Field(description="By started_at.")


class Milestone(GithubMilestone):
    """A milestone (section 4.1) and the workstreams with an issue in it."""

    workstreams: list[WorkstreamId]


class WorkstreamResponse(Response):
    """A2, ``/items/{owner}/{repo}/{number}``."""

    workstream: Card
    tree: IssueNode = Field(description="The epic, with every descendant.")
    pulls: list[Pull]
    sessions: list[Session]
    milestones: list[Milestone]
    attention: list[AttentionItem]


# Sessions, milestones and pulls: A3, A4 and A5.


class SessionsResponse(Response):
    """A3, ``/sessions``."""

    teams: list[SessionNode] = Field(
        description=(
            "A forest by lineage: a root is a session whose parent is null or not in the snapshot."
        )
    )
    state_unknown: SessionCount | None = Field(
        description=(
            "How many more sessions the sessions tool lists in its state `unknown`: each may be "
            "live, and none of them is in `teams` or in any other count (D16). Null when it is "
            "not known: the source never reported, or its snapshot was stored before the count "
            "existed."
        )
    )


class MilestonesResponse(Response):
    """A4, ``/milestones``."""

    milestones: list[Milestone] = Field(description="By repo, then number.")


class PullsResponse(Response):
    """A5, ``/pulls``."""

    pulls: list[Pull] = Field(description="By repo, then number.")


# The Mac's resources, A6.


class SystemSessionRow(SystemSession):
    """One session's share of the Mac, named from the sessions snapshot."""

    name: SessionName | None = Field(
        description="Null for an unnamed session, or one the sessions snapshot does not hold."
    )
    account: SafeName | None = Field(
        description="Null for a session the sessions snapshot does not hold."
    )
    workstream: WorkstreamId | None


class SystemView(Contract):
    """The Mac's totals, and its processes split between the sessions and the rest."""

    machine: SystemMachine
    attributed: SystemUsage = Field(description="The sum over ``sessions``.")
    other: SystemUsage = Field(description="Every process that is in no session's tree.")
    untraced_cpu_percent: Percent = Field(
        description=(
            "What the Mac's cpu_percent has beyond attributed and other: processes that ended "
            "while it was measured, a session's among them."
        )
    )
    sessions: list[SystemSessionRow] = Field(description="By memory, most first.")


class SystemResponse(Response):
    """A6, ``/system``."""

    system: SystemView | None = Field(
        description="Null when the system source has never reported (it is optional: D21)."
    )


RESPONSE_MODELS: tuple[type[Response], ...] = (
    OverviewResponse,
    WorkstreamResponse,
    SessionsResponse,
    MilestonesResponse,
    PullsResponse,
    SystemResponse,
)
SHAPES: tuple[type[Contract], ...] = (
    *RESPONSE_MODELS,
    NotFoundResponse,
    Freshness,
    SourceFreshness,
    AttentionItem,
    AttentionCounts,
    Card,
    Progress,
    SessionCounts,
    Counts,
    Unattached,
    IssueNode,
    MilestoneRef,
    Blocker,
    Pull,
    Session,
    SessionNode,
    SessionResources,
    Milestone,
    SystemView,
    SystemSessionRow,
)
"""Every model of the read API: the OpenAPI document names each of them."""
