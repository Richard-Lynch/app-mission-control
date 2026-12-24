"""The ``sessions`` source and its ``[sessions]`` config section.

This file is the sessions collector stream's (S3). Every row, name, account and path below is
invented (design D9): the rows have the shape ``ccs list --json --all`` prints (ccs 0.40.0), with
every field the tool reports, including the ones the collector must never send.
"""

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
import structlog
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app_mission_control.main import create_app
from app_mission_control.modules.collector.adapters import sessions as sessions_adapter
from app_mission_control.modules.collector.adapters.command import (
    SubprocessRunner,
)
from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.adapters.http import (
    HttpSnapshotSender,
)
from app_mission_control.modules.collector.adapters.sessions import (
    build_source,
)
from app_mission_control.modules.collector.adapters.sessions_git import (
    directory_name,
    github_repo,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
)
from app_mission_control.modules.collector.domain.sessions_config import (
    AttachRule,
    SessionsConfig,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    ConfigError,
    SourceError,
)
from app_mission_control.modules.snapshots.ports.models import (
    MAX_SESSION_COUNT,
    SessionRecord,
    SessionsData,
)
from tests.conftest import NOW, FixedClock
from tests.modules.collector.conftest import COLLECTOR, EXAMPLE_CONFIG, LOCAL_RUN, MINIMAL_CONFIG
from tests.modules.collector.fakes import (
    CONFIG,
    RecordingSender,
    StaticLoader,
)

type Row = dict[str, object]

LIST = ("ccs", "list", "--json", "--all")
PENDING = ("ccs", "crew", "pending", "--json")
LEAD = "aaaaaaaa-0000-4000-8000-000000000001"
CHILD = "aaaaaaaa-0000-4000-8000-000000000002"
PROMPT = "please rewrite the guidance loop and tell nobody"
REQUEST = "[approval needed] Bash: launch the rocket"
GONE = "/home/tester/work/gone"
"""A working directory that does not exist: what most ended sessions have."""


def iso(moment: datetime) -> str:
    """A timestamp as the tool prints one: UTC with milliseconds."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + "123Z"


def stamp(moment: datetime) -> str:
    """The same moment as the contract carries it."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(session_id: str = LEAD, /, **changes: object) -> Row:
    """One live background session as the tool lists it, with every field it reports."""
    started = NOW - timedelta(hours=4)
    base: Row = {
        "kind": "background",
        "id": "abcd1234",
        "session_id": session_id,
        "name": "guidance-lead",
        "cwd": GONE,
        "pid": 4242,
        "status": "busy",
        "raw_state": "working",
        "started_at_ms": int(started.timestamp() * 1000),
        "account": "a1",
        "state": "busy",
        "agents": 2,
        "ref": "abcd1234",
        "rc": "ok",
        "where": "background",
        "last": PROMPT,
        "backend": "bg",
        "managed": True,
        "bg_id": "abcd1234",
        "repo": "rocket",
        "worktree": False,
        "age_s": 14400,
        "attached": [{"pid": 77, "where": "terminal"}],
        "started_at": iso(started),
        "last_agent_at": iso(NOW - timedelta(minutes=2)),
        "last_agent_s": 120,
        "last_user_at": iso(NOW - timedelta(hours=3)),
        "last_user_s": 10800,
        "updated_at": iso(NOW - timedelta(minutes=2)),
        "updated_s": 120,
    }
    return {**base, **changes}


def ended(session_id: str, ago: timedelta, /, **changes: object) -> Row:
    """A stopped session last updated ``ago`` before the clock's time."""
    values: Row = {
        "state": "stopped",
        "status": None,
        "pid": None,
        "rc": "—",
        "where": "—",
        "started_at": iso(NOW - ago - timedelta(hours=1)),
        "last_agent_at": iso(NOW - ago),
        "last_user_at": None,
        "updated_at": iso(NOW - ago),
    }
    return row(session_id, **{**values, **changes})


def listing(*rows: Row, sources: dict[str, str] | None = None) -> str:
    document = {
        "sessions": list(rows),
        "sources": {"claude agents --json [a1]": "ok", "process table": "ok"}
        if sources is None
        else sources,
        "override": None,
        "notices": [],
    }
    return json.dumps(document)


def answer(stdout: str = "", returncode: int = 0, stderr: str = "") -> CommandResult:
    return CommandResult(returncode=returncode, stdout=stdout, stderr=stderr)


class HostRunner:
    """A ``CommandRunner`` double: scripted answers for the tool, the real git for ``git``."""

    def __init__(
        self,
        list_answer: CommandResult | Exception,
        pending_answer: CommandResult | Exception | None = None,
    ) -> None:
        self.answers: dict[tuple[str, ...], CommandResult | Exception] = {
            LIST[1:]: list_answer,
            PENDING[1:]: answer("[]") if pending_answer is None else pending_answer,
        }
        self.commands: list[tuple[str, ...]] = []
        self._real = SubprocessRunner()

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        command = tuple(argv)
        self.commands.append(command)
        if command[0] == "git":
            return await self._real.run(command, timeout_s=timeout_s)
        scripted = self.answers[command[1:]]  # whatever the tool is called; KeyError: unscripted
        if isinstance(scripted, Exception):
            raise scripted
        return scripted


def git_read(directory: Path, *args: str) -> tuple[str, ...]:
    """A git command as the source runs one: in ``directory``, unable to execute anything."""
    safe = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")
    return ("git", "-C", str(directory), *safe, *args)


def make_directory(directory: Path) -> Path:
    directory.mkdir(parents=True)
    return directory


async def collect(
    runner: HostRunner, config: CollectorConfig = CONFIG, at: datetime = NOW
) -> Collection:
    collection = await build_source(clock=FixedClock(at), runner=runner).collect(config)
    assert isinstance(collection, Collection)
    return collection


def sent(collection: Collection) -> list[SessionRecord]:
    assert isinstance(collection.data, SessionsData)
    return collection.data.sessions


def with_sessions(**section: object) -> CollectorConfig:
    return CollectorConfig.model_validate({"app_url": "http://127.0.0.1:8000", "sessions": section})


async def git(directory: Path, *args: str) -> None:
    result = await SubprocessRunner().run(
        ("git", "-C", str(directory), "-c", "core.hooksPath=/dev/null", *args)
    )
    assert result.returncode == 0, result.stderr


async def checkout(directory: Path, *, remote: str | None, branch: str = "main") -> Path:
    """A git checkout at ``directory`` on ``branch``, with ``remote`` as its origin."""
    make_directory(directory)
    await git(directory, "init", "--quiet", f"--initial-branch={branch}")
    if remote is not None:
        await git(directory, "remote", "add", "origin", remote)
    return directory


