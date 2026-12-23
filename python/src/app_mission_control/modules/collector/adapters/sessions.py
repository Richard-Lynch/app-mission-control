"""The ``sessions`` source: agent sessions and teams from the host's ``ccs`` command line.

One ``ccs list --json --all`` (every account's sessions, with crew lineage) and one ``ccs crew
pending --json`` (open approvals): both read-only, and nothing here ever starts, stops or messages
a session. Each session is built from an allowlist of the tool's fields (``sessions_ccs.py``,
design D8); ``repo`` and ``branch`` come from git in its working directory (``sessions_git.py``),
looked up only for the sessions that are sent. When the tool cannot be run or gives no listing,
nothing is sent and the source fails (the app keeps its last snapshot, which goes stale). When it
answers but part could not be read, the snapshot is partial with the reason in ``errors``. A
reason is built from fixed words only: never the tool's messages or the names it gives its
sources, which may hold host paths (the detail is logged on the host instead), and an account is
sent only when it is a plain short name: a row that names any other is unreadable, and so is one
whose session id or crew parent is not a plain short name. A name that is not a short line
without a path separator is not sent: its session is, unnamed, and the count is logged on the
host; so is the count of sessions whose branch the contract does not take, sent with no branch
(design D17). A session the tool lists in its state ``unknown`` is set aside without making the
snapshot partial: it is not sent as a session, and how many there are is sent as the snapshot's
``state_unknown`` (design D16).
"""

from datetime import datetime, timedelta
from typing import Literal

import structlog
from pydantic import ValidationError

from app_mission_control.modules.collector.adapters.sessions_ccs import (
    LIST_ARGS,
    PENDING_ARGS,
    CcsListing,
    CcsSession,
    no_listing_was_read,
    parse_listing,
    parse_pending,
    parse_session,
    row_account,
    safe_account,
    source_accounts,
    state_is_unknown,
    unread_sources,
)
from app_mission_control.modules.collector.adapters.sessions_git import (
    GitInspector,
    directory_name,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
)
from app_mission_control.modules.collector.domain.sessions_config import (
    SessionsConfig,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    CommandRunner,
    SnapshotSource,
    SourceError,
)
from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.snapshots.ports.models import (
    LIVE_STATES,
    MAX_SESSION_COUNT,
    SessionAccount,
    SessionRecord,
    SessionsData,
    SnapshotError,
)

ENDED_WINDOW = timedelta(days=7)
"""How long an ended session is still sent (design section 4.2)."""
LIST_TIMEOUT_S = 120.0
PENDING_TIMEOUT_S = 30.0
TOOL = "ccs"
"""The ``target`` of an error that is the tool's, not one account's."""
DEFAULT_ACCOUNT = "default"
"""The account of every session on a host with a single, unnamed account."""


class _Problems:
    """What could not be read this cycle: the snapshot's ``errors``, in the order found."""

    def __init__(self) -> None:
        self.errors: list[SnapshotError] = []

    def add(self, target: str | None, message: str) -> None:
        error = SnapshotError(target=target or TOOL, message=message)
        if error not in self.errors:
            self.errors.append(error)


