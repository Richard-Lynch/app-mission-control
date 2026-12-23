"""What the ``ccs`` command line (agent-sessions) prints, read through an allowlist (design D8).

Each model names the only fields the collector reads and ignores every other one, so a field the
tool adds, or one that carries prompt or reply text (its ``last`` and ``escalation`` columns, a
crew approval's ``request``), is never held, let alone sent. The keys of the tool's ``sources``
map are its text too: a message repeats one only from a fixed vocabulary, and an account named
only there is used only when it is a plain short name. Checked against ccs 0.40.0.

The fields that are sent as the tool gives them are read as the contract's own types (design
section 4.2), so what the app would refuse is never sent: a session id, an account or a crew
parent that is not a plain short name makes its row unreadable, and a name that is not one short
line without a path separator is not sent (the session is, unnamed).
"""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
    field_validator,
)

from app_mission_control.modules.snapshots.ports.models import (
    SAFE_NAME_PATTERN,
    SafeName,
    SessionName,
    SessionState,
)

LIST_ARGS = ("list", "--json", "--all")
"""Every session of every account, stopped ones included. Read-only."""
PENDING_ARGS = ("crew", "pending", "--json")
"""The open crew approvals. Read-only."""

type RemoteControl = Literal["ok", "down", "none"]

STATES: dict[str, SessionState] = {
    "busy": "busy",
    "idle": "idle",
    # Blocked on a permission prompt or a question: live and not working; `waiting` says the rest.
    "waiting": "idle",
    "shell": "idle",  # live, at a shell prompt
    "starting": "busy",  # started, its process not seen yet
    "stopped": "stopped",
    "failed": "failed",
    "dead": "dead",
}
"""The tool's STATE column as the contract's. Its ``unknown`` is not here: it is never guessed."""
UNKNOWN_STATE = "unknown"
"""The tool's word for a session that may be live but whose status it does not recognise: such
a row is set aside and counted (D16)."""
WAITING = "waiting"
OK_STATUSES = frozenset({"ok", "not present"})
"""A source's status that is not a failed read (``not present``: there was nothing to read)."""
_ACCOUNT_SOURCE = re.compile(r"^(?P<what>.+) \[(?P<account>[^\]]+)\]$")
LISTING_SOURCE = "claude agents --json"
"""The source that is an account's list of sessions: with none of them read, nothing was."""
SOURCE_LABELS = frozenset(
    {
        LISTING_SOURCE,
        "process table",
        "attach clients",
        "tmux clients",
        "transcripts",
        "subagents",
        "sessions.json",
        "crew escalations",
    }
)
"""The tool's own names for its sources (ccs 0.40.0): the only ones a message may repeat."""
_SAFE_ACCOUNT = re.compile(SAFE_NAME_PATTERN)
"""An account name that cannot be a path or a sentence (the contract's pattern): the only kind
that is ever sent, whether a session row or a source key gives it."""
_SESSION_NAME: TypeAdapter[str] = TypeAdapter(SessionName)


def _utc_second(moment: datetime) -> datetime:
    """``moment`` as the contract wants a timestamp: UTC, to the second.

    Raises:
        ValueError: It is too near the ends of time to be said in UTC, so its row is unreadable.
    """
    try:
        return moment.astimezone(UTC).replace(microsecond=0)
    except OverflowError as error:
        msg = "a timestamp that cannot be converted to UTC"
        raise ValueError(msg) from error


Moment = Annotated[AwareDatetime, AfterValidator(_utc_second)]
"""A timestamp of the tool, converted as it is read: a row with an impossible one is unreadable."""