async def detach(directory: Path) -> None:
    identity = ("-c", "user.name=Tester", "-c", "user.email=tester@example.invalid")
    quiet = ("-c", "commit.gpgsign=false", "commit", "--quiet", "--allow-empty", "-m", "first")
    await git(directory, *identity, *quiet)
    await git(directory, "checkout", "--quiet", "--detach")


# --- every field of section 4.2, and lineage


@pytest.mark.anyio
async def test_sessions_of_every_account_are_built_with_every_field(tmp_path: Path) -> None:
    work = await checkout(
        tmp_path / "rocket-guidance",
        remote="https://github.com/acme/rocket.git",
        branch="feat/guidance-loop",
    )
    failed_at = NOW - timedelta(hours=20)
    rows = [
        row(cwd=str(work), worktree=True),
        row(
            CHILD,
            name="guidance-tests",
            state="idle",
            rc="—",
            last_user_at=None,
            crew={"parent": LEAD, "parent_name": "guidance-lead", "depth": 1, "children": 0},
        ),
        ended(
            "bbbbbbbb-0000-4000-8000-000000000003",
            timedelta(hours=20),
            account="a2",
            name="survey-fuel-lines",
            state="failed",
            started_at=iso(failed_at - timedelta(hours=1)),
        ),
        row(
            "bbbbbbbb-0000-4000-8000-000000000004",
            account="a2",
            kind="interactive",
            backend="tmux",
            id="",
            name="",
            state="waiting",
            rc="down",
            started_at="2026-01-02T03:00:00.999+01:00",
            last_agent_at=None,
            last_user_at=None,
        ),
    ]
    sources = {"claude agents --json [a1]": "ok", "claude agents --json [a2]": "ok"}
    pending = [
        {"id": "p1", "session": LEAD, "status": "open", "request": REQUEST, "age": "2m"},
        {"id": "p2", "session": LEAD, "status": "open", "request": REQUEST, "age": "1m"},
    ]
    runner = HostRunner(answer(listing(*rows, sources=sources)), answer(json.dumps(pending)))

    collection = await collect(runner)

    assert (collection.complete, collection.errors) == (True, ())
    data = collection.data.model_dump(mode="json")
    assert data["accounts"] == [{"name": "a1"}, {"name": "a2"}]
    by_id = {session["session_id"]: session for session in data["sessions"]}
    assert by_id[LEAD] == {
        "session_id": LEAD,
        "name": "guidance-lead",
        "account": "a1",
        "kind": "background",
        "state": "busy",
        "backend": "bg",
        "repo": "acme/rocket",
        "repo_dir": "rocket-guidance",
        "branch": "feat/guidance-loop",
        "worktree": True,
        "parent_session_id": None,
        "attached_to": None,
        "remote_control": "ok",
        "pending_approvals": 2,
        "waiting": False,
        "started_at": stamp(NOW - timedelta(hours=4)),
        "last_agent_at": stamp(NOW - timedelta(minutes=2)),
        "last_user_at": stamp(NOW - timedelta(hours=3)),
        "ended_at": None,
    }
    child = by_id[CHILD]
    assert (child["parent_session_id"], child["state"], child["remote_control"]) == (
        LEAD,
        "idle",
        "none",
    )
    assert (child["pending_approvals"], child["last_user_at"], child["repo"]) == (0, None, None)
    failed = by_id["bbbbbbbb-0000-4000-8000-000000000003"]
    assert (failed["state"], failed["account"], failed["ended_at"]) == (
        "failed",
        "a2",
        stamp(failed_at),
    )
    asking = by_id["bbbbbbbb-0000-4000-8000-000000000004"]
    assert (asking["state"], asking["waiting"], asking["name"]) == ("idle", True, None)
    assert (asking["kind"], asking["backend"], asking["remote_control"]) == (
        "interactive",
        "tmux",
        "down",
    )
    # Whatever the tool emits becomes UTC to the second.
    assert asking["started_at"] == "2026-01-02T02:00:00Z"
    assert [session["started_at"] for session in data["sessions"]] == sorted(
        session["started_at"] for session in data["sessions"]
    )
    assert runner.commands[:2] == [LIST, PENDING]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool_state", "state", "waiting"),
    [
        ("busy", "busy", False),
        ("idle", "idle", False),
        ("waiting", "idle", True),
        ("shell", "idle", False),
        ("starting", "busy", False),
        ("stopped", "stopped", False),
        ("failed", "failed", False),
        ("dead", "dead", False),
    ],
)
async def test_the_tools_states_become_the_contracts(
    tool_state: str, state: str, waiting: bool
) -> None:
    (session,) = sent(await collect(HostRunner(answer(listing(row(state=tool_state))))))
    assert (session.state, session.waiting) == (state, waiting)
    # The tool has no end time: a session that is not live ended when it was last updated.
    live = state in {"busy", "idle"}
    assert session.ended_at == (None if live else NOW - timedelta(minutes=2))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("changes", "field", "expected"),
    [
        ({"rc": "ok"}, "remote_control", "ok"),
        ({"rc": "down"}, "remote_control", "down"),
        ({"rc": "—"}, "remote_control", "none"),
        ({"rc": "?"}, "remote_control", "none"),
        ({"name": ""}, "name", None),
        ({"name": "abcd1234"}, "name", None),
        ({"name": LEAD}, "name", None),
        ({"backend": None}, "backend", None),
        ({"backend": "ext"}, "backend", "ext"),
        ({"kind": "transcript"}, "kind", "transcript"),
        ({"kind": "record"}, "kind", "record"),
        ({"crew": {"parent": ""}}, "parent_session_id", None),
        ({"cwd": ""}, "repo_dir", "?"),
        ({"cwd": "/"}, "repo_dir", "?"),
        ({"cwd": "/home/tester/work/rocket\n"}, "repo_dir", "?"),
        ({"cwd": "/home/tester/work/roc\x07ket"}, "repo_dir", "?"),
        ({"started_at": None}, "started_at", NOW - timedelta(minutes=2)),
    ],
)
async def test_each_field_is_read_as_the_contract_means_it(
    changes: Row, field: str, expected: object
) -> None:
    (session,) = sent(await collect(HostRunner(answer(listing(row(**changes))))))
    assert getattr(session, field) == expected


@pytest.mark.anyio
async def test_a_host_with_one_unnamed_account_has_a_default_account() -> None:
    lone = row()
    del lone["account"]
    collection = await collect(
        HostRunner(answer(listing(lone, sources={"claude agents --json": "ok"})))
    )
    assert collection.complete
    assert collection.data.model_dump()["accounts"] == [{"name": "default"}]
    assert sent(collection)[0].account == "default"


# --- repo and branch, from git in the working directory


