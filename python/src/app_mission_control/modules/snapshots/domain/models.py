"""The snapshot contract, schema 1: what a collector sends and the app stores.

The single source of truth for design section 4 (``docs/design/mission-control-v1.md``): the
envelope, each source's data, and what ``GET /api/snapshots`` answers. Every model
forbids unknown fields, so nothing a collector's tool reports beyond this contract (prompt or reply
text, say: D8) is ever stored. Other modules import these through ``ports/models.py``.
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    model_validator,
)

SCHEMA = 1
"""The contract's version: the only ``schema`` the app accepts."""

type SourceName = Literal["github", "sessions", "system"]
SOURCES: tuple[SourceName, ...] = ("github", "sessions", "system")
OPTIONAL_SOURCES: frozenset[SourceName] = frozenset({"system"})
"""A source that is off unless its host sets it up: never having reported is no fault (D21)."""

# [0-9], not \d: in a str pattern \d also matches every other script's digits (Arabic-Indic,
# fullwidth).
TIMESTAMP_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_NAME = r"[A-Za-z0-9_.-]+"
# A directory's name: no separator, and not "." or "..", which name one relative to somewhere.
# Three alternatives and no lookahead, which pydantic's regex engine does not have: a name that
# starts with no dot, one that starts with a single dot, one that starts with two and goes on.
# No control character or line separator anywhere either: "not a separator" alone would take a
# name that ends in a newline. The control characters are spelled as ranges every regex engine
# reads alike, since the pattern is also published in the API's and the tools' schemas.
_CONTROL = r"\x00-\x1f\x7f-\x9f\u2028\u2029"
_IN_NAME = rf"[^/\\{_CONTROL}]"
_NAME_START = rf"[^/\\.{_CONTROL}]"
DIRECTORY_NAME_PATTERN = (
    rf"^(?:{_NAME_START}{_IN_NAME}*|\.{_NAME_START}{_IN_NAME}*|\.\.{_IN_NAME}+)$"
)
REPO_PATTERN = rf"^{_NAME}/{_NAME}$"
# What a sessions tool prints is its text, and the app stores and shows it: each field below takes
# only the shape its real values have (design section 4.2), so a path or a line of free text in
# its place is refused here and never sent by the collector. The API's and the tools' schemas
# publish each pattern, so each is written to read the same in pydantic's regex engine and in
# Python's ``re`` under a full match (``re.fullmatch``). Not under a search: Python's ``$`` also
# matches before a final line break, so ``re.search``, which is how a JSON Schema validator in
# Python applies a pattern, takes a value that ends in one where pydantic and a full match do not.
SAFE_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
"""A plain short name (an account, a session's id): never a path or a sentence."""
SESSION_NAME_PATTERN = rf"^{_IN_NAME}+$"
"""A session's name: one line with no path separator, so not a path."""
MAX_SESSION_NAME_CHARS = 80
# A branch: no space, none of the characters git refuses in a ref (~ ^ : ? * [ and the
# backslash) and no leading slash, as in git; and, the contract's own and tighter than git's, at
# most MAX_BRANCH_CHARS characters and none of the control characters above (git refuses only the
# ASCII ones). So an absolute path, a home or a drive path, and a sentence are not branches;
# "feat/x" is.
_NOT_IN_BRANCH = rf" ~^:?*\[\\{_CONTROL}"
BRANCH_PATTERN = rf"^[^/{_NOT_IN_BRANCH}][^{_NOT_IN_BRANCH}]*$"
MAX_BRANCH_CHARS = 255
MAX_SESSION_COUNT = 1_000_000
"""The most a count about sessions may say (open approvals, sessions in no known state): far
above what a host holds, and far below what a reader's integers hold exactly."""
ITEM_PATTERN = rf"^{_NAME}/{_NAME}#[1-9][0-9]*$"
MAX_BYTES = 10**15
"""The most an amount of memory or disk may say (a petabyte): far above any Mac's, and below
where a reader's integers stop being exact."""
MAX_LOAD = 1_000_000
MAX_PROCESSES = 1_000_000
MAX_CPUS = 4096


def _utc_to_the_second(value: object) -> object:
    """Accept only ``2026-01-01T12:00:00Z`` (or the same instant as a ``datetime``).

    Returns:
        The value, for pydantic to parse as an aware datetime.

    Raises:
        ValueError: The value is not UTC to the second.
    """
    msg = "must be RFC 3339 in UTC to the second, like 2026-01-01T12:00:00Z"
    if isinstance(value, str):
        if TIMESTAMP_PATTERN.fullmatch(value) is None:
            raise ValueError(msg)
        return value
    if isinstance(value, datetime):
        if value.utcoffset() != timedelta(0) or value.microsecond:
            raise ValueError(msg)
        return value.astimezone(UTC)
    raise ValueError(msg)


