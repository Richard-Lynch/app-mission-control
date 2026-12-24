"""The use cases over fakes: what is sent, what is skipped, and what fails loudly.

Every source here is a fake: what a real source does is tested in its own file
(``test_github.py``, ``test_sessions.py``), which that source's stream owns.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app_mission_control.modules.collector.adapters.sessions import (
    build_source as build_sessions_source,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
    CommandResult,
    Skipped,
    Usage,
)
from app_mission_control.modules.collector.ports.outbound import (
    AppUnreachableError,
    ConfigError,
    SnapshotRejectedError,
    SourceError,
)
from app_mission_control.modules.snapshots.ports.models import (
    SnapshotError,
)
from tests.conftest import FixedClock, example
from tests.modules.collector.conftest import COLLECTOR
from tests.modules.collector.fakes import (
    CONFIG,
    SKIP_REASON,
    FakeSource,
    RecordingSender,
    StaticLoader,
    github_data,
    sessions_data,
    skipped,
)

APP = "http://127.0.0.1:8000/"


def outcomes(report) -> list[tuple[str, str, str | None]]:
    return [(result.source, result.outcome, result.detail) for result in report.results]


@pytest.mark.anyio
async def test_config_is_the_loaders(service: CollectorService, loader: StaticLoader) -> None:
    assert await service.config(Path("x.toml")) == CONFIG
    assert loader.paths == [Path("x.toml")]


@pytest.mark.anyio
async def test_each_source_is_collected_and_its_snapshot_sent(
    service: CollectorService, sender: RecordingSender, github: FakeSource
) -> None:
    report = await service.run()
    assert outcomes(report) == [("github", "sent", None), ("sessions", "sent", None)]
    assert report.ok
    assert github.configs == [CONFIG]
    assert [(url, snapshot.source) for url, snapshot in sender.sent] == [
        (APP, "github"),
        (APP, "sessions"),
    ]


@pytest.mark.anyio
async def test_the_envelope_is_built_around_what_the_source_gathered(
    sender: RecordingSender, loader: StaticLoader
) -> None:
    errors = (SnapshotError(target="a2", message="crew approvals could not be read"),)
    source = FakeSource("sessions", Collection(data=sessions_data(), complete=False, errors=errors))
    clock = FixedClock(datetime(2026, 1, 1, 12, 0, 30, 999999, tzinfo=UTC))
    service = CollectorService(
        loader=loader, sources=(source,), sender=sender, clock=clock, collector=COLLECTOR
    )
    await service.run()
    ((_, snapshot),) = sender.sent
    # exactly the committed example: schema 1, to the second, partial with its errors
    assert snapshot.model_dump(mode="json") == example("snapshot-sessions")


@pytest.mark.anyio
async def test_only_the_chosen_sources_run(
    service: CollectorService, sender: RecordingSender, github: FakeSource
) -> None:
    report = await service.run(Path("x.toml"), ["sessions"])
    assert outcomes(report) == [("sessions", "sent", None)]
    assert github.configs == []
    assert len(sender.sent) == 1


@pytest.mark.anyio
async def test_a_source_that_skips_the_cycle_sends_nothing(
    service: CollectorService, sender: RecordingSender, github: FakeSource
) -> None:
    github.result = skipped()  # D14: the rate limit is low
    with capture_logs() as logs:
        report = await service.run()
    # The source's own words, in the report and in the log.
    assert outcomes(report) == [("github", "skipped", SKIP_REASON), ("sessions", "sent", None)]
    assert {key: logs[0][key] for key in ("event", "detail")} == {
        "event": "collection_skipped",
        "detail": SKIP_REASON,
    }
    assert report.ok
    assert [snapshot.source for _, snapshot in sender.sent] == ["sessions"]


@pytest.mark.anyio
async def test_a_source_that_fails_does_not_stop_the_others(
    service: CollectorService, sender: RecordingSender, github: FakeSource
) -> None:
    github.result = SourceError("gh is not signed in")
    with capture_logs() as logs:
        report = await service.run()
    assert outcomes(report) == [
        ("github", "failed", "gh is not signed in"),
        ("sessions", "sent", None),
    ]
    assert not report.ok
    assert [snapshot.source for _, snapshot in sender.sent] == ["sessions"]
    assert logs == [
        {
            "event": "collection_failed",
            "source": "github",
            "detail": "gh is not signed in",
            "log_level": "error",
        },
        {"event": "snapshot_sent", "source": "sessions", "complete": True, "log_level": "info"},
    ]


class BrokenRunner:
    """A ``CommandRunner`` that raises what no runner should: not the module's ``CommandError``."""

    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        del timeout_s
        self.commands.append(tuple(argv))
        msg = "/home/tester/work/rocket: embedded null byte"
        raise ValueError(msg)


