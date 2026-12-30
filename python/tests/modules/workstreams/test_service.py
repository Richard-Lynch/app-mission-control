"""The service: the committed examples joined exactly, honest about a source it lacks, and loud
about a stored snapshot it cannot read."""

from datetime import UTC, datetime, timedelta

import pytest

from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotUnreadableError,
)
from app_mission_control.modules.snapshots.ports.models import (
    SOURCES,
    SourceName,
    StoredSnapshot,
)
from app_mission_control.modules.workstreams.application.service import (
    WorkstreamsService,
)
from app_mission_control.modules.workstreams.domain.models import (
    Response,
)
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamNotFoundError,
)
from app_mission_control.modules.workstreams.settings import (
    WorkstreamsSettings,
)
from tests.conftest import GITHUB_COUNTS, FixedClock, changed, example
from tests.modules.workstreams.conftest import EXAMPLE_NOW
from tests.modules.workstreams.fakes import RECEIVED, FakeSnapshots, stored

NEVER = {"github": None, "sessions": None, "system": None}
EPIC = "acme/rocket#1"


def both() -> dict[SourceName, StoredSnapshot]:
    return {
        "github": stored("snapshot-github"),
        "sessions": stored("snapshot-sessions"),
        "system": stored("snapshot-system"),
    }


def answered(response: Response) -> dict[str, object]:
    """A response as a client reads it."""
    return response.model_dump(mode="json")


def rules(response: Response) -> list[tuple[str, str]]:
    document = response.model_dump(mode="json")
    return [(item["rule"], item["ref"]) for item in document["attention"]]


# --- the committed examples (contract/examples), whole documents