Timestamp = Annotated[
    AwareDatetime,
    BeforeValidator(_utc_to_the_second),
    Field(
        description="RFC 3339 in UTC to the second.",
        examples=["2026-01-01T12:00:00Z"],
    ),
]
RepoRef = Annotated[
    str, Field(pattern=REPO_PATTERN, description="A repo: owner/name.", examples=["acme/rocket"])
]
ItemRef = Annotated[
    str,
    Field(
        pattern=ITEM_PATTERN,
        description="An issue or a PR: owner/name#number.",
        examples=["acme/rocket#12"],
    ),
]
GithubUrl = Annotated[
    str,
    Field(
        pattern=r"^https://github\.com/\S*$",
        max_length=2048,
        description="An https://github.com/ URL (D12): the web app renders it as a link.",
        examples=["https://github.com/acme/rocket/issues/12"],
    ),
]
Text = Annotated[str, Field(min_length=1)]
SafeName = Annotated[
    str,
    Field(
        pattern=SAFE_NAME_PATTERN,
        description="A letter or digit, then up to 63 letters, digits, _, . or -.",
        examples=["a1"],
    ),
]
SessionName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_SESSION_NAME_CHARS,
        pattern=SESSION_NAME_PATTERN,
        description="One short line with no path separator or control character.",
        examples=["guidance-lead"],
    ),
]
BranchName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_BRANCH_CHARS,
        pattern=BRANCH_PATTERN,
        description="A git branch: no space, control character, leading slash or ~ ^ : ? * [ \\.",
        examples=["feat/guidance-loop"],
    ),
]
SessionCount = Annotated[
    int,
    Field(
        strict=True,
        ge=0,
        le=MAX_SESSION_COUNT,
        description=(
            "A count about sessions: a JSON integer from 0 to 1,000,000. A boolean, a string "
            "or a number with a fraction part is refused, never read as a count."
        ),
    ),
]

Percent = Annotated[
    float,
    Field(
        strict=True,
        ge=0,
        le=100,
        allow_inf_nan=False,
        description="A share of the whole Mac: 100 is every core busy.",
    ),
]
ByteCount = Annotated[int, Field(strict=True, ge=0, le=MAX_BYTES)]
Load = Annotated[float, Field(strict=True, ge=0, le=MAX_LOAD, allow_inf_nan=False)]


