"""The use cases over fakes: what is sent, what is skipped, and what fails loudly."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app_mission_control.modules.collector.adapters.github import (
    GithubSource,
)
from app_mission_control.modules.collector.adapters.sessions import (
    SessionsSource,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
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
    FakeSource,
    RecordingSender,
    StaticLoader,
    github_data,
    sessions_data,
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
    github.result = None  # D14: the rate limit is low
    report = await service.run()
    assert outcomes(report) == [("github", "skipped", None), ("sessions", "sent", None)]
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


@pytest.mark.anyio
@pytest.mark.parametrize("source", [GithubSource(), SessionsSource()])
async def test_a_source_not_yet_implemented_fails_loudly(
    source: GithubSource | SessionsSource, loader: StaticLoader, sender: RecordingSender
) -> None:
    """Until its stream lands, a run must never look as if it collected."""
    with pytest.raises(SourceError, match=f"the {source.name} source is not implemented yet"):
        await source.collect(CONFIG)
    service = CollectorService(
        loader=loader, sources=(source,), sender=sender, clock=FixedClock(), collector=COLLECTOR
    )
    assert not (await service.run()).ok
    assert sender.sent == []