@pytest.mark.anyio
@pytest.mark.parametrize(
    "remote",
    [
        "https://github.com/acme/rocket.git",
        "https://github.com/acme/rocket",
        "git@github.com:acme/rocket.git",
        "ssh://git@github.com/acme/rocket.git",
    ],
)
async def test_a_checkout_fills_repo_and_branch(tmp_path: Path, remote: str) -> None:
    work = await checkout(tmp_path / "rocket", remote=remote, branch="feat/x")
    inside = work / "docs"
    inside.mkdir()
    rows = [row(cwd=str(work)), row(CHILD, cwd=str(inside))]
    top, nested = sent(await collect(HostRunner(answer(listing(*rows)))))
    assert (top.repo, top.branch, top.repo_dir) == ("acme/rocket", "feat/x", "rocket")
    assert (nested.repo, nested.branch, nested.repo_dir) == ("acme/rocket", "feat/x", "docs")


@pytest.mark.anyio
async def test_a_detached_head_has_a_repo_and_no_branch(tmp_path: Path) -> None:
    work = await checkout(tmp_path / "rocket", remote="git@github.com:acme/rocket.git")
    await detach(work)
    collection = await collect(HostRunner(answer(listing(row(cwd=str(work))))))
    (session,) = sent(collection)
    assert (session.repo, session.branch, collection.complete) == ("acme/rocket", None, True)


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["missing", "not-git", "no-remote", "not-github", "a-file"])
async def test_no_checkout_yields_nulls_not_an_error(tmp_path: Path, case: str) -> None:
    work = tmp_path / case
    if case == "not-git":
        work.mkdir()
    elif case == "no-remote":
        await checkout(work, remote=None)
    elif case == "not-github":
        await checkout(work, remote="https://git.example.com/acme/rocket.git")
    elif case == "a-file":
        work.write_text("not a directory")
    collection = await collect(HostRunner(answer(listing(row(cwd=str(work))))))
    (session,) = sent(collection)
    assert (session.repo, session.branch, session.repo_dir) == (None, None, case)
    assert (collection.complete, collection.errors) == (True, ())


@pytest.mark.anyio
async def test_git_that_cannot_run_yields_nulls_not_an_error(tmp_path: Path) -> None:
    class NoGit(HostRunner):
        async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
            if argv[0] == "git":
                msg = "git could not be started"
                raise CommandError(msg)
            return await super().run(argv, timeout_s=timeout_s)

    (tmp_path / "rocket").mkdir()
    collection = await collect(NoGit(answer(listing(row(cwd=str(tmp_path / "rocket"))))))
    (session,) = sent(collection)
    assert (session.repo, session.branch, collection.complete) == (None, None, True)


@pytest.mark.anyio
async def test_each_directory_is_inspected_once_and_only_for_sessions_that_are_sent(
    tmp_path: Path,
) -> None:
    shared = await checkout(tmp_path / "rocket", remote="https://github.com/acme/rocket")
    old = await checkout(tmp_path / "old", remote="https://github.com/acme/old")
    rows = [
        row(cwd=str(shared)),
        row(CHILD, cwd=str(shared)),
        ended("cccccccc-0000-4000-8000-000000000005", timedelta(days=30), cwd=str(old)),
        row("cccccccc-0000-4000-8000-000000000006", cwd=GONE),
    ]
    runner = HostRunner(answer(listing(*rows)))
    assert len(sent(await collect(runner))) == 3
    # Two read-only git commands for the one directory that exists and is sent; none for the
    # ended session outside the window, none for the directory that is gone.
    assert runner.commands[2:] == [
        git_read(shared, "remote", "get-url", "origin"),
        git_read(shared, "symbolic-ref", "--short", "-q", "HEAD"),
    ]


@pytest.mark.parametrize(
    ("url", "repo"),
    [
        ("https://github.com/acme/rocket.git", "acme/rocket"),
        ("https://github.com/acme/rocket/", "acme/rocket"),
        ("https://GitHub.com/acme/rocket", "acme/rocket"),
        ("https://someone:s3cret@github.com/acme/rocket.git", "acme/rocket"),
        ("git@github.com:acme/rocket.git\n", "acme/rocket"),
        ("ssh://git@github.com/acme/rocket", "acme/rocket"),
        ("git://github.com/acme/rocket.git", "acme/rocket"),
        ("https://github.com/acme/rocket.js", "acme/rocket.js"),
        ("https://github.example.com/acme/rocket", None),
        ("https://example.com/github.com/acme/rocket", None),
        ("https://github.com/acme", None),
        ("https://github.com/acme/rocket/extra", None),
        ("/srv/git/rocket.git", None),
        ("", None),
    ],
)
def test_only_a_github_remote_names_a_repo(url: str, repo: str | None) -> None:
    assert github_repo(url) == repo


@pytest.mark.parametrize(
    ("directory", "name"),
    [
        ("/home/tester/work/rocket", "rocket"),
        ("/home/tester/work/rocket/", "rocket"),
        ("/home/tester/work/.hidden", ".hidden"),
        ("/home/tester/back\\slash", "?"),
        ("/", "?"),
        ("", "?"),
        (None, "?"),
    ],
)
def test_a_directory_is_sent_as_its_name_never_its_path(directory: str | None, name: str) -> None:
    assert directory_name(directory) == name


# --- attach rules (design D6)


def test_the_first_matching_attach_rule_wins_and_no_match_is_null() -> None:
    config = SessionsConfig(
        attach=(
            AttachRule(epic="acme/rocket#1", name="guidance-*"),
            AttachRule(epic="acme/rocket#2", repo="acme/rocket"),
            AttachRule(epic="acme/rocket#3", account="a2"),
            AttachRule(epic="acme/rocket#4", repo="acme/launchpad", branch="survey/*"),
        )
    )

    def attached(
        name: str | None = None,
        repo: str | None = None,
        account: str = "a1",
        branch: str | None = None,
    ) -> str | None:
        return config.attached_to(name=name, repo=repo, account=account, branch=branch)

    assert attached(name="guidance-lead", repo="acme/rocket", account="a2") == "acme/rocket#1"
    assert attached(name="Guidance-lead", repo="acme/rocket") == "acme/rocket#2"
    assert attached(name="other", account="a2") == "acme/rocket#3"
    assert attached(repo="acme/launchpad", branch="survey/fuel") == "acme/rocket#4"
    # Every matcher of a rule must hold, and a matcher on a value the session lacks fails.
    assert attached(repo="acme/launchpad", branch="main") is None
    assert attached(repo="acme/launchpad") is None
    assert attached() is None
    assert SessionsConfig().attached_to(name="x", repo=None, account="a1", branch=None) is None