class Contract(BaseModel):
    """Base of every contract model: unknown fields are refused, values are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --- envelope


class CollectorInfo(Contract):
    """Which collector built the snapshot."""

    host: Text
    version: Text


class SnapshotError(Contract):
    """One thing a collector could not read: the snapshot is then not ``complete`` (D3)."""

    target: Text = Field(description="What failed: a repo (owner/name), an owner or an account.")
    message: Text = Field(description="Why it failed.")


# --- github data (section 4.1)


class GithubRepo(Contract):
    repo: RepoRef
    url: GithubUrl
    private: bool
    default_branch: Text


class GithubMilestone(Contract):
    repo: RepoRef
    number: PositiveInt
    title: str
    state: Literal["open", "closed"]
    due_on: Timestamp | None
    open_issues: NonNegativeInt
    closed_issues: NonNegativeInt
    url: GithubUrl


class GithubIssue(Contract):
    ref: ItemRef
    title: str
    state: Literal["open", "closed"]
    state_reason: Literal["completed", "not_planned", "duplicate", "reopened"] | None
    url: GithubUrl
    labels: list[Text]
    milestone: PositiveInt | None = Field(description="A milestone number in the issue's repo.")
    assignees: list[Text]
    parent: ItemRef | None
    sub_issues_total: NonNegativeInt = Field(description="Direct children (D5).")
    sub_issues_completed: NonNegativeInt = Field(description="Direct children that are closed.")
    blocked_by: list[ItemRef] = Field(description="A blocker outside the snapshot counts as open.")
    created_at: Timestamp
    updated_at: Timestamp
    closed_at: Timestamp | None = Field(description="Set exactly when the issue is closed.")

    @model_validator(mode="after")
    def _closed_at_exactly_when_closed(self) -> Self:
        if (self.state == "closed") != (self.closed_at is not None):
            msg = "closed_at must be set when the issue is closed and null otherwise"
            raise ValueError(msg)
        return self


class PullChecks(Contract):
    state: Literal["passing", "failing", "pending", "none"] = Field(
        description=(
            "failing only when a check ended in failure, timed out or failed to start; a "
            "cancelled or skipped check alone is not a failure."
        )
    )
    failing: list[Text] = Field(
        description="The names of the failing checks: empty unless the state is failing."
    )

    @model_validator(mode="after")
    def _failing_named_exactly_when_failing(self) -> Self:
        if (self.state == "failing") != bool(self.failing):
            msg = "failing must name a check when the state is failing and be empty otherwise"
            raise ValueError(msg)
        return self


class GithubPull(Contract):
    ref: ItemRef
    title: str
    state: Literal["open", "merged", "closed"]
    draft: bool
    url: GithubUrl
    head_ref: Text
    head_repo: RepoRef | None = Field(
        default=None,
        description=(
            "The repo the head branch is in: the PR's own repo, or a fork. Null when it is not "
            "known (the fork was deleted): no session then attaches to the PR by its branch "
            "(G5). Ingest refuses a PR that leaves the key out (domain/limits.py); only a "
            "snapshot stored before the field existed has none, and it reads as null."
        ),
    )
    base_ref: Text
    author: Text
    closes: list[ItemRef]
    review_decision: Literal["approved", "changes_requested", "review_required"] | None
    checks: PullChecks
    merge_state: Literal[
        "clean", "blocked", "behind", "dirty", "unstable", "has_hooks", "draft", "unknown"
    ] = Field(description="GitHub's merge state, lower-cased: clean means it can merge now.")
    created_at: Timestamp
    updated_at: Timestamp
    merged_at: Timestamp | None = Field(description="Set exactly when the PR is merged.")

    @model_validator(mode="after")
    def _merged_at_exactly_when_merged(self) -> Self:
        if (self.state == "merged") != (self.merged_at is not None):
            msg = "merged_at must be set when the PR is merged and null otherwise"
            raise ValueError(msg)
        return self


class GithubData(Contract):
    """Repos, milestones, issues and PRs, as section 4.1 scopes them."""

    repos: list[GithubRepo]
    milestones: list[GithubMilestone]
    issues: list[GithubIssue]
    pulls: list[GithubPull]


# --- sessions data (section 4.2)

type SessionState = Literal["busy", "idle", "stopped", "failed", "dead"]
LIVE_STATES: frozenset[SessionState] = frozenset({"busy", "idle"})


class SessionAccount(Contract):
    name: SafeName


class SessionFields(Contract):
    """The section 4.2 fields every view of a session carries (all but ``attached_to``)."""

    session_id: SafeName
    name: SessionName | None = Field(
        description=(
            "Null for an unnamed session, or one whose name is not a short line without a path "
            "separator; never empty."
        )
    )
    account: SafeName
    kind: Literal["background", "interactive", "transcript", "record"]
    state: SessionState = Field(description="Live means busy or idle.")
    backend: Literal["bg", "tmux", "ext"] | None
    repo: RepoRef | None = Field(
        description=(
            "From git in the session's working directory; null when it is gone, not a checkout "
            "or has no GitHub remote."
        )
    )
    repo_dir: Annotated[str, Field(min_length=1, pattern=DIRECTORY_NAME_PATTERN)] = Field(
        description=(
            "The working directory's name, never a path (nor . or ..), with no control "
            "character or line break."
        )
    )
    branch: BranchName | None = Field(description="Null as for repo, or when the head is detached.")
    worktree: bool
    parent_session_id: SafeName | None = Field(description="Crew lineage; null for a root.")
    remote_control: Literal["ok", "down", "none"]
    pending_approvals: SessionCount | None = Field(
        description="Open crew approvals for the session; null when they cannot be read."
    )
    waiting: bool = Field(description="Blocked on a permission prompt or a question.")
    started_at: Timestamp
    last_agent_at: Timestamp | None = Field(description="Null when the agent has not answered.")
    last_user_at: Timestamp | None = Field(description="Null when no user message was sent.")
    ended_at: Timestamp | None = Field(
        description="For a session that is not live, when it was last updated; null while live."
    )

    @model_validator(mode="after")
    def _ended_exactly_when_not_live(self) -> Self:
        if (self.state in LIVE_STATES) != (self.ended_at is None):
            msg = "ended_at must be null while the session is live (busy, idle) and set otherwise"
            raise ValueError(msg)
        return self


class SessionRecord(SessionFields):
    """One session as the collector sends it."""

    attached_to: ItemRef | None = Field(
        description="An epic ref set by the host's attach rules (D6), else null."
    )


class SessionsData(Contract):
    """Accounts and their sessions: live ones, and those ended in the last 7 days."""

    accounts: list[SessionAccount]
    sessions: list[SessionRecord]
    state_unknown: SessionCount | None = Field(
        default=None,
        description=(
            "How many sessions the tool lists in its state `unknown`: each may be live, and "
            "none of them is in `sessions` (D16). Ingest refuses a snapshot that leaves the key "
            "out or sends null (domain/limits.py); only a snapshot stored before the field "
            "existed has none, and it reads as null: not known."
        ),
    )


# --- system data (section 4.3)


class SystemMachine(Contract):
    """The Mac as a whole, at one moment: numbers only (D21)."""

    cpu_percent: Percent
    cpu_count: Annotated[int, Field(strict=True, ge=1, le=MAX_CPUS)] = Field(
        description="Logical cores."
    )
    load_1m: Load
    load_5m: Load
    load_15m: Load
    memory_total_bytes: ByteCount
    memory_used_bytes: ByteCount = Field(
        description="App, wired and compressed memory; the file cache is not in it."
    )
    memory_compressed_bytes: ByteCount = Field(
        description="The part of memory_used_bytes that holds compressed memory."
    )
    swap_total_bytes: ByteCount
    swap_used_bytes: ByteCount
    disk_total_bytes: ByteCount
    disk_free_bytes: ByteCount

    @model_validator(mode="after")
    def _no_part_is_more_than_its_whole(self) -> Self:
        if (
            self.memory_compressed_bytes > self.memory_used_bytes
            or self.memory_used_bytes > self.memory_total_bytes
            or self.swap_used_bytes > self.swap_total_bytes
            or self.disk_free_bytes > self.disk_total_bytes
        ):
            msg = "a part of the memory, the swap or the disk is more than its whole"
            raise ValueError(msg)
        return self


class SystemUsage(Contract):
    """What a set of processes used, summed over them."""

    cpu_percent: Percent
    memory_bytes: ByteCount = Field(
        description=(
            "The processes' memory footprints, compressed and swapped memory included: the "
            "footprints of every process can add up to more than the Mac's memory."
        )
    )
    processes: Annotated[int, Field(strict=True, ge=0, le=MAX_PROCESSES)]


class SystemSession(SystemUsage):
    """One live agent session: its process and every one below it, but for another session's."""

    session_id: SafeName