class _Tool(BaseModel):
    """Base of what the tool prints: only the fields a model names are read."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class CcsCrew(_Tool):
    parent: SafeName | None = Field(
        default=None,
        description=(
            "The session that started this one; absent, null or empty for a root. Anything but "
            "a plain short name makes the row unreadable: its lineage is then not known."
        ),
    )

    @field_validator("parent", mode="before")
    @classmethod
    def _no_parent_when_empty(cls, value: object) -> object:
        return None if value == "" else value


class CcsSession(_Tool):
    """One row of ``ccs list --json``: the allowlist a snapshot's session is built from."""

    session_id: SafeName
    id: str | None = None
    name: str | None = Field(default=None, description="Read; sent only as ``sent_name``.")
    account: SafeName | None = Field(
        default=None,
        description=(
            "Absent, null or empty when the host has one account. Anything but a plain short "
            "name (a path, a sentence, a token) makes the row unreadable: it is never sent."
        ),
    )
    kind: Literal["background", "interactive", "transcript", "record"]
    state: Literal["busy", "idle", "waiting", "shell", "starting", "stopped", "failed", "dead"]
    backend: Literal["bg", "tmux", "ext"] | None = None
    cwd: str | None = Field(default=None, description="A host path: read, never sent.")
    worktree: bool = False
    rc: str | None = None
    started_at: Moment | None = None
    last_agent_at: Moment | None = None
    last_user_at: Moment | None = None
    updated_at: Moment | None = None
    crew: CcsCrew | None = None

    @field_validator("account", mode="before")
    @classmethod
    def _no_account_when_empty(cls, value: object) -> object:
        return None if value == "" else value

    @property
    def contract_state(self) -> SessionState:
        return STATES[self.state]

    @property
    def waiting(self) -> bool:
        return self.state == WAITING

    @property
    def remote_control(self) -> RemoteControl:
        """``ok`` or ``down``; the tool's dash and its ``?`` (no evidence) are ``none``."""
        if self.rc == "ok":
            return "ok"
        return "down" if self.rc == "down" else "none"

    @property
    def shown_name(self) -> str | None:
        """The name a person gave it: None when empty, or when it is only the tool's id."""
        name = (self.name or "").strip()
        if not name or name in {self.session_id, self.id}:
            return None
        return name

    @property
    def sent_name(self) -> str | None:
        """``shown_name`` when the contract takes it, else None: no path, no long line."""
        name = self.shown_name
        if name is None:
            return None
        try:
            return _SESSION_NAME.validate_python(name)
        except ValidationError:
            return None

    @property
    def parent(self) -> str | None:
        return self.crew.parent if self.crew is not None else None


class CcsListing(_Tool):
    """The whole answer of ``ccs list --json``: its rows, and how each of its sources read."""

    sessions: list[JsonValue]
    sources: dict[str, str] = Field(default_factory=dict)


class CcsApproval(_Tool):
    """One open crew approval: only whose it is."""

    session: Annotated[str, Field(min_length=1)]


_PENDING: TypeAdapter[list[CcsApproval]] = TypeAdapter(list[CcsApproval])


def parse_listing(stdout: str) -> CcsListing | None:
    """The listing in ``stdout``, or None when it is not one."""
    try:
        return CcsListing.model_validate_json(stdout)
    except ValidationError:
        return None


def parse_session(row: JsonValue) -> CcsSession | None:
    """One row through the allowlist, or None when it cannot be read as a session."""
    try:
        return CcsSession.model_validate(row)
    except ValidationError:
        return None


def state_is_unknown(row: JsonValue) -> bool:
    """Whether the tool lists this session in its state ``unknown`` (it may be live: D16)."""
    return isinstance(row, dict) and row.get("state") == UNKNOWN_STATE


def row_account(row: JsonValue) -> str | None:
    """The account a row names, for saying whose row could not be read."""
    account = row.get("account") if isinstance(row, dict) else None
    return account if isinstance(account, str) and account else None


def parse_pending(stdout: str) -> dict[str, int] | None:
    """Open approvals per session id from ``ccs crew pending --json``; None when unreadable."""
    try:
        approvals = _PENDING.validate_json(stdout)
    except ValidationError:
        return None
    counts: dict[str, int] = {}
    for approval in approvals:
        counts[approval.session] = counts.get(approval.session, 0) + 1
    return counts


def _split(source: str) -> tuple[str, str | None]:
    """A source key as ``(what, account or None)``: ``transcripts [a1]`` names an account."""
    match = _ACCOUNT_SOURCE.match(source)
    return (match["what"], match["account"]) if match else (source, None)


def source_label(what: str) -> str:
    """What to call a source in a message: one of a fixed vocabulary, never the tool's text."""
    if what in SOURCE_LABELS:
        return what
    return "a tmux server" if what.startswith("tmux:") else "a source"


def safe_account(account: str | None, known: frozenset[str] = frozenset()) -> str | None:
    """``account`` when it may be sent: one seen on a session row, or a plain short name."""
    if account is not None and (account in known or _SAFE_ACCOUNT.fullmatch(account)):
        return account
    return None


def unread_sources(sources: dict[str, str], known: frozenset[str]) -> list[tuple[str | None, str]]:
    """The tool's sources that failed to read: ``(account or None, label)`` each.

    A source's key and its status are the tool's text and may hold a host path or a local name:
    neither is sent. The label is from a fixed vocabulary, the account only a safe one.
    """
    unread: list[tuple[str | None, str]] = []
    for source, status in sources.items():
        if status in OK_STATUSES:
            continue
        what, account = _split(source)
        unread.append((safe_account(account, known), source_label(what)))
    return unread


def source_accounts(sources: dict[str, str]) -> set[str]:
    """Every account the tool's sources name safely, readable or not."""
    named = (safe_account(_split(source)[1]) for source in sources)
    return {account for account in named if account is not None}


def no_listing_was_read(sources: dict[str, str]) -> bool:
    """Whether the tool listed its accounts' sessions and every such listing failed."""
    statuses = [status for source, status in sources.items() if _split(source)[0] == LISTING_SOURCE]
    return bool(statuses) and all(status not in OK_STATUSES for status in statuses)