def test_an_attach_rules_repo_matches_whatever_its_case() -> None:
    """GitHub owner and repo names are case-insensitive; names, branches and accounts are not."""
    config = SessionsConfig(
        attach=(
            AttachRule(epic="acme/rocket#2", repo="Acme/Rocket"),
            AttachRule(epic="acme/rocket#3", account="A2"),
        )
    )
    for repo in ("acme/rocket", "ACME/ROCKET", "Acme/Rocket"):
        attached = config.attached_to(name=None, repo=repo, account="a1", branch=None)
        assert attached == "acme/rocket#2"
    assert config.attached_to(name=None, repo="acme/rockets", account="a2", branch=None) is None


@pytest.mark.anyio
async def test_attach_rules_set_attached_to_on_the_sessions_sent(tmp_path: Path) -> None:
    work = await checkout(tmp_path / "launchpad", remote="git@github.com:acme/launchpad.git")
    config = with_sessions(
        attach=[
            {"epic": "acme/rocket#1", "repo": "acme/launchpad"},
            {"epic": "acme/rocket#7", "name": "guidance-*"},
            {"epic": "acme/rocket#9", "account": "a2"},
        ]
    )
    rows = [
        row(cwd=str(work), started_at=iso(NOW - timedelta(hours=4))),
        row(CHILD, started_at=iso(NOW - timedelta(hours=3))),
        row("cccccccc-0000-4000-8000-000000000005", name="", started_at=iso(NOW)),
    ]
    sessions = sent(await collect(HostRunner(answer(listing(*rows))), config))
    assert [session.attached_to for session in sessions] == [
        "acme/rocket#1",  # both the first and the second rule match: the first wins
        "acme/rocket#7",
        None,
    ]


# --- which sessions are sent (section 4.2)


@pytest.mark.anyio
async def test_live_sessions_are_always_sent_and_ended_ones_for_seven_days() -> None:
    week = timedelta(days=7)
    rows = [
        row("live-old", state="idle", updated_at=iso(NOW - timedelta(days=90))),
        ended("ended-recent", timedelta(days=6)),
        ended("ended-at-the-edge", week - timedelta(seconds=1)),
        ended("ended-too-long-ago", week + timedelta(seconds=2)),
        ended("dead-too-long-ago", timedelta(days=8), state="dead"),
        ended("failed-recent", timedelta(hours=1), state="failed"),
    ]
    collection = await collect(HostRunner(answer(listing(*rows))))
    assert {session.session_id for session in sent(collection)} == {
        "live-old",
        "ended-recent",
        "ended-at-the-edge",
        "failed-recent",
    }
    # Leaving an old session out is the window, not a failed read.
    assert collection.complete


# --- a tool that cannot be read at all sends nothing; a partly read one sends a partial (D3)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("list_answer", "message"),
    [
        (CommandError("ccs could not be started: [Errno 2] /opt/tools/ccs"), "could not be run"),
        (CommandError("ccs did not finish in 120 s"), "could not be run"),
        (answer("", 1, "Traceback: /home/tester/.config/cc"), "no readable answer (exit code 1)"),
        (answer("", 0), "no readable answer (exit code 0)"),
        (answer("not json"), "no readable answer (exit code 0)"),
        (answer('{"sessions": "none"}'), "no readable answer (exit code 0)"),
    ],
)
async def test_a_tool_that_cannot_be_read_at_all_sends_nothing_and_fails_the_run(
    list_answer: CommandResult | Exception, message: str
) -> None:
    """No empty snapshot replaces the last good one: the app keeps it, and it goes stale."""
    runner = HostRunner(list_answer)
    source = build_source(clock=FixedClock(), runner=runner)
    with pytest.raises(SourceError, match=re.escape(message)):
        await source.collect(CONFIG)
    assert runner.commands == [LIST]

    sender = RecordingSender()
    service = CollectorService(
        loader=StaticLoader(),
        sources=(source,),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    report = await service.run()
    assert (report.ok, sender.sent) == (False, [])
    (result,) = report.results
    assert (result.source, result.outcome) == ("sessions", "failed")
    assert message in (result.detail or "")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "sources",
    [
        {"claude agents --json [a1]": "cannot read: /home/tester/.claude"},
        {"claude agents --json [a1]": "cannot read: x", "claude agents --json [a2]": "failed"},
        {"claude agents --json": "cannot read: x", "process table": "ok"},
    ],
)
async def test_every_account_unreadable_and_no_rows_sends_nothing_and_fails_the_run(
    sources: dict[str, str],
) -> None:
    """The tool answered, but with no account's sessions: that is no listing at all (D3)."""
    runner = HostRunner(answer(listing(sources=sources), returncode=2))
    sender = RecordingSender()
    source = build_source(clock=FixedClock(), runner=runner)
    service = CollectorService(
        loader=StaticLoader(),
        sources=(source,),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    report = await service.run()
    assert (report.ok, sender.sent) == (False, [])
    assert "no account's sessions could be read" in (report.results[0].detail or "")
    assert "/" not in (report.results[0].detail or "")
    with pytest.raises(SourceError, match="no account's sessions could be read"):
        await source.collect(CONFIG)


@pytest.mark.anyio
async def test_one_account_unreadable_and_no_rows_still_sends_a_partial() -> None:
    """The other side of the line: one account was read (and is empty), so that is sent."""
    sources = {"claude agents --json [a1]": "cannot read: x", "claude agents --json [a2]": "ok"}
    runner = HostRunner(answer(listing(sources=sources), returncode=2))
    sender = RecordingSender()
    service = CollectorService(
        loader=StaticLoader(),
        sources=(build_source(clock=FixedClock(), runner=runner),),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    assert (await service.run()).ok
    ((_, snapshot),) = sender.sent
    assert snapshot.complete is False
    assert [error.model_dump() for error in snapshot.errors] == [
        {"target": "a1", "message": "claude agents --json could not be read"}
    ]
    assert snapshot.data.model_dump() == {
        "accounts": [{"name": "a1"}, {"name": "a2"}],
        "sessions": [],
        "state_unknown": 0,
    }


@pytest.mark.anyio
async def test_a_hostile_source_key_never_becomes_a_message_a_target_or_an_account() -> None:
    """Source keys are tool output (D8): only known labels and safe account names are sent."""
    sources = {
        "claude agents --json [a1]": "ok",
        "/home/tester/secret-project/state.json": "cannot read: x",
        "tmux:private-server-name": "cannot read: x",
        "transcripts [/home/tester/.claude-private]": "cannot read: x",
        "subagents [name with spaces and a prompt]": "cannot read: x",
        "/home/tester/odd [a1]": "cannot read: x",
        "transcripts [a3]": "cannot read: x",
    }
    collection = await collect(HostRunner(answer(listing(row(), sources=sources), returncode=2)))
    body = collection.model_dump_json()
    for leaked in ("/home", "tester", "secret-project", "private", "prompt", "odd"):
        assert leaked not in body
    assert sorted((error.target, error.message) for error in collection.errors) == [
        ("a1", "a source could not be read"),
        ("a3", "transcripts could not be read"),
        ("ccs", "a source could not be read"),
        ("ccs", "a tmux server could not be read"),
        ("ccs", "subagents could not be read"),
        ("ccs", "transcripts could not be read"),
    ]
    # a3 is a safe name the tool's sources give; the unsafe ones are no account at all.
    assert collection.data.model_dump()["accounts"] == [{"name": "a1"}, {"name": "a3"}]


@pytest.mark.anyio
async def test_an_unsafe_account_on_an_unreadable_row_is_not_named() -> None:
    rows = [row(), row("bad", account="/home/tester/.claude-x", kind="hologram")]
    collection = await collect(HostRunner(answer(listing(*rows))))
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "ccs", "message": "1 session(s) could not be read and were left out"}
    ]
    assert "/home" not in collection.model_dump_json()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "account",
    [
        "/home/tester/.claude-x",
        "../a1",
        "~/.claude-x",
        "a1/sub",
        "C:\\claude",
        "an account with spaces",
        "tok_" + "x" * 80,
        "a9\n",
        ".hidden",
        7,
    ],
)
async def test_an_account_that_is_not_a_plain_name_makes_its_row_unreadable(
    account: object,
) -> None:
    """A path-like or token-like account is never sent: not on the session, not as an account."""
    rows = [row(), row("bad", account=account)]
    collection = await collect(HostRunner(answer(listing(*rows))))
    assert [session.session_id for session in sent(collection)] == [LEAD]
    assert collection.data.model_dump()["accounts"] == [{"name": "a1"}]
    assert collection.complete is False
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "ccs", "message": "1 session(s) could not be read and were left out"}
    ]
    if isinstance(account, str):
        assert account.strip() not in collection.model_dump_json()