class SessionsSource:
    """Implements ``SnapshotSource`` for ``sessions``."""

    name: Literal["sessions"] = "sessions"

    def __init__(self, *, clock: Clock, runner: CommandRunner) -> None:
        self._clock = clock
        self._runner = runner

    async def collect(self, config: CollectorConfig) -> Collection | None:
        """Gather every account's sessions once.

        Returns:
            The live sessions and those that ended in the last 7 days; not ``complete``, with the
            reason in ``errors``, when the tool answered but part of it could not be read.

        Raises:
            SourceError: The tool could not be run, gave no listing, read no account's
                sessions, or lists more sessions in its state ``unknown`` than the contract
                counts: nothing is sent, so the app keeps its last snapshot, which goes stale,
                instead of an empty list (D3).
        """
        settings = config.sessions
        now = self._clock.now().replace(microsecond=0)
        problems = _Problems()
        listing, returncode = await self._listing(settings.command)
        rows, state_unknown = _rows(listing, problems)
        if state_unknown > MAX_SESSION_COUNT:
            # The contract counts no further, and a smaller number would be a guess: nothing is
            # sent, in the module's own words, rather than a snapshot its model refuses.
            msg = (
                f"ccs lists more than {MAX_SESSION_COUNT} sessions in a state it does not know: "
                "the contract counts no further, so nothing is sent"
            )
            raise SourceError(msg)
        if not rows and no_listing_was_read(listing.sources):
            msg = "ccs answered, but no account's sessions could be read"
            raise SourceError(msg)
        known = frozenset(_account(row) for row in rows)
        for account, label in unread_sources(listing.sources, known):
            problems.add(account, f"{label} could not be read")
        if returncode != 0 and not problems.errors:
            problems.add(TOOL, f"ccs list exited with code {returncode}")
        accounts = sorted(known | source_accounts(listing.sources))
        sendable = [row for row in rows if _is_sent(row, now, problems)]
        pending = await self._pending(settings.command, problems) if sendable else {}
        git = GitInspector(self._runner)
        sessions: list[SessionRecord] = []
        for row in sendable:
            try:
                sessions.append(await _record(row, settings, git, pending))
            # The contract refused it (a count of approvals over its bound included): leave it
            # out, and say so.
            except ValidationError as error:
                structlog.get_logger(__name__).warning(
                    "session_left_out", session_id=row.session_id, problems=error.error_count()
                )
                problems.add(_account(row), "a session the contract does not allow was left out")
        sessions.sort(key=lambda session: (session.started_at, session.session_id))
        unnamed = sum(1 for row in sendable if row.shown_name != row.sent_name)
        if unnamed:
            structlog.get_logger(__name__).info("session_names_not_sent", count=unnamed)
        no_branch = sum(1 for row in sendable if git.branch_refused(row.cwd))
        if no_branch:
            structlog.get_logger(__name__).info("session_branches_not_sent", count=no_branch)
        return _collection(accounts, sessions, state_unknown, problems)

    async def _listing(self, command: str) -> tuple[CcsListing, int]:
        """The tool's listing, and the exit code it came with.

        Raises:
            SourceError: The tool could not be run, or what it printed is not a listing.
        """
        result = await self._run((command, *LIST_ARGS), LIST_TIMEOUT_S)
        if result is None:
            msg = "ccs could not be run: is it installed and on PATH? (see [sessions] command)"
            raise SourceError(msg)
        listing = parse_listing(result.stdout)
        if listing is None:
            msg = f"ccs list gave no readable answer (exit code {result.returncode})"
            raise SourceError(msg)
        return listing, result.returncode

    async def _pending(self, command: str, problems: _Problems) -> dict[str, int] | None:
        """Open approvals per session id; None, with the reason in ``problems``, when unread."""
        result = await self._run((command, *PENDING_ARGS), PENDING_TIMEOUT_S)
        counts = None if result is None or result.returncode != 0 else parse_pending(result.stdout)
        if counts is None:
            problems.add(TOOL, "crew approvals could not be read")
        return counts

    async def _run(self, argv: tuple[str, ...], timeout_s: float) -> CommandResult | None:
        """One tool command's answer; None when it gave none. The detail is logged, not sent."""
        log = structlog.get_logger(__name__).bind(source=self.name, command=" ".join(argv[1:]))
        try:
            result = await self._runner.run(argv, timeout_s=timeout_s)
        except CommandError as error:
            log.warning("sessions_command_failed", detail=str(error))
            return None
        if result.returncode != 0:
            log.warning(
                "sessions_command_exited",
                returncode=result.returncode,
                detail=result.stderr.strip()[-500:],
            )
        return result