@pytest.mark.anyio
async def test_a_source_whose_command_runner_raises_is_reported_and_the_next_still_runs(
    loader: StaticLoader, sender: RecordingSender, github: FakeSource
) -> None:
    """The real sessions source over a runner that fails outside the module's own errors."""
    runner = BrokenRunner()
    broken = build_sessions_source(clock=FixedClock(), runner=runner)
    service = CollectorService(
        loader=loader,
        sources=(broken, github),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    with capture_logs() as logs:
        report = await service.run()
    assert runner.commands  # the source did reach its command
    assert outcomes(report) == [
        ("sessions", "failed", "unexpected error: ValueError"),
        ("github", "sent", None),
    ]
    assert not report.ok
    assert [snapshot.source for _, snapshot in sender.sent] == ["github"]
    crashed, stored = logs
    assert (crashed["event"], crashed["source"], crashed["log_level"]) == (
        "collection_crashed",
        "sessions",
        "error",
    )
    # Its type and where it was raised, and nothing else: no message, no traceback.
    assert crashed == {
        "event": "collection_crashed",
        "source": "sessions",
        "log_level": "error",
        "error": "ValueError",
        "where": f"test_service.py:{BrokenRunner.run.__code__.co_firstlineno + 4} in run",
    }
    assert stored["event"] == "snapshot_sent"
    # the error's own text can hold anything: the report carries its type alone
    assert "/home/tester" not in report.model_dump_json()


@pytest.mark.anyio
@pytest.mark.parametrize("failure", [RuntimeError("boom"), KeyError("data"), OSError(5, "I/O")])
async def test_a_source_that_raises_anything_does_not_stop_the_others(
    service: CollectorService, sender: RecordingSender, github: FakeSource, failure: Exception
) -> None:
    github.result = failure
    report = await service.run()
    assert outcomes(report) == [
        ("github", "failed", f"unexpected error: {type(failure).__name__}"),
        ("sessions", "sent", None),
    ]
    assert [snapshot.source for _, snapshot in sender.sent] == ["sessions"]


@pytest.mark.anyio
async def test_a_sender_that_raises_anything_does_not_stop_the_others(
    loader: StaticLoader, github: FakeSource, sessions: FakeSource
) -> None:
    service = CollectorService(
        loader=loader,
        sources=(github, sessions),
        sender=RecordingSender(RuntimeError("boom")),
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    report = await service.run()
    assert outcomes(report) == [
        ("github", "failed", "unexpected error: RuntimeError"),
        ("sessions", "failed", "unexpected error: RuntimeError"),
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure",
    [
        SnapshotRejectedError("github", 422, '{"detail":"no"}'),
        AppUnreachableError("the app at http://127.0.0.1:8000 did not answer"),
    ],
)
async def test_a_snapshot_the_app_did_not_store_is_a_failure(
    loader: StaticLoader, github: FakeSource, failure: Exception
) -> None:
    service = CollectorService(
        loader=loader,
        sources=(github,),
        sender=RecordingSender(failure),
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    report = await service.run()
    assert outcomes(report) == [("github", "failed", str(failure))]
    assert not report.ok


@pytest.mark.anyio
async def test_a_source_that_builds_the_other_sources_data_fails(
    service: CollectorService, sender: RecordingSender, github: FakeSource, sessions: FakeSource
) -> None:
    github.result = Collection(data=sessions_data(), complete=True)
    sessions.result = Collection(data=github_data(), complete=True)
    report = await service.run()
    assert outcomes(report) == [
        ("github", "failed", "the github source built SessionsData"),
        ("sessions", "failed", "the sessions source built GithubData"),
    ]
    assert sender.sent == []


@pytest.mark.anyio
async def test_without_a_config_nothing_is_collected(
    sender: RecordingSender, github: FakeSource
) -> None:
    service = CollectorService(
        loader=StaticLoader(None),
        sources=(github,),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    with pytest.raises(ConfigError, match="not found"):
        await service.run()
    assert (github.configs, sender.sent) == ([], [])


# --- a dry run: everything but the send


class SteppingClock:
    """A ``Clock`` that is ``step`` later each time it is asked."""

    def __init__(self, step: timedelta) -> None:
        self.at = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
        self.step = step

    def now(self) -> datetime:
        self.at += self.step
        return self.at


@pytest.mark.anyio
async def test_a_dry_run_sends_nothing_and_says_what_each_snapshot_would_hold(
    loader: StaticLoader, sender: RecordingSender, sessions: FakeSource
) -> None:
    errors = (SnapshotError(target="acme/rocket", message="open PRs: not found"),)
    usage = Usage(
        queries=13,
        rate_limit_cost=28,
        rate_limit_remaining=4732,
        rate_limit_limit=5000,
        rate_limit_per_hour=112,
    )
    github = FakeSource(
        "github", Collection(data=github_data(), complete=False, errors=errors, usage=usage)
    )
    service = CollectorService(
        loader=loader,
        sources=(github, sessions),
        sender=sender,
        clock=SteppingClock(timedelta(seconds=2)),
        collector=COLLECTOR,
    )
    with capture_logs() as logs:
        report = await service.dry_run(Path("x.toml"))
    assert sender.sent == []
    assert (loader.paths, github.configs) == ([Path("x.toml")], [CONFIG])
    assert report.ok
    first, second = report.model_dump(mode="json")["results"]
    data = github_data()
    assert first == {
        "source": "github",
        "outcome": "collected",
        "detail": None,
        "complete": False,
        "counts": {
            "repos": len(data.repos),
            "milestones": len(data.milestones),
            "issues": len(data.issues),
            "pulls": len(data.pulls),
        },
        "errors": [{"target": "acme/rocket", "message": "open PRs: not found"}],
        "usage": {
            "queries": 13,
            "rate_limit_cost": 28,
            "rate_limit_remaining": 4732,
            "rate_limit_limit": 5000,
            "rate_limit_per_hour": 112,
        },
        "snapshot_bytes": first["snapshot_bytes"],
        # started, then the envelope's stamp, then ended: two steps of the clock apart
        "duration_s": 4.0,
    }
    assert (second["source"], second["complete"], second["usage"]) == ("sessions", True, None)
    held = sessions_data()
    assert second["counts"] == {
        "accounts": len(held.accounts),
        "sessions": len(held.sessions),
    }
    assert [(entry["event"], entry["dry_run"]) for entry in logs] == [
        ("snapshot_not_sent", True),
        ("snapshot_not_sent", True),
    ]


def strings(document: object) -> list[str]:
    """Every string value in a JSON document, at any depth; its keys are not among them."""
    if isinstance(document, str):
        return [document]
    if isinstance(document, dict):
        return [said for value in document.values() for said in strings(value)]
    if isinstance(document, list):
        return [said for value in document for said in strings(value)]
    return []


@pytest.mark.anyio
async def test_a_dry_runs_report_holds_no_text_of_an_item(
    service: CollectorService, github: FakeSource
) -> None:
    """Numbers, and the snapshot's own errors: no title, name, branch or login."""
    report = strings((await service.dry_run()).model_dump(mode="json"))
    snapshot = github_data()
    sessions = sessions_data().sessions
    texts: set[str | None] = set()
    for issue in snapshot.issues:
        texts |= {issue.title, *issue.assignees, *issue.labels}
    for pull in snapshot.pulls:
        texts |= {pull.title, pull.head_ref, pull.author}
    for session in sessions:
        texts |= {session.session_id, session.name, session.branch, session.repo_dir}
    held = sorted(text for text in texts if text is not None)
    # the fixtures do hold each kind: titles, logins, labels, names and branches
    assert any(issue.assignees for issue in snapshot.issues)
    assert any(session.name for session in sessions)
    assert any(session.branch for session in sessions)
    # in no string of the report, as a whole or as a part (a key such as "remaining" aside)
    assert [text for text in held if any(text in said for said in report)] == []
    assert github.configs == [CONFIG]


@pytest.mark.anyio
async def test_a_dry_runs_size_is_that_of_the_snapshot_as_it_would_be_sent(
    loader: StaticLoader, github: FakeSource
) -> None:
    sender = RecordingSender()
    service = CollectorService(
        loader=loader, sources=(github,), sender=sender, clock=FixedClock(), collector=COLLECTOR
    )
    (trial,) = (await service.dry_run()).results
    await service.run()
    ((_, snapshot),) = sender.sent
    assert trial.snapshot_bytes == len(snapshot.model_dump_json().encode())
    assert trial.duration_s == 0


@pytest.mark.anyio
async def test_a_dry_run_reports_a_skipped_and_a_failed_source_and_goes_on(
    service: CollectorService, sender: RecordingSender, github: FakeSource, sessions: FakeSource
) -> None:
    usage = Usage(
        queries=3,
        rate_limit_cost=5,
        rate_limit_remaining=990,
        rate_limit_limit=5000,
        rate_limit_per_hour=0,
    )
    github.result = Skipped(reason=SKIP_REASON, usage=usage)  # D14: stopped at the floor
    sessions.result = SourceError("ccs cannot be run")
    report = await service.dry_run()
    assert [(r.source, r.outcome, r.detail) for r in report.results] == [
        (
            "github",
            "skipped",
            SKIP_REASON,  # a dry run says what would be skipped in a run's own words
        ),
        ("sessions", "failed", "ccs cannot be run"),
    ]
    assert [(r.complete, r.counts, r.usage, r.snapshot_bytes) for r in report.results] == [
        (None, {}, usage, None),  # what the stopped cycle had spent is still told
        (None, {}, None, None),
    ]
    assert not report.ok
    assert sender.sent == []


@pytest.mark.anyio
async def test_a_dry_run_reports_a_source_that_raises_anything_by_its_type_alone(
    service: CollectorService, github: FakeSource
) -> None:
    github.result = RuntimeError("/home/tester/work/rocket")
    with capture_logs() as logs:
        report = await service.dry_run(sources=["github"])
    assert [(r.outcome, r.detail) for r in report.results] == [
        ("failed", "unexpected error: RuntimeError")
    ]
    assert "/home/tester" not in report.model_dump_json()
    assert "/home/tester" not in str(logs)


@pytest.mark.anyio
async def test_a_dry_run_holds_the_snapshot_to_the_contract_as_a_send_does(
    service: CollectorService, github: FakeSource
) -> None:
    github.result = Collection(data=sessions_data(), complete=True)
    report = await service.dry_run(sources=["github"])
    assert [(r.outcome, r.detail) for r in report.results] == [
        ("failed", "the github source built SessionsData")
    ]