@pytest.mark.anyio
@pytest.mark.parametrize("account", ["a1", "work.2", "A_b-c", "x" * 64])
async def test_a_plain_account_name_is_sent(account: str) -> None:
    collection = await collect(HostRunner(answer(listing(row(account=account)))))
    assert [session.account for session in sent(collection)] == [account]
    assert collection.complete is True


@pytest.mark.anyio
@pytest.mark.parametrize("account", [None, ""])
async def test_a_row_with_no_account_is_the_default_accounts(account: str | None) -> None:
    collection = await collect(HostRunner(answer(listing(row(account=account)))))
    assert [session.account for session in sent(collection)] == ["default"]
    assert collection.complete is True


A_PATH = "/home/tester/work/rocket"
A_LINE = "please rewrite the guidance loop and tell nobody " * 6
NOT_PLAIN = [A_PATH, A_LINE, "../s1", "~/s1", "C:\\s1", "a session", "x" * 65, "s1\n", ".s1"]


@pytest.mark.anyio
@pytest.mark.parametrize("session_id", [*NOT_PLAIN, "", 7])
async def test_a_session_id_that_is_not_a_plain_name_makes_its_row_unreadable(
    session_id: object,
) -> None:
    """The app would refuse it, so it is not sent: the row is left out and counted."""
    rows = [row(), {**row(), "session_id": session_id}]
    collection = await collect(HostRunner(answer(listing(*rows))))
    assert [session.session_id for session in sent(collection)] == [LEAD]
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "a1", "message": "1 session(s) could not be read and were left out"}
    ]
    if isinstance(session_id, str) and session_id:
        assert session_id.strip() not in collection.model_dump_json()


@pytest.mark.anyio
@pytest.mark.parametrize("parent", NOT_PLAIN)
async def test_a_crew_parent_that_is_not_a_plain_name_makes_its_row_unreadable(
    parent: str,
) -> None:
    """Its lineage is not known, and a session is never shown as a root by guess."""
    rows = [row(), row(CHILD, crew={"parent": parent, "depth": 1})]
    collection = await collect(HostRunner(answer(listing(*rows))))
    assert [session.session_id for session in sent(collection)] == [LEAD]
    assert collection.complete is False
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "a1", "message": "1 session(s) could not be read and were left out"}
    ]
    assert parent.strip() not in collection.model_dump_json()


@pytest.mark.anyio
@pytest.mark.parametrize("crew", [None, {}, {"parent": None}, {"parent": ""}])
async def test_a_row_with_no_crew_parent_is_a_root(crew: object) -> None:
    collection = await collect(HostRunner(answer(listing(row(crew=crew)))))
    assert [session.parent_session_id for session in sent(collection)] == [None]
    assert collection.complete is True


@pytest.mark.anyio
@pytest.mark.parametrize(
    "name",
    [A_PATH, A_LINE, "work/rocket", "~/rocket", "C:\\rocket", "x" * 81, "two\nlines", "a\x00b"],
)
async def test_a_name_that_is_a_path_or_a_long_line_is_not_sent_and_its_session_is(
    name: str,
) -> None:
    """D17: the session is sent unnamed, the snapshot stays complete, and the host's log counts."""
    rows = [row(), row(CHILD, name=name)]
    with structlog.testing.capture_logs() as logs:
        collection = await collect(HostRunner(answer(listing(*rows))))
    assert [(session.session_id, session.name) for session in sent(collection)] == [
        (LEAD, "guidance-lead"),
        (CHILD, None),
    ]
    assert (collection.complete, collection.errors) == (True, ())
    assert [log["count"] for log in logs if log["event"] == "session_names_not_sent"] == [1]
    assert name not in collection.model_dump_json()
    assert json.dumps(name)[1:-1] not in collection.model_dump_json()


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["guidance-lead.2", "s30", "fix the fuel gauge", "x" * 80])
async def test_an_ordinary_name_is_sent_and_nothing_is_logged(name: str) -> None:
    with structlog.testing.capture_logs() as logs:
        collection = await collect(HostRunner(answer(listing(row(name=name)))))
    assert [session.name for session in sent(collection)] == [name]
    assert [log for log in logs if log["event"] == "session_names_not_sent"] == []


@pytest.mark.anyio
async def test_an_attach_rule_still_sees_the_name_that_is_not_sent() -> None:
    """The rules are the host's (D6): only their result travels."""
    config = with_sessions(attach=[{"epic": "acme/rocket#1", "name": "work/*"}])
    collection = await collect(HostRunner(answer(listing(row(name="work/rocket")))), config)
    assert [(session.name, session.attached_to) for session in sent(collection)] == [
        (None, "acme/rocket#1")
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "printed",
    [A_PATH, A_LINE, "~/work/rocket", "C:\\work", "x" * 256, "two\nlines", "a branch", ""],
)
async def test_what_git_prints_that_is_no_branch_is_not_sent(tmp_path: Path, printed: str) -> None:
    """Whatever stands in for git: a path or a line of text is never sent as the branch."""

    class OddGit(HostRunner):
        async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
            if argv[0] == "git" and "symbolic-ref" in argv:
                return answer(f"{printed}\n")
            return await super().run(argv, timeout_s=timeout_s)

    work = await checkout(tmp_path / "rocket", remote="git@github.com:acme/rocket.git")
    collection = await collect(OddGit(answer(listing(row(cwd=str(work))))))
    (session,) = sent(collection)
    assert (session.repo, session.branch, collection.complete) == ("acme/rocket", None, True)
    assert printed == "" or printed not in collection.model_dump_json()