@pytest.mark.anyio
async def test_the_overview_is_exactly_the_committed_example(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = both()
    assert answered(await service.overview()) == example("read-overview")


@pytest.mark.anyio
async def test_the_workstream_is_exactly_the_committed_example(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = both()
    assert answered(await service.get(EPIC)) == example("read-workstream")


@pytest.mark.anyio
async def test_the_sessions_are_exactly_the_committed_example(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = both()
    assert answered(await service.sessions()) == example("read-sessions")


@pytest.mark.anyio
async def test_the_system_is_exactly_the_committed_example(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = both()
    assert answered(await service.system()) == example("read-system")


@pytest.mark.anyio
async def test_a_mac_that_never_reported_changes_nothing_but_says_so(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    """D21: the source is optional: no alarm, no session's share, and a view that is null."""
    snapshots.stored = {source: s for source, s in both().items() if source != "system"}
    system = await service.system()
    assert (system.system, system.freshness.system) == (None, None)
    overview = answered(await service.overview())
    whole = example("read-overview")
    assert {**overview, "freshness": None} == {**whole, "freshness": None}
    assert all(root.resources is None for root in (await service.sessions()).teams)


@pytest.mark.anyio
async def test_a_stale_measurement_is_still_shown_but_is_no_sessions_share(
    snapshots: FakeSnapshots,
) -> None:
    """A session's CPU is a moment's: an old one is not passed off as what it uses now."""
    snapshots.stored = both()
    late = WorkstreamsService(
        snapshots=snapshots, clock=FixedClock(EXAMPLE_NOW + timedelta(minutes=6))
    )
    system = await late.system()
    assert system.system is not None
    assert system.freshness.system is not None
    assert system.freshness.system.stale
    assert ("stale-source", "source:system") in rules(await late.overview())
    assert all(root.resources is None for root in (await late.sessions()).teams)


@pytest.mark.anyio
async def test_the_milestones_are_exactly_the_committed_example(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = both()
    assert answered(await service.milestones()) == example("read-milestones")


@pytest.mark.anyio
async def test_the_pulls_are_exactly_the_committed_example(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = both()
    assert answered(await service.pulls()) == example("read-pulls")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "ref", ["acme/rocket#3", "acme/launchpad#7", "acme/rocket#5", "acme/rocket#404"]
)
async def test_only_an_epic_is_a_workstream(
    service: WorkstreamsService, snapshots: FakeSnapshots, ref: str
) -> None:
    """Not an issue in a tree, an orphan, a PR, or a ref the snapshot does not hold."""
    snapshots.stored = both()
    with pytest.raises(WorkstreamNotFoundError, match=f"{ref} is not a workstream") as raised:
        await service.get(ref)
    assert raised.value.ref == ref
    # the error says how far it can be trusted: here both sources are there, and GitHub current
    assert raised.value.freshness == (await service.freshness())
    assert raised.value.freshness.github is not None


@pytest.mark.anyio
async def test_not_a_workstream_carries_the_freshness_that_says_github_may_be_why(
    snapshots: FakeSnapshots,
) -> None:
    """The epic is not found for three reasons that are not "it is not one": the error tells."""
    service = WorkstreamsService(snapshots=snapshots, clock=FixedClock(EXAMPLE_NOW))
    with pytest.raises(WorkstreamNotFoundError) as never:
        await service.get(EPIC)
    assert never.value.freshness.model_dump() == NEVER

    partial = changed(example("snapshot-github"), ("complete",), False)
    partial = changed(partial, ("errors",), [{"target": "acme/rocket", "message": "timed out"}])
    partial = changed(partial, ("data", "issues"), [])
    snapshots.stored = {
        "github": StoredSnapshot.model_validate({"received_at": RECEIVED, "snapshot": partial})
    }
    with pytest.raises(WorkstreamNotFoundError) as lacking:
        await service.get(EPIC)
    github = lacking.value.freshness.github
    assert github is not None
    assert (github.complete, github.stale) == (False, False)
    assert [error.target for error in github.errors] == ["acme/rocket"]

    later = WorkstreamsService(
        snapshots=snapshots, clock=FixedClock(EXAMPLE_NOW + timedelta(hours=1))
    )
    with pytest.raises(WorkstreamNotFoundError) as old:
        await later.get(EPIC)
    assert old.value.freshness.github is not None
    assert old.value.freshness.github.stale is True


# --- freshness, as G9 reads it


@pytest.mark.anyio
async def test_a_source_that_never_reported_is_null(service: WorkstreamsService) -> None:
    assert (await service.freshness()).model_dump() == NEVER


@pytest.mark.anyio
async def test_freshness_is_what_the_examples_say_at_their_time(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = both()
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
    assert github.stale_after_s == 900  # the limit it was judged against is in the answer
    assert (("stale-source", "source:github") in rules(await service.overview())) is stale


@pytest.mark.anyio
async def test_the_limit_is_configurable(snapshots: FakeSnapshots) -> None:
    snapshots.stored = both()
    service = WorkstreamsService(
        snapshots=snapshots, clock=FixedClock(EXAMPLE_NOW), stale_after_s=59
    )
    github = (await service.freshness()).github
    assert github is not None
    assert github.stale is True
    overview = await service.overview()
    assert ("stale-source", "source:github") in rules(overview)
    assert ("stale-source", "source:sessions") not in rules(overview)  # 30 s old


@pytest.mark.anyio
async def test_the_github_source_has_a_limit_of_its_own(snapshots: FakeSnapshots) -> None:
    """It is collected on a longer interval than sessions, so it is judged by a longer limit."""
    snapshots.stored = both()
    service = WorkstreamsService(
        snapshots=snapshots,
        clock=FixedClock(EXAMPLE_NOW),  # GitHub's is 60 s old, the sessions one 30 s
        stale_after_s=29,
        github_stale_after_s=60,
    )
    freshness = await service.freshness()
    assert freshness.github is not None
    assert freshness.sessions is not None
    assert (freshness.github.stale, freshness.sessions.stale) == (False, True)
    # each source's freshness names its own limit, the one `stale` was judged against
    assert (freshness.github.stale_after_s, freshness.sessions.stale_after_s) == (60, 29)
    assert WorkstreamsSettings().stale_after_s == 15 * 60
    assert WorkstreamsSettings().github_stale_after_s == 30 * 60  # two collection intervals


@pytest.mark.anyio
async def test_age_is_measured_from_collected_at_not_received_at(snapshots: FakeSnapshots) -> None:
    late = StoredSnapshot.model_validate(
        {
            "received_at": "2026-01-01T12:00:59Z",
            "snapshot": example("snapshot-github"),
        }
    )
    snapshots.stored = {"github": late}
    service = WorkstreamsService(snapshots=snapshots, clock=FixedClock(EXAMPLE_NOW))
    github = (await service.freshness()).github
    assert github is not None
    assert github.age_s == 60


# --- a source missing, partial or stale: every endpoint answers, and says so


@pytest.mark.anyio
async def test_with_no_source_every_query_answers_and_says_neither_reported(
    service: WorkstreamsService,
) -> None:
    overview = await service.overview()
    assert answered(overview) == {
        "freshness": NEVER,
        "counts": {
            "workstreams": 0,
            "open_issues": 0,
            "open_pulls": 0,
            "live_sessions": 0,
            "attention_act": 2,
            "attention_watch": 0,
        },
        "attention": [
            {
                "rule": "stale-source",
                "severity": "act",
                "title": source,
                "ref": f"source:{source}",
                "url": None,
                "workstream": None,
            }
            for source in ("github", "sessions")
        ],
        "workstreams": [],
        "unattached": [],
    }
    # Null, never 0: with no sessions snapshot, how many the tool cannot classify is not known.
    assert answered(await service.sessions()) == {
        "freshness": NEVER,
        "teams": [],
        "state_unknown": None,
    }
    assert answered(await service.milestones()) == {"freshness": NEVER, "milestones": []}
    assert answered(await service.pulls()) == {"freshness": NEVER, "pulls": []}
    with pytest.raises(WorkstreamNotFoundError):
        await service.get(EPIC)


@pytest.mark.anyio
async def test_with_only_github_the_work_is_joined_and_sessions_are_flagged_missing(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {"github": stored("snapshot-github")}
    overview = await service.overview()
    assert overview.freshness.sessions is None
    assert overview.freshness.github == (await service.freshness()).github
    assert ("stale-source", "source:sessions") in rules(overview)
    assert ("stale-source", "source:github") not in rules(overview)
    assert (overview.counts.workstreams, overview.counts.live_sessions) == (1, 0)
    (card,) = overview.workstreams
    assert card.sessions.model_dump() == {"busy": 0, "idle": 0, "ended": 0}
    assert card.progress.model_dump() == {"total": 4, "completed": 1, "missing": 0}

    for response in (
        await service.get(EPIC),
        await service.sessions(),
        await service.milestones(),
        await service.pulls(),
        await service.system(),
    ):
        assert response.freshness == overview.freshness
    assert (await service.sessions()).teams == []
    assert [pull.sessions for pull in (await service.pulls()).pulls] == [[]] * GITHUB_COUNTS[
        "pulls"
    ]
    assert (await service.get(EPIC)).sessions == []


@pytest.mark.anyio
async def test_with_only_sessions_they_are_listed_unattached_and_github_is_flagged_missing(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {"sessions": stored("snapshot-sessions")}
    overview = await service.overview()
    assert overview.freshness.github is None
    assert overview.freshness.sessions is not None
    assert ("stale-source", "source:github") in rules(overview)
    assert ("partial-source", "source:sessions") in rules(overview)
    assert (overview.counts.workstreams, overview.counts.live_sessions) == (0, 3)
    assert [row.model_dump() for row in overview.unattached] == [
        {"repo": "acme/launchpad", "open_issues": 0, "open_pulls": 0, "live_sessions": 1},
        {"repo": "acme/rocket", "open_issues": 0, "open_pulls": 0, "live_sessions": 1},
        {"repo": None, "open_issues": 0, "open_pulls": 0, "live_sessions": 1},
    ]

    teams = (await service.sessions()).teams
    assert [(team.session_id[:1], team.workstream, team.attach_reason) for team in teams] == [
        ("4", None, None),  # its explicit epic is not in any snapshot: no evidence left
        ("1", None, None),
        ("3", None, None),
    ]
    assert (await service.milestones()).milestones == []
    assert (await service.pulls()).pulls == []
    with pytest.raises(WorkstreamNotFoundError):
        await service.get(EPIC)


@pytest.mark.anyio
async def test_sessions_the_tool_cannot_classify_are_a_count_beside_the_teams(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    """D16: counted on A3 and nowhere else, whatever the snapshot's sessions are."""
    for count in (0, 2, 7):
        body = changed(example("snapshot-sessions"), ("data", "state_unknown"), count)
        snapshots.stored = {
            "github": stored("snapshot-github"),
            "sessions": StoredSnapshot.model_validate({"received_at": RECEIVED, "snapshot": body}),
            "system": stored("snapshot-system"),
        }
        answer = await service.sessions()
        assert answer.state_unknown == count
        assert answered(answer)["teams"] == example("read-sessions")["teams"]
        # Not a session of any state: the overview's counts and cards are what they were.
        assert answered(await service.overview()) == example("read-overview")


@pytest.mark.anyio
async def test_a_sessions_snapshot_stored_before_the_count_answers_null_not_zero(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    """Ingest now refuses such a snapshot; one the store already holds is read, as "not known"."""
    body = example("snapshot-sessions")
    data = body["data"]
    assert isinstance(data, dict)
    old = changed(body, ("data",), {k: v for k, v in data.items() if k != "state_unknown"})
    snapshots.stored = {
        "sessions": StoredSnapshot.model_validate({"received_at": RECEIVED, "snapshot": old})
    }
    answer = await service.sessions()
    assert answer.freshness.sessions is not None
    assert answer.state_unknown is None
    assert len(answer.teams) == 3


@pytest.mark.anyio
async def test_with_both_sources_stale_and_partial_the_data_is_still_answered_and_flagged(
    snapshots: FakeSnapshots,
) -> None:
    partial = changed(example("snapshot-github"), ("complete",), False)
    partial = changed(partial, ("errors",), [{"target": "acme/rocket", "message": "timed out"}])
    snapshots.stored = {
        "github": StoredSnapshot.model_validate({"received_at": RECEIVED, "snapshot": partial}),
        "sessions": stored("snapshot-sessions"),
    }
    later = EXAMPLE_NOW + timedelta(hours=1)
    service = WorkstreamsService(snapshots=snapshots, clock=FixedClock(later))

    overview = await service.overview()
    assert answered(overview)["freshness"] == {
        "github": {
            "collected_at": "2026-01-01T12:00:00Z",
            "age_s": 3660,
            "stale": True,
            "stale_after_s": 900,
            "complete": False,
            "errors": [{"target": "acme/rocket", "message": "timed out"}],
        },
        "sessions": {
            "collected_at": "2026-01-01T12:00:30Z",
            "age_s": 3630,
            "stale": True,
            "stale_after_s": 900,
            "complete": False,
            "errors": [{"target": "a2", "message": "crew approvals could not be read"}],
        },
        "system": None,
    }
    assert [pair for pair in rules(overview) if pair[1].startswith("source:")] == [
        ("stale-source", "source:github"),
        ("stale-source", "source:sessions"),
        ("partial-source", "source:github"),
        ("partial-source", "source:sessions"),
    ]
    # the data is what the snapshots hold, an hour on: nothing is dropped for being old
    then = example("read-overview")
    assert answered(overview)["workstreams"] == then["workstreams"]
    assert (await service.pulls()).pulls == (
        await WorkstreamsService(snapshots=snapshots, clock=FixedClock(EXAMPLE_NOW)).pulls()
    ).pulls
    for response in (
        await service.get(EPIC),
        await service.sessions(),
        await service.milestones(),
        await service.pulls(),
        await service.system(),
    ):
        assert response.freshness == overview.freshness


# --- an unreadable store


@pytest.mark.anyio
@pytest.mark.parametrize("source", SOURCES)
async def test_an_unreadable_snapshot_fails_every_query(
    service: WorkstreamsService, snapshots: FakeSnapshots, source: SourceName
) -> None:
    snapshots.stored = both()
    snapshots.unreadable = {source}
    for query in (
        service.overview,
        service.sessions,
        service.milestones,
        service.pulls,
        service.system,
    ):
        with pytest.raises(SnapshotUnreadableError, match=f"the stored {source} snapshot"):
            await query()
    with pytest.raises(SnapshotUnreadableError):
        await service.get(EPIC)
    with pytest.raises(SnapshotUnreadableError):
        await service.freshness()


@pytest.mark.anyio
async def test_a_source_holding_another_sources_snapshot_is_unreadable_not_empty(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {"github": stored("snapshot-sessions")}
    with pytest.raises(SnapshotUnreadableError, match="the stored github snapshot is unreadable"):
        await service.overview()
    snapshots.stored = {"sessions": stored("snapshot-github")}
    with pytest.raises(SnapshotUnreadableError, match="the stored sessions snapshot is unreadable"):
        await service.sessions()
