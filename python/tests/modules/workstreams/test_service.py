"""The scaffolded service: real freshness, empty payloads, and loud about an unreadable store."""

from datetime import UTC, datetime, timedelta

import pytest

from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotUnreadableError,
)
from app_mission_control.modules.workstreams.application.service import (
    WorkstreamsService,
)
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamNotFoundError,
)
from tests.conftest import FixedClock, example
from tests.modules.workstreams.conftest import EXAMPLE_NOW
from tests.modules.workstreams.fakes import FakeSnapshots, stored

NEVER = {"github": None, "sessions": None}


@pytest.mark.anyio
async def test_a_source_that_never_reported_is_null(service: WorkstreamsService) -> None:
    assert (await service.freshness()).model_dump() == NEVER


@pytest.mark.anyio
async def test_freshness_is_what_the_examples_say_at_their_time(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {
        "github": stored("snapshot-github"),
        "sessions": stored("snapshot-sessions"),
    }
    freshness = (await service.freshness()).model_dump(mode="json")
    assert freshness == example("read-overview")["freshness"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("after", "age_s", "stale"),
    [
        (timedelta(0), 0, False),
        (timedelta(seconds=-5), 0, False),  # the collector's clock is ahead: never negative
        (timedelta(minutes=15), 900, False),
        (timedelta(minutes=15, seconds=1), 901, True),
        (timedelta(days=2), 172800, True),
    ],
)
async def test_a_source_is_stale_past_the_limit(
    snapshots: FakeSnapshots, after: timedelta, age_s: int, stale: bool
) -> None:
    snapshots.stored = {"github": stored("snapshot-github")}
    collected_at = datetime(2026, 1, 1, 12, tzinfo=UTC)
    service = WorkstreamsService(snapshots=snapshots, clock=FixedClock(collected_at + after))
    github = (await service.freshness()).github
    assert github is not None
    assert (github.age_s, github.stale) == (age_s, stale)


@pytest.mark.anyio
async def test_the_limit_is_configurable(snapshots: FakeSnapshots) -> None:
    snapshots.stored = {"github": stored("snapshot-github")}
    service = WorkstreamsService(
        snapshots=snapshots, clock=FixedClock(EXAMPLE_NOW), stale_after_s=59
    )
    github = (await service.freshness()).github
    assert github is not None
    assert github.stale is True


@pytest.mark.anyio
async def test_every_query_answers_empty_data_beside_the_freshness(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {"sessions": stored("snapshot-sessions")}
    freshness = await service.freshness()
    assert freshness.github is None
    assert freshness.sessions is not None

    overview = await service.overview()
    assert overview.freshness == freshness
    assert set(overview.counts.model_dump().values()) == {0}
    assert (overview.attention, overview.workstreams, overview.unattached) == ([], [], [])
    assert (await service.sessions()).model_dump() == {
        "freshness": freshness.model_dump(),
        "teams": [],
    }
    assert (await service.milestones()).milestones == []
    assert (await service.pulls()).pulls == []


@pytest.mark.anyio
async def test_nothing_is_a_workstream_yet(service: WorkstreamsService) -> None:
    with pytest.raises(
        WorkstreamNotFoundError, match="acme/rocket#1 is not a workstream"
    ) as raised:
        await service.get("acme/rocket#1")
    assert raised.value.ref == "acme/rocket#1"


@pytest.mark.anyio
async def test_an_unreadable_snapshot_fails_every_query(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.unreadable = {"sessions"}
    for query in (service.overview, service.sessions, service.milestones, service.pulls):
        with pytest.raises(SnapshotUnreadableError):
            await query()
    with pytest.raises(SnapshotUnreadableError):
        await service.get("acme/rocket#1")