@pytest.mark.anyio
@pytest.mark.parametrize("printed", ["x" * 256, "feat/a\u0085b", "feat/a\u2028b", A_PATH])
async def test_sessions_whose_branch_is_not_sent_are_counted_in_the_hosts_log(
    tmp_path: Path, printed: str
) -> None:
    """D17: git accepts the first three (the cap and these characters are the contract's own)."""

    class OddGit(HostRunner):
        async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
            if argv[0] == "git" and "symbolic-ref" in argv and str(odd) in argv:
                return answer(f"{printed}\n")
            return await super().run(argv, timeout_s=timeout_s)

    remote = "git@github.com:acme/rocket.git"
    odd = await checkout(tmp_path / "odd", remote=remote)
    fine = await checkout(tmp_path / "fine", remote=remote, branch="feat/x")
    detached = await checkout(tmp_path / "detached", remote=remote)
    await detach(detached)
    rows = [
        row(cwd=str(odd)),
        row(CHILD, cwd=str(odd)),
        row("cccccccc-0000-4000-8000-000000000003", cwd=str(fine)),
        row("cccccccc-0000-4000-8000-000000000004", cwd=str(detached)),
        row("cccccccc-0000-4000-8000-000000000005"),
    ]
    with structlog.testing.capture_logs() as logs:
        collection = await collect(OddGit(answer(listing(*rows))))
    assert sorted(str(session.branch) for session in sent(collection)) == [
        *["None"] * 4,
        "feat/x",
    ]
    assert (collection.complete, collection.errors) == (True, ())
    assert [log["count"] for log in logs if log["event"] == "session_branches_not_sent"] == [2]
    assert printed not in collection.model_dump_json()


@pytest.mark.anyio
async def test_no_branch_refused_logs_nothing(tmp_path: Path) -> None:
    """A detached head and a directory that is gone have no branch: that is not a refusal."""
    work = await checkout(tmp_path / "rocket", remote="git@github.com:acme/rocket.git")
    await detach(work)
    with structlog.testing.capture_logs() as logs:
        await collect(HostRunner(answer(listing(row(cwd=str(work)), row(CHILD)))))
    assert [log for log in logs if log["event"] == "session_branches_not_sent"] == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    "branch", ["feat/guidance-loop", "release/v1.2.3", "30-fix-the-thing", "bot/a_b/c-1.3.0"]
)
async def test_an_ordinary_branch_is_sent(tmp_path: Path, branch: str) -> None:
    work = await checkout(
        tmp_path / "rocket", remote="git@github.com:acme/rocket.git", branch=branch
    )
    (session,) = sent(await collect(HostRunner(answer(listing(row(cwd=str(work)))))))
    assert session.branch == branch


@pytest.mark.anyio
async def test_a_session_in_an_unknown_state_is_set_aside_and_the_snapshot_stays_complete() -> None:
    """D16: it is not sent, not guessed at, and does not keep the snapshot partial."""
    rows = [
        row(),
        row("no-evidence", state="unknown"),
        row("no-evidence-2", account="/home/tester/.claude-x", state="unknown", kind="hologram"),
    ]
    with structlog.testing.capture_logs() as logs:
        collection = await collect(HostRunner(answer(listing(*rows))))
    assert [session.session_id for session in sent(collection)] == [LEAD]
    assert collection.complete is True
    assert collection.errors == ()
    assert collection.data.model_dump()["accounts"] == [{"name": "a1"}]
    # Counted in the snapshot, where the owner sees it (the sessions view), and in the host's log.
    assert collection.data.model_dump()["state_unknown"] == 2
    assert [
        log["count"] for log in logs if log["event"] == "sessions_in_unknown_state_set_aside"
    ] == [2]
    assert "/home" not in collection.model_dump_json()


@pytest.mark.anyio
async def test_only_sessions_in_an_unknown_state_is_an_empty_complete_snapshot() -> None:
    collection = await collect(HostRunner(answer(listing(row(state="unknown")))))
    assert sent(collection) == []
    assert collection.complete is True
    assert collection.data.model_dump()["state_unknown"] == 1


@pytest.mark.anyio
async def test_with_no_session_in_an_unknown_state_the_count_is_sent_as_zero() -> None:
    """The key is always sent: ingest refuses a sessions snapshot without it."""
    collection = await collect(HostRunner(answer(listing(row()))))
    assert collection.data.model_dump()["state_unknown"] == 0
    assert "state_unknown" in collection.data.model_fields_set


@pytest.mark.anyio
async def test_more_sessions_in_an_unknown_state_than_the_contract_counts_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refused on purpose, in fixed words: not a crash on the model, and not a smaller number.

    The bound is lowered for the test (a listing of a million rows proves nothing more); at the
    bound the count is sent, and one over it nothing is.
    """
    monkeypatch.setattr(sessions_adapter, "MAX_SESSION_COUNT", 2)
    rows = [row(), *(row(f"no-evidence-{n}", state="unknown") for n in range(3))]
    at_the_bound = await collect(HostRunner(answer(listing(*rows[:3]))))
    assert at_the_bound.data.model_dump()["state_unknown"] == 2
    with pytest.raises(SourceError) as raised:
        await collect(HostRunner(answer(listing(*rows))))
    assert str(raised.value) == (
        "ccs lists more than 2 sessions in a state it does not know: "
        "the contract counts no further, so nothing is sent"
    )


@pytest.mark.anyio
async def test_more_open_approvals_than_the_contract_counts_leaves_that_session_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other count the collector sends: over the bound, its session is left out and the
    snapshot is partial, as for any session the contract refuses.

    The tool's answer is stood in for by its count (a million approvals prove nothing more).
    """
    over = {LEAD: MAX_SESSION_COUNT + 1, CHILD: MAX_SESSION_COUNT}
    monkeypatch.setattr(sessions_adapter, "parse_pending", lambda _stdout: over)
    collection = await collect(HostRunner(answer(listing(row(), row(CHILD)))))
    assert [session.session_id for session in sent(collection)] == [CHILD]
    assert collection.complete is False
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "a1", "message": "a session the contract does not allow was left out"}
    ]