class SystemData(Contract):
    """The Mac's totals, and its processes split between the live sessions and the rest."""

    machine: SystemMachine
    sessions: list[SystemSession]
    other: SystemUsage = Field(description="Every process that is in no session's tree.")


# --- the envelope, one per source


class Envelope(Contract):
    """What every snapshot carries around its ``data``."""

    schema_version: Literal[1] = Field(alias="schema", description="The contract's version.")
    collected_at: Timestamp
    collector: CollectorInfo
    complete: bool = Field(description="False when anything in ``errors`` cut the data short.")
    errors: list[SnapshotError]

    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True)


class GithubSnapshot(Envelope):
    source: Literal["github"]
    data: GithubData


class SessionsSnapshot(Envelope):
    source: Literal["sessions"]
    data: SessionsData


class SystemSnapshot(Envelope):
    source: Literal["system"]
    data: SystemData


Snapshot = Annotated[
    GithubSnapshot | SessionsSnapshot | SystemSnapshot, Field(discriminator="source")
]


class StoredSnapshot(Contract):
    """A snapshot as the store keeps it: whole, with when the app received it."""

    received_at: Timestamp
    snapshot: Snapshot


# --- GET /api/snapshots


class SourceStatus(Contract):
    """The latest snapshot of one source, without its data.

    ``state`` is ``reported`` (a snapshot is stored), ``absent`` (the source never reported) or
    ``unreadable`` (what the store holds is corrupt or of another schema: ``detail`` says what).
    The other fields are null, and ``errors`` and ``counts`` empty, unless ``reported``.
    """

    source: SourceName
    state: Literal["reported", "absent", "unreadable"]
    detail: str | None
    collected_at: Timestamp | None
    received_at: Timestamp | None
    collector: CollectorInfo | None
    complete: bool | None
    errors: list[SnapshotError]
    counts: dict[str, NonNegativeInt] = Field(
        description="Items per list of the snapshot's data (repos, issues, sessions, ...)."
    )


class SnapshotList(Contract):
    """Every source the contract names, in its order."""

    sources: list[SourceStatus]


class SnapshotReceipt(Contract):
    """What a stored ``PUT`` answers."""

    source: SourceName
    received_at: Timestamp
    counts: dict[str, NonNegativeInt]
