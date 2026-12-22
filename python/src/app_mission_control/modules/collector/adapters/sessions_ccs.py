"""What the ``ccs`` command line (agent-sessions) prints, read through an allowlist (design D8).

Each model names the only fields the collector reads and ignores every other one, so a field the
tool adds, or one that carries prompt or reply text (its ``last`` and ``escalation`` columns, a
crew approval's ``request``), is never held, let alone sent. Checked against ccs 0.40.0.
"""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
)

from app_mission_control.modules.snapshots.ports.models import (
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
WAITING = "waiting"
OK_STATUSES = frozenset({"ok", "not present"})
"""A source's status that is not a failed read (``not present``: there was nothing to read)."""
_ACCOUNT_SOURCE = re.compile(r"^(?P<what>.+) \[(?P<account>[^\]]+)\]$")


class _Tool(BaseModel):
    """Base of what the tool prints: only the fields a model names are read."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class CcsCrew(_Tool):
    parent: str | None = None


class CcsSession(_Tool):
    """One row of ``ccs list --json``: the allowlist a snapshot's session is built from."""

    session_id: Annotated[str, Field(min_length=1)]
    id: str | None = None
    name: str | None = None
    account: str | None = Field(default=None, description="Absent when the host has one account.")
    kind: Literal["background", "interactive", "transcript", "record"]
    state: Literal["busy", "idle", "waiting", "shell", "starting", "stopped", "failed", "dead"]
    backend: Literal["bg", "tmux", "ext"] | None = None
    cwd: str | None = Field(default=None, description="A host path: read, never sent.")
    worktree: bool = False
    rc: str | None = None
    started_at: AwareDatetime | None = None
    last_agent_at: AwareDatetime | None = None
    last_user_at: AwareDatetime | None = None
    updated_at: AwareDatetime | None = None
    crew: CcsCrew | None = None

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
    def parent(self) -> str | None:
        return (self.crew.parent if self.crew is not None else None) or None


class CcsListing(_Tool):
    """The whole answer of ``ccs list --json``: its rows, and how each of its sources read."""

    sessions: list[JsonValue]
    sources: dict[str, str] = Field(default_factory=dict)


class CcsApproval(_Tool):
    """One open crew approval: only whose it is."""

    session: Annotated[str, Field(min_length=1)]


_PENDING: TypeAdapter[list[CcsApproval]] = TypeAdapter(list[CcsApproval])


def second(moment: datetime | None) -> datetime | None:
    """``moment`` as the contract wants a timestamp: UTC, to the second."""
    return None if moment is None else moment.astimezone(UTC).replace(microsecond=0)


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


def unread_sources(sources: dict[str, str]) -> list[tuple[str | None, str]]:
    """The tool's sources that failed to read: ``(account or None, what)`` each.

    The status text itself is left behind: it may quote a host path.
    """
    unread: list[tuple[str | None, str]] = []
    for source, status in sources.items():
        if status in OK_STATUSES:
            continue
        match = _ACCOUNT_SOURCE.match(source)
        unread.append((match["account"], match["what"]) if match else (None, source))
    return unread


def source_accounts(sources: dict[str, str]) -> set[str]:
    """Every account the tool's sources name, readable or not."""
    return {match["account"] for source in sources if (match := _ACCOUNT_SOURCE.match(source))}