@pytest.mark.anyio
async def test_a_session_in_an_unknown_state_is_counted_however_old_it_is() -> None:
    """The 7-day window is for ended sessions, and nothing says this one ended (D16)."""
    long_ago = iso(NOW - timedelta(days=400))
    old = row("no-evidence", state="unknown", started_at=long_ago, updated_at=long_ago)
    collection = await collect(HostRunner(answer(listing(row(), old, row("x", state=None)))))
    assert collection.data.model_dump()["state_unknown"] == 1
    # A row with no state at all is not one of them: it is unreadable, and the snapshot partial.
    assert collection.complete is False


@pytest.mark.anyio
@pytest.mark.parametrize("field", ["started_at", "updated_at", "last_agent_at", "last_user_at"])
@pytest.mark.parametrize("moment", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"])
async def test_a_timestamp_that_cannot_be_utc_costs_its_row_not_the_run(
    field: str, moment: str
) -> None:
    rows = [row(), row("extreme", **{field: moment}), ended(CHILD, timedelta(hours=1))]
    collection = await collect(HostRunner(answer(listing(*rows))))
    assert {session.session_id for session in sent(collection)} == {LEAD, CHILD}
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "a1", "message": "1 session(s) could not be read and were left out"}
    ]


@pytest.mark.anyio
async def test_an_account_that_cannot_be_read_is_named_and_the_rest_is_sent() -> None:
    sources = {
        "claude agents --json [a1]": "ok",
        "claude agents --json [a2]": "cannot read: /home/tester/.claude-a2: permission denied",
        "transcripts [a1]": "not present",
        "process table": "ok",
    }
    collection = await collect(HostRunner(answer(listing(row(), sources=sources), returncode=2)))
    assert collection.complete is False
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "a2", "message": "claude agents --json could not be read"}
    ]
    assert collection.data.model_dump()["accounts"] == [{"name": "a1"}, {"name": "a2"}]
    assert [session.session_id for session in sent(collection)] == [LEAD]


@pytest.mark.anyio
async def test_a_host_wide_source_that_cannot_be_read_is_the_tools_error() -> None:
    sources = {"claude agents --json [a1]": "ok", "process table": "cannot read: ps failed"}
    collection = await collect(HostRunner(answer(listing(row(), sources=sources), returncode=2)))
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "ccs", "message": "process table could not be read"}
    ]


@pytest.mark.anyio
async def test_a_failed_exit_with_no_reason_given_is_still_partial() -> None:
    collection = await collect(HostRunner(answer(listing(row()), returncode=3)))
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "ccs", "message": "ccs list exited with code 3"}
    ]
    assert len(sent(collection)) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "pending_answer",
    [
        CommandError("ccs did not finish in 30 s"),
        answer("", 1, "cannot read crew escalations"),
        answer("{}"),
        answer('[{"id": "p1"}]'),
    ],
)
async def test_approvals_that_cannot_be_read_are_null_not_zero(
    pending_answer: CommandResult | Exception,
) -> None:
    collection = await collect(HostRunner(answer(listing(row())), pending_answer))
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "ccs", "message": "crew approvals could not be read"}
    ]
    assert collection.complete is False
    assert [session.pending_approvals for session in sent(collection)] == [None]


@pytest.mark.anyio
async def test_rows_that_cannot_be_read_are_left_out_and_counted() -> None:
    rows: list[Row] = [
        row(),
        row("new-state", state="hibernating"),
        row("new-kind", kind="hologram"),
        row("other-account", account="a2", started_at="yesterday"),
        row("no-dates", account="a2", started_at=None, updated_at=None),
        {"name": PROMPT},
    ]
    collection = await collect(HostRunner(answer(listing(*rows))))
    assert [session.session_id for session in sent(collection)] == [LEAD]
    assert collection.complete is False
    assert sorted((error.target, error.message) for error in collection.errors) == [
        ("a1", "2 session(s) could not be read and were left out"),
        ("a2", "1 session(s) could not be read and were left out"),
        ("a2", "a session with no start time was left out"),
        ("ccs", "1 session(s) could not be read and were left out"),
    ]
    assert PROMPT not in collection.model_dump_json()


@pytest.mark.anyio
async def test_a_session_the_contract_refuses_is_left_out_not_fatal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The last guard: whatever the source builds wrongly costs one session, never the run."""

    def a_path(directory: str | None) -> str:
        return "a/path" if directory == "/refused" else "fine"

    monkeypatch.setattr(sessions_adapter, "directory_name", a_path)
    rows = [row(), row(CHILD, cwd="/refused")]
    collection = await collect(HostRunner(answer(listing(*rows))))
    assert [session.session_id for session in sent(collection)] == [LEAD]
    assert [error.model_dump() for error in collection.errors] == [
        {"target": "a1", "message": "a session the contract does not allow was left out"}
    ]


@pytest.mark.anyio
async def test_no_sessions_is_a_complete_empty_snapshot_and_asks_for_nothing_more() -> None:
    runner = HostRunner(answer(listing()))
    collection = await collect(runner)
    assert (collection.complete, sent(collection)) == (True, [])
    assert runner.commands == [LIST]


# --- only metadata leaves the host (design D8)


@pytest.mark.anyio
async def test_only_allowlisted_fields_are_sent_never_prompt_text_or_a_host_path(
    tmp_path: Path,
) -> None:
    work = await checkout(
        tmp_path / "rocket", remote="https://someone:s3cret@github.com/acme/rocket.git"
    )
    extras: Row = {
        "last": PROMPT,
        "escalation": REQUEST,
        "transcript": [{"role": "user", "text": PROMPT}],
        "reply": f"done: {PROMPT}",
        "summary": PROMPT,
        "transcript_path": "/home/tester/.claude/projects/rocket/log.jsonl",
        "crew": {"parent": CHILD, "parent_name": "secret-parent-name", "task": PROMPT},
    }
    rows = [row(cwd=str(work), **extras), ended(CHILD, timedelta(hours=1), **extras)]
    pending = [{"id": "p1", "session": LEAD, "status": "open", "request": REQUEST, "name": "x"}]
    sources = {"claude agents --json [a1]": "cannot read: /home/tester/.claude/agents"}
    runner = HostRunner(answer(listing(*rows, sources=sources), 2), answer(json.dumps(pending)))
    sender = RecordingSender()
    service = CollectorService(
        loader=StaticLoader(),
        sources=(build_source(clock=FixedClock(), runner=runner),),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )

    assert (await service.run()).ok
    ((_, snapshot),) = sender.sent
    body = snapshot.model_dump_json()
    document = json.loads(body)

    for secret in (PROMPT, REQUEST, "launch the rocket", "secret-parent-name", "s3cret", "someone"):
        assert secret not in body
    for path in (str(tmp_path), str(work), GONE, "/home/tester", ".jsonl"):
        assert path not in body
    sessions = document["data"]["sessions"]
    for session in sessions:
        assert set(session) == set(SessionRecord.model_fields)
    assert [(s["repo"], s["repo_dir"], s["pending_approvals"]) for s in sessions] == [
        ("acme/rocket", "rocket", 1),
        (None, "gone", 0),
    ]
    assert document["errors"] == [
        {"target": "a1", "message": "claude agents --json could not be read"}
    ]


@pytest.mark.anyio
async def test_the_configured_command_is_the_one_run() -> None:
    runner = HostRunner(answer(listing(row())))
    collection = await collect(runner, with_sessions(command="/opt/tools/ccs"))
    assert runner.commands == [
        ("/opt/tools/ccs", "list", "--json", "--all"),
        ("/opt/tools/ccs", "crew", "pending", "--json"),
    ]
    assert collection.complete


@pytest.mark.anyio
async def test_only_read_only_commands_are_run(tmp_path: Path) -> None:
    """Two listings of the tool and two reads of git: nothing that changes a session."""
    work = await checkout(tmp_path / "rocket", remote="https://github.com/acme/rocket")
    runner = HostRunner(answer(listing(row(cwd=str(work)))))
    await collect(runner)
    assert runner.commands == [
        LIST,
        PENDING,
        git_read(work, "remote", "get-url", "origin"),
        git_read(work, "symbolic-ref", "--short", "-q", "HEAD"),
    ]


@pytest.mark.anyio
async def test_git_runs_with_config_that_executes_nothing_from_the_directory(
    tmp_path: Path,
) -> None:
    """A session's directory is untrusted: its repo config must not get to run a program."""
    work = await checkout(tmp_path / "rocket", remote="https://github.com/acme/rocket")
    await git(work, "config", "core.fsmonitor", "/bin/false")
    await git(work, "config", "core.hooksPath", str(tmp_path / "hooks"))
    runner = HostRunner(answer(listing(row(cwd=str(work)))))
    (session,) = sent(await collect(runner))
    assert (session.repo, session.branch) == ("acme/rocket", "main")
    git_commands = [command for command in runner.commands if command[0] == "git"]
    assert len(git_commands) == 2
    for command in git_commands:
        assert command[:7] == (
            "git",
            "-C",
            str(work),
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
        )
        # Only subcommands that read refs and config, never the index or the work tree.
        assert command[7] in {"remote", "symbolic-ref"}