def _collection(
    accounts: list[str], sessions: list[SessionRecord], state_unknown: int, problems: _Problems
) -> Collection:
    return Collection(
        data=SessionsData(
            accounts=[SessionAccount(name=name) for name in accounts],
            sessions=sessions,
            state_unknown=state_unknown,
        ),
        complete=not problems.errors,
        errors=tuple(problems.errors),
    )


def _rows(listing: CcsListing, problems: _Problems) -> tuple[list[CcsSession], int]:
    """Every row that reads as a session; the others are counted in ``problems`` per account.

    A row in the tool's state ``unknown`` is neither: it is set aside and counted, whatever
    else it holds and however old it is, and does not make the snapshot partial (design D16).

    Returns:
        The rows, and how many rows were set aside (the snapshot's ``state_unknown``).
    """
    rows: list[CcsSession] = []
    unread_accounts: list[str | None] = []
    unknown = 0
    for raw in listing.sessions:
        if state_is_unknown(raw):
            unknown += 1
            continue
        row = parse_session(raw)
        if row is None:
            unread_accounts.append(row_account(raw))
        else:
            rows.append(row)
    if unknown:
        structlog.get_logger(__name__).info("sessions_in_unknown_state_set_aside", count=unknown)
    # An unreadable row's account is named only when a readable row or a plain name vouches for it.
    known = frozenset(_account(row) for row in rows)
    unread: dict[str | None, int] = {}
    for account in unread_accounts:
        target = safe_account(account, known)
        unread[target] = unread.get(target, 0) + 1
    for target, count in unread.items():
        problems.add(target, f"{count} session(s) could not be read and were left out")
    return rows, unknown


def _account(row: CcsSession) -> str:
    return row.account or DEFAULT_ACCOUNT


def _ended_at(row: CcsSession) -> datetime | None:
    """When a session that is not live was last updated (the tool has no end time)."""
    return row.updated_at or row.started_at


def _is_sent(row: CcsSession, now: datetime, problems: _Problems) -> bool:
    """Live sessions always; ended ones inside the window. One with no date at all cannot be."""
    if (row.started_at or row.updated_at) is None:
        problems.add(_account(row), "a session with no start time was left out")
        return False
    if row.contract_state in LIVE_STATES:
        return True
    ended = _ended_at(row)
    return ended is not None and now - ended <= ENDED_WINDOW


async def _record(
    row: CcsSession, settings: SessionsConfig, git: GitInspector, pending: dict[str, int] | None
) -> SessionRecord:
    """The contract's session, from the allowlisted row, git and the host's attach rules."""
    checkout = await git.inspect(row.cwd)
    account = _account(row)
    live = row.contract_state in LIVE_STATES
    return SessionRecord.model_validate(
        {
            "session_id": row.session_id,
            "name": row.sent_name,
            "account": account,
            "kind": row.kind,
            "state": row.contract_state,
            "backend": row.backend,
            "repo": checkout.repo,
            "repo_dir": directory_name(row.cwd),
            "branch": checkout.branch,
            "worktree": row.worktree,
            "parent_session_id": row.parent,
            # The rules are the host's and see the name the tool gives, sent or not (D6).
            "attached_to": settings.attached_to(
                name=row.shown_name, repo=checkout.repo, account=account, branch=checkout.branch
            ),
            "remote_control": row.remote_control,
            "pending_approvals": None if pending is None else pending.get(row.session_id, 0),
            "waiting": row.waiting,
            "started_at": row.started_at or row.updated_at,
            "last_agent_at": row.last_agent_at,
            "last_user_at": row.last_user_at,
            "ended_at": None if live else _ended_at(row),
        }
    )


def build_source(*, clock: Clock, runner: CommandRunner) -> SnapshotSource:
    """The ``sessions`` source, as ``module.py`` builds it (``SourceBuilder``)."""
    return SessionsSource(clock=clock, runner=runner)