# --- sent to the app with the shared loader and sender


@pytest.mark.anyio
async def test_the_real_app_stores_what_the_source_collects(
    tmp_path: Path, client: TestClient
) -> None:
    """Source, service and sender against the app's own ingest route: it lists what was sent."""
    file = tmp_path / "collector.toml"
    file.write_text(
        'app_url = "http://testserver"\n'
        '[[sessions.attach]]\nepic = "acme/rocket#1"\nname = "guidance-*"\n'
    )
    rows = [row(), ended(CHILD, timedelta(days=1), account="a2")]
    runner = HostRunner(answer(listing(*rows)), CommandError("ccs did not finish in 30 s"))
    service = CollectorService(
        loader=TomlConfigLoader(file),
        sources=(build_source(clock=FixedClock(), runner=runner),),
        sender=HttpSnapshotSender(transport=httpx2.ASGITransport(app=create_app())),
        clock=FixedClock(),
        collector=COLLECTOR,
    )

    report = await service.run()

    assert [(result.source, result.outcome) for result in report.results] == [("sessions", "sent")]
    listed = client.get("/api/snapshots").json()["sources"][1]
    assert (listed["source"], listed["state"], listed["complete"]) == (
        "sessions",
        "reported",
        False,
    )
    assert listed["collected_at"] == stamp(NOW)
    assert listed["counts"] == {"accounts": 2, "sessions": 2}
    assert listed["errors"] == [{"target": "ccs", "message": "crew approvals could not be read"}]


@pytest.mark.anyio
async def test_a_refused_snapshot_fails_the_run() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(422, json={"detail": "no"})

    service = CollectorService(
        loader=StaticLoader(),
        sources=(build_source(clock=FixedClock(), runner=HostRunner(answer(listing(row())))),),
        sender=HttpSnapshotSender(transport=httpx2.MockTransport(refuse)),
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    report = await service.run()
    assert not report.ok
    assert "HTTP 422" in (report.results[0].detail or "")


# --- the [sessions] section of the config file


def test_the_committed_example_has_a_valid_sessions_section() -> None:
    config = TomlConfigLoader(EXAMPLE_CONFIG, app_url=LOCAL_RUN).load()
    nothing = {"name": None, "repo": None, "account": None, "branch": None}
    assert config.sessions.model_dump(mode="json") == {
        "command": "ccs",
        "interval_s": 60,
        "attach": [
            {**nothing, "epic": "acme/rocket#1", "repo": "acme/launchpad", "branch": "survey/*"},
            {**nothing, "epic": "acme/rocket#1", "name": "guidance-*"},
            {**nothing, "epic": "acme/rocket#4", "account": "a2"},
        ],
    }


def test_the_sessions_section_is_optional(tmp_path: Path) -> None:
    file = tmp_path / "collector.toml"
    file.write_text(MINIMAL_CONFIG)
    sessions = TomlConfigLoader(file).load().sessions
    assert sessions == SessionsConfig(command="ccs", interval_s=60, attach=())


@pytest.mark.parametrize(
    ("section", "problem"),
    [
        ('[[sessions.attach]]\nepic = "acme/rocket"\nname = "x"', "sessions.attach.0.epic"),
        ('[[sessions.attach]]\nepic = "acme/rocket#1"', "at least one of name, repo, account"),
        ('[[sessions.attach]]\nepic = "acme/rocket#1"\nrepo = "rocket"', "sessions.attach.0.repo"),
        ('[[sessions.attach]]\nepic = "acme/rocket#1"\nname = ""', "sessions.attach.0.name"),
        ('[sessions]\ncommand = ""', "sessions.command"),
        ("[sessions]\nunknown = 1", "sessions.unknown: Extra inputs are not permitted"),
        ("[sessions]\ninterval_s = 0", "sessions.interval_s: "),
    ],
)
def test_an_invalid_sessions_section_is_a_clear_error(
    tmp_path: Path, section: str, problem: str
) -> None:
    file = tmp_path / "collector.toml"
    file.write_text(MINIMAL_CONFIG + section)
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    assert problem in str(raised.value)


def test_an_attach_rule_needs_a_matcher() -> None:
    assert AttachRule(epic="acme/rocket#1", account="a1").repo is None
    with pytest.raises(ValidationError, match="at least one of name, repo, account or branch"):
        AttachRule(epic="acme/rocket#1")
