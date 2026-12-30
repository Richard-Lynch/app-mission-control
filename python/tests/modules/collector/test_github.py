"""The ``github`` source and its ``[github]`` config section.

This file is the GitHub collector stream's (S2), and no other test file names this source. The
source runs over ``FakeGh`` (``github_fake.py``): recorded answers in the live API's shape with
invented names (``github_responses.json``), and answers built for one case at a time. The clock
says 2026-01-02T03:04:05Z, so the 14-day window opens at 2025-12-19T03:04:05Z.
"""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from structlog.testing import capture_logs

from app_mission_control.modules.collector.adapters import (
    github,
)
from app_mission_control.modules.collector.adapters import (
    github_queries as queries,
)
from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.adapters.github import (
    KEPT,
    MAX_PAGES,
    build_source,
)
from app_mission_control.modules.collector.adapters.github_gh import (
    failure,
)
from app_mission_control.modules.collector.adapters.github_wire import (
    MAX_RESET,
    PullNode,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
    Skipped,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    ConfigError,
    SnapshotSource,
    SourceError,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
    GithubSnapshot,
)
from tests.conftest import NOW, FixedClock, Json, example
from tests.modules.collector.conftest import COLLECTOR, EXAMPLE_CONFIG, LOCAL_RUN, MINIMAL_CONFIG
from tests.modules.collector.fakes import (
    RecordingSender,
    StaticLoader,
)
from tests.modules.collector.github_fake import (
    RESET,
    Answer,
    FakeGh,
    InTurn,
    body,
    busy_repo,
    check_run,
    failed,
    issue_list,
    issue_node,
    issues,
    item,
    owner_repos,
    page,
    pull_list,
    pull_node,
    pulls,
    rate_limit,
    recorded,
    repo_node,
    status_context,
    sub_issues,
)

WINDOW_OPENS = "2025-12-19T03:04:05Z"
LONG_AGO = "2025-03-01T09:00:00Z"
IN_WINDOW = "2025-12-28T09:00:00Z"


def config(
    owners: Sequence[str] = ("acme",), repos: Sequence[str] = (), **github: object
) -> CollectorConfig:
    return CollectorConfig.model_validate(
        {"app_url": "http://127.0.0.1:8000", "github": {"owners": owners, "repos": repos, **github}}
    )


async def collect(
    answers: Mapping[str, Answer], settings: CollectorConfig | None = None, *, remaining: int = 4760
) -> tuple[Collection | Skipped, FakeGh]:
    gh = FakeGh(answers, remaining=remaining)
    source = build_source(clock=FixedClock(), runner=gh)
    return await source.collect(settings if settings is not None else config()), gh


async def collected(
    answers: Mapping[str, Answer], settings: CollectorConfig | None = None
) -> tuple[GithubData, Collection, FakeGh]:
    collection, gh = await collect(answers, settings)
    assert isinstance(collection, Collection)
    assert isinstance(collection.data, GithubData)
    return collection.data, collection, gh


def problems(collection: Collection) -> list[tuple[str, str]]:
    return [(error.target, error.message) for error in collection.errors]


def one_repo() -> dict[str, Answer]:
    """An owner with one active repo, ``acme/rocket``."""
    return {"OwnerRepos acme": owner_repos(busy_repo("acme/rocket"))}


# --- what is collected (design section 4.1)


@pytest.mark.anyio
async def test_the_recorded_answers_build_the_contract_example() -> None:
    """Repos, milestones, issues and PRs, each as section 4.1 says, from paged answers."""
    data, collection, gh = await collected(recorded())
    assert data.model_dump(mode="json") == example("snapshot-github")["data"]
    assert (collection.complete, collection.errors) == (True, ())
    # Paged to the end; the merged and closed PRs only as far as the window reaches.
    assert "OwnerRepos acme after=cursor-repos-1" in gh.keys
    assert "OpenIssues acme/rocket after=cursor-issues-2" in gh.keys
    assert "RecentPulls acme/rocket after=cursor-pulls-3" not in gh.keys
    # The epic's four children are all in the snapshot already: nothing more is asked.
    assert not [key for key in gh.keys if key.startswith("SubIssues")]
    since = [variables["since"] for variables in gh.variables if "since" in variables]
    assert since == [WINDOW_OPENS, WINDOW_OPENS]


@pytest.mark.anyio
async def test_every_gh_command_only_reads() -> None:
    """No GitHub write of any kind: a REST GET, or a GraphQL document that is a query."""
    answers = recorded() | {
        "OwnerRepos acme after=cursor-repos-1": owner_repos(
            busy_repo("acme/rocket"),
            busy_repo("acme/sandbox", branch=None),
            total=3,
        ),
        "GET repos/acme/sandbox": {"default_branch": "trunk"},
        "SubIssues acme/rocket#1": sub_issues(),
    }
    _, gh = await collect(answers)
    assert len(gh.commands) > 10
    for command in gh.commands:
        assert command[:4] == ("gh", "api", "--hostname", "github.com")
        if command[4] == "graphql":
            documents = [arg for arg in command if arg.startswith("query=")]
            assert len(documents) == 1
            assert documents[0].removeprefix("query=").lstrip().startswith("query ")
            assert "mutation" not in documents[0]
            assert not {"-X", "--method", "--input"} & set(command)
        else:
            assert command[4:6] == ("--method", "GET")
            assert not {"-f", "-F", "--field", "--raw-field", "--input"} & set(command)


@pytest.mark.anyio
async def test_one_snapshot_of_the_contracts_models_is_sent(
    loader: StaticLoader, sender: RecordingSender
) -> None:
    loader.config = config()
    gh = FakeGh(recorded())
    source = build_source(clock=FixedClock(), runner=gh)
    assert source.name == "github"
    service = CollectorService(
        loader=loader, sources=(source,), sender=sender, clock=FixedClock(), collector=COLLECTOR
    )
    report = await service.run()
    assert [(result.source, result.outcome) for result in report.results] == [("github", "sent")]
    [(app_url, snapshot)] = sender.sent
    assert app_url == "http://127.0.0.1:8000/"
    assert isinstance(snapshot, GithubSnapshot)
    assert snapshot.complete
    assert len(snapshot.data.issues) == 6


@pytest.mark.anyio
async def test_closed_issues_and_ended_pulls_are_sent_only_inside_the_window() -> None:
    answers = one_repo() | {
        "ClosedIssues acme/rocket": issues(
            issue_node("acme/rocket#2", closed_at=IN_WINDOW),
            issue_node("acme/rocket#3", closed_at="2025-12-19T03:04:05Z"),
            issue_node("acme/rocket#4", closed_at="2025-12-19T03:04:04Z"),
        ),
        "RecentPulls acme/rocket": pulls(
            pull_node("acme/rocket#7", state="MERGED", ended_at=IN_WINDOW),
            pull_node("acme/rocket#8", state="CLOSED", ended_at=IN_WINDOW),
            pull_node("acme/rocket#9", state="CLOSED", ended_at=LONG_AGO),
        ),
    }
    data, collection, _ = await collected(answers)
    assert [issue.ref for issue in data.issues] == ["acme/rocket#2", "acme/rocket#3"]
    assert [(pull.ref, pull.state) for pull in data.pulls] == [
        ("acme/rocket#7", "merged"),
        ("acme/rocket#8", "closed"),
    ]
    assert collection.complete


@pytest.mark.anyio
async def test_the_closed_descendants_of_an_open_epic_are_fetched_wherever_they_are() -> None:
    """D5: the tree is every descendant, in any repo; a closed child's own children too."""
    epic = "acme/rocket#1"
    answers = one_repo() | {
        "OpenIssues acme/rocket": issues(
            issue_node(epic, total=3, completed=2),
            issue_node("acme/rocket#2", parent=epic),
            # Open, with children, but under no open epic of its own: it is one itself.
            issue_node("acme/rocket#20", total=1, completed=1),
            # Open with children, but a child itself: walked from its epic, not as a root.
            issue_node("acme/rocket#30", parent="acme/rocket#20", total=0),
        ),
        "SubIssues acme/rocket#1": sub_issues(
            issue_node("acme/rocket#2", parent=epic), total=3, cursor="cursor-children-1"
        ),
        "SubIssues acme/rocket#1 after=cursor-children-1": sub_issues(
            issue_node("acme/rocket#3", parent=epic, closed_at=LONG_AGO, total=1, completed=1),
            issue_node("initech/tps-reports#4", parent=epic, closed_at=LONG_AGO),
            total=3,
        ),
        "SubIssues acme/rocket#3": sub_issues(
            issue_node("acme/rocket#5", parent="acme/rocket#3", closed_at=LONG_AGO)
        ),
    }
    data, collection, gh = await collected(answers)
    assert [(issue.ref, issue.state, issue.parent) for issue in data.issues] == [
        ("acme/rocket#1", "open", None),
        ("acme/rocket#2", "open", epic),
        ("acme/rocket#3", "closed", epic),
        ("acme/rocket#5", "closed", "acme/rocket#3"),
        ("acme/rocket#20", "open", None),
        ("acme/rocket#30", "open", "acme/rocket#20"),
        ("initech/tps-reports#4", "closed", epic),
    ]
    # acme/rocket#20 counts one child and the snapshot holds it: its children are not asked for.
    assert [key for key in gh.keys if key.startswith("SubIssues")] == [
        "SubIssues acme/rocket#1",
        "SubIssues acme/rocket#1 after=cursor-children-1",
        "SubIssues acme/rocket#3",
    ]
    assert collection.complete


@pytest.mark.anyio
async def test_a_tree_github_reports_as_a_loop_is_still_walked_to_an_end() -> None:
    answers = one_repo() | {
        "OpenIssues acme/rocket": issues(issue_node("acme/rocket#1", total=1)),
        "SubIssues acme/rocket#1": sub_issues(
            issue_node("acme/rocket#2", parent="acme/rocket#1", closed_at=LONG_AGO, total=1)
        ),
        "SubIssues acme/rocket#2": sub_issues(
            issue_node("acme/rocket#1", parent="acme/rocket#2", total=1)
        ),
    }
    data, _, gh = await collected(answers)
    assert [issue.ref for issue in data.issues] == ["acme/rocket#1", "acme/rocket#2"]
    assert len([key for key in gh.keys if key.startswith("SubIssues")]) == 2


@pytest.mark.parametrize(
    ("checks", "expected"),
    [
        (None, ("none", [])),
        ([], ("none", [])),
        ([check_run("lint", "SUCCESS"), check_run("docs", "NEUTRAL")], ("passing", [])),
        # A cancelled or skipped check alone is not a failure.
        ([check_run("lint", "CANCELLED"), check_run("deploy", "SKIPPED")], ("passing", [])),
        ([check_run("lint", "SUCCESS"), check_run("test", None, "IN_PROGRESS")], ("pending", [])),
        ([check_run("test", None, "QUEUED")], ("pending", [])),
        ([status_context("licence", "PENDING")], ("pending", [])),
        # A status a rule requires and nobody has reported yet is still awaited.
        ([status_context("licence", "EXPECTED")], ("pending", [])),
        # Waiting on a person, or overtaken by a newer run: neither is a failed check (4.1).
        ([check_run("deploy", "ACTION_REQUIRED")], ("passing", [])),
        ([check_run("lint", "STALE"), check_run("test", "SUCCESS")], ("passing", [])),
        ([check_run("lint", "FAILURE"), check_run("test", "SUCCESS")], ("failing", ["lint"])),
        ([check_run("build", "TIMED_OUT")], ("failing", ["build"])),
        ([check_run("build", "STARTUP_FAILURE")], ("failing", ["build"])),
        # Failing wins over pending, names each failing check once, and nothing else.
        (
            [
                check_run("lint", "FAILURE"),
                check_run("lint", "FAILURE"),
                check_run("test", None, "IN_PROGRESS"),
                check_run("deploy", "CANCELLED"),
                status_context("licence", "ERROR"),
                status_context("coverage", "FAILURE"),
                status_context("style", "SUCCESS"),
            ],
            ("failing", ["lint", "licence", "coverage"]),
        ),
    ],
)
@pytest.mark.anyio
async def test_checks_are_failing_only_for_a_failure_a_timeout_or_a_failed_start(
    checks: list[Json] | None, expected: tuple[str, list[str]]
) -> None:
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(pull_node("acme/rocket#5", checks=checks))
    }
    data, collection, _ = await collected(answers)
    [pull] = data.pulls
    assert (pull.checks.state, pull.checks.failing) == expected
    assert collection.complete


@pytest.mark.anyio
async def test_a_pull_carries_the_repo_its_head_branch_is_in() -> None:
    """Its own repo, a fork, or null when GitHub names none (the fork was deleted): G5."""
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(
            pull_node("acme/rocket#5"),
            pull_node("acme/rocket#6", head_repo="zed-example/rocket"),
            pull_node("acme/rocket#7", head_repo=None),
        )
    }
    data, collection, _ = await collected(answers)
    assert collection.complete is True
    assert [(pull.ref, pull.head_repo) for pull in data.pulls] == [
        ("acme/rocket#5", "acme/rocket"),
        ("acme/rocket#6", "zed-example/rocket"),
        ("acme/rocket#7", None),
    ]


@pytest.mark.anyio
async def test_an_answer_that_does_not_name_the_head_repository_is_refused_not_read_as_null() -> (
    None
):
    """A query that stops asking for it fails: no PR is sent with a ``head_repo`` nobody read."""
    unasked = {k: v for k, v in pull_node("acme/rocket#5").items() if k != "headRepository"}
    with pytest.raises(ValidationError, match="headRepository"):
        PullNode.model_validate(unasked)
    assert PullNode.model_validate({**unasked, "headRepository": None}).head_repository is None
    answers = one_repo() | {"OpenPulls acme/rocket": pulls(unasked)}
    data, collection, _ = await collected(answers)
    assert data.pulls == []
    assert collection.complete is False
    [(target, message)] = problems(collection)
    assert target == "acme/rocket"
    assert "headRepository: Field required" in message


@pytest.mark.anyio
async def test_a_pull_carries_review_merge_state_closing_issues_and_a_ghost_author() -> None:
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(
            pull_node(
                "acme/rocket#5",
                author=None,
                review="CHANGES_REQUESTED",
                merge_state="HAS_HOOKS",
                closes=["acme/rocket#3", "acme/launchpad#8"],
            ),
            pull_node("acme/rocket#6", merge_state="SOMETHING_NEW"),
        )
    }
    data, collection, _ = await collected(answers)
    first, second = data.pulls
    assert first.author == "ghost"  # the account was deleted (design section 4.1)
    assert (first.review_decision, first.merge_state) == ("changes_requested", "has_hooks")
    assert first.closes == ["acme/rocket#3", "acme/launchpad#8"]
    assert (second.author, second.review_decision, second.merge_state) == (
        "ada-example",
        None,
        "unknown",
    )
    assert collection.complete


@pytest.mark.anyio
async def test_an_issue_closed_as_a_duplicate_says_so() -> None:
    closed = issue_node("acme/rocket#2", closed_at=IN_WINDOW) | {"stateReason": "DUPLICATE"}
    data, collection, _ = await collected(one_repo() | {"ClosedIssues acme/rocket": issues(closed)})
    assert [(issue.state, issue.state_reason) for issue in data.issues] == [("closed", "duplicate")]
    assert collection.complete


# --- which repos (the shared config), and D14


@pytest.mark.anyio
async def test_owners_and_repos_to_scan_come_from_the_config() -> None:
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(repo_node("acme/rocket", open_issues=1)),
        "OwnerRepos globex": owner_repos(repo_node("globex/reactor", open_pulls=1)),
        "RepoCounts initech/tps-reports": body(
            repo=repo_node("initech/tps-reports", open_issues=2)
        ),
    }
    settings = config(
        owners=["acme", "globex"], repos=["initech/tps-reports", "Acme/Rocket", "acme/rocket"]
    )
    data, collection, gh = await collected(answers, settings)
    assert [repo.repo for repo in data.repos] == [
        "acme/rocket",
        "globex/reactor",
        "initech/tps-reports",
    ]
    # A repo an owner already brought is not asked for again.
    assert [key for key in gh.keys if key.startswith(("OwnerRepos", "RepoCounts"))] == [
        "OwnerRepos acme",
        "OwnerRepos globex",
        "RepoCounts initech/tps-reports",
    ]
    assert "OpenIssues initech/tps-reports" in gh.keys
    assert collection.complete


@pytest.mark.anyio
async def test_counts_come_first_and_only_active_repos_are_detailed_one_after_another() -> None:
    """D14: an idle repo costs nothing beyond the listing, an active one only what it holds."""
    answers = {
        "OwnerRepos acme": owner_repos(
            repo_node("acme/attic", pushed_at=LONG_AGO, issue_updated_at=LONG_AGO, milestones=2),
            busy_repo("acme/base"),
            repo_node("acme/hangar", pushed_at=LONG_AGO, issue_updated_at=IN_WINDOW),
            repo_node("acme/rocket", open_pulls=1, pushed_at=LONG_AGO, pull_updated_at=LONG_AGO),
            repo_node("acme/silo", pushed_at=LONG_AGO, pull_updated_at=IN_WINDOW),
            repo_node("acme/tower", pushed_at=IN_WINDOW, milestones=1),
            repo_node("acme/umbra", open_issues=2, issue_updated_at=LONG_AGO),
            repo_node("acme/vault", pushed_at=None, branch=None),
        )
    }
    data, collection, gh = await collected(answers)
    assert [repo.repo for repo in data.repos] == [
        "acme/attic",
        "acme/base",
        "acme/hangar",
        "acme/rocket",
        "acme/silo",
        "acme/tower",
        "acme/umbra",
    ]  # not acme/vault: empty and idle, so there is nothing to show
    assert gh.keys == [
        "GET rate_limit",
        "OwnerRepos acme",
        "Milestones acme/base",
        "OpenIssues acme/base",
        "ClosedIssues acme/base",
        "OpenPulls acme/base",
        "RecentPulls acme/base",
        "ClosedIssues acme/hangar",  # an issue touched in the window may have been closed in it
        "OpenPulls acme/rocket",
        "RecentPulls acme/silo",
        "Milestones acme/tower",  # pushed to in the window: its milestones, and nothing else
        "OpenIssues acme/umbra",
    ]
    assert collection.complete


@pytest.mark.anyio
async def test_an_empty_repo_with_open_items_gets_its_default_branch_over_rest() -> None:
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(
            repo_node("acme/ideas", open_issues=1, branch=None),
            repo_node("acme/notes", open_issues=1, branch=None),
        ),
        "GET repos/acme/ideas": {"default_branch": "trunk", "name": "ideas"},
        "GET repos/acme/notes": failed("gh: Not Found (HTTP 404)"),
        "OpenIssues acme/ideas": issues(issue_node("acme/ideas#1")),
    }
    data, collection, gh = await collected(answers)
    assert [(repo.repo, repo.default_branch) for repo in data.repos] == [("acme/ideas", "trunk")]
    assert [issue.ref for issue in data.issues] == ["acme/ideas#1"]
    assert problems(collection) == [("acme/notes", "default branch: not found")]
    assert "OpenIssues acme/notes" not in gh.keys


@pytest.mark.anyio
async def test_the_remaining_rate_limit_and_the_cycles_cost_are_recorded() -> None:
    with capture_logs() as logs:
        await collect(recorded())
    [entry] = [log for log in logs if log["event"] == "github_collected"]
    assert entry["rate_limit_cost"] == 28  # the sum of what each recorded answer says it cost
    assert entry["rate_limit_remaining"] == 4732
    assert (entry["queries"], entry["repos"], entry["repos_detailed"]) == (13, 2, 2)


@pytest.mark.parametrize(
    ("remaining", "floor", "skipped"),
    [(999, None, True), (1000, None, False), (4760, 4761, True), (0, 0, False)],
)
@pytest.mark.anyio
async def test_a_cycle_below_the_floor_is_skipped_and_sends_nothing(
    remaining: int, floor: int | None, skipped: bool
) -> None:
    settings = config() if floor is None else config(rate_limit_floor=floor)
    listing = body(remaining=remaining, repositoryOwner={"repositories": page([])})
    answers = {"OwnerRepos acme": listing}
    with capture_logs() as logs:
        collection, gh = await collect(answers, settings, remaining=remaining)
    if not skipped:
        assert isinstance(collection, Collection)
        return
    assert isinstance(collection, Skipped)
    assert gh.keys == ["GET rate_limit"]  # the look costs nothing; nothing else was asked
    limit = settings.github.rate_limit_floor
    reason = f"rate limit: {remaining} points are left, below the floor of {limit}; {KEPT}"
    assert collection.reason == reason
    assert logs == [
        {
            "event": "github_cycle_skipped",
            "log_level": "warning",
            "source": "github",
            "reason": reason,
            "rate_limit_remaining": remaining,
            "rate_limit_floor": limit,
            "last_cycle_cost": None,
            "queries": 0,
            "rate_limit_cost": 0,
            "repos_detailed": 0,
        }
    ]


def watched(*looks: int | Json, costs: Sequence[int] = (400,)) -> FakeGh:
    """A ``gh`` whose looks before each cycle say ``looks`` in turn.

    A look is the points left, or a whole answer of ``rate_limit``. A cycle costs 400, or
    ``costs`` in turn: five of its queries cost 1 each, the sixth the rest.
    """
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/rocket")),
        "OpenIssues acme/rocket": InTurn(
            [issues(issue_node("acme/rocket#1"), cost=cost - 5) for cost in costs]
        ),
    }
    gh = FakeGh(answers)
    gh.answers["GET rate_limit"] = InTurn(
        [rate_limit(look) if isinstance(look, int) else look for look in looks]
    )
    return gh


async def outcomes(source: SnapshotSource, cycles: int) -> list[str]:
    """What each of ``cycles`` cycles of the watch did: its cost, or ``skipped``."""
    said: list[str] = []
    for _ in range(cycles):
        result = await source.collect(config())
        if isinstance(result, Skipped):
            said.append("skipped")
        else:
            assert result.usage is not None
            said.append(f"cost {result.usage.rate_limit_cost}")
    return said


@pytest.mark.anyio
async def test_under_the_watch_a_cycle_the_last_ones_cost_fits_is_collected() -> None:
    """1,400 left less the 400 the last cycle cost is 1,000: at the floor, not below it."""
    gh = watched(4760, 1400)
    source = build_source(clock=FixedClock(), runner=gh)
    first = await source.collect(config())
    assert isinstance(first, Collection)
    assert first.usage is not None
    assert first.usage.rate_limit_cost == 400
    assert isinstance(await source.collect(config()), Collection)


@pytest.mark.anyio
async def test_under_the_watch_a_cycle_the_last_ones_cost_does_not_fit_is_skipped() -> None:
    """1,399 left is above the floor, and a cycle of the last one's 400 would end below it."""
    gh = watched(4760, 1399, 1399, 4760)
    source = build_source(clock=FixedClock(), runner=gh)
    assert isinstance(await source.collect(config()), Collection)
    asked = len(gh.keys)
    with capture_logs() as logs:
        second = await source.collect(config())
    assert isinstance(second, Skipped)
    reason = (
        "rate limit: 1399 points are left and the last completed cycle cost 400, which would "
        "leave 999, below the floor of 1000; a cycle is run again once 1400 points are left, "
        f"or once the limit has reset (by 2026-01-02T04:00:00Z), whichever comes first; {KEPT}"
    )
    assert second.reason == reason
    assert gh.keys[asked:] == ["GET rate_limit"]  # the look, which is free, and nothing else
    assert logs == [
        {
            "event": "github_cycle_skipped",
            "log_level": "warning",
            "source": "github",
            "reason": reason,
            "rate_limit_remaining": 1399,
            "rate_limit_floor": 1000,
            "last_cycle_cost": 400,
            "queries": 0,
            "rate_limit_cost": 0,
            "repos_detailed": 0,
        }
    ]
    # A skipped cycle is not the one to predict from: the last completed one still is.
    assert isinstance(await source.collect(config()), Skipped)
    assert isinstance(await source.collect(config()), Collection)  # the points came back


@pytest.mark.anyio
async def test_a_cost_no_window_could_hold_is_not_predicted_from() -> None:
    """A cycle that cost 4,305 completed all the same, and 5,000 less 4,305 is below the floor.

    Held to that cost every later cycle would be skipped with every point left, for ever. No
    look can make such a cost fit, so the cycle is run and the floor is what stops it.
    """
    gh = watched(5000, 5000, 5000, 5000, costs=[4305])
    source = build_source(clock=FixedClock(), runner=gh)
    with capture_logs() as logs:
        assert await outcomes(source, 4) == ["cost 4305"] * 4
    assert "github_cycle_skipped" not in {log["event"] for log in logs}


@pytest.mark.anyio
async def test_the_greatest_cost_a_window_can_hold_is_still_predicted_from() -> None:
    """4,000 is the limit less the floor: with all 5,000 left it fits, with 4,999 it does not."""
    gh = watched(5000, 5000, 4999, costs=[4000])
    source = build_source(clock=FixedClock(), runner=gh)
    assert await outcomes(source, 3) == ["cost 4000", "cost 4000", "skipped"]


@pytest.mark.anyio
async def test_a_cost_is_forgotten_once_the_look_names_a_later_reset() -> None:
    """A cost of 3,005, once: later cycles cost 10, and 3,900 left is never enough for 3,005.

    Each skip says what ends it. The reset does: the cost was measured in an hour that is
    over, so the next cycle is run on the floor alone, and its own cost is the one kept.
    """
    later = rate_limit(3900, reset=RESET + 3600)
    gh = watched(4760, 3900, 3900, later, later, costs=[3005, 10])
    source = build_source(clock=FixedClock(), runner=gh)
    assert await outcomes(source, 1) == ["cost 3005"]
    for _ in range(2):
        skipped = await source.collect(config())
        assert isinstance(skipped, Skipped)
        assert skipped.reason == (
            "rate limit: 3900 points are left and the last completed cycle cost 3005, which "
            "would leave 895, below the floor of 1000; a cycle is run again once 4005 points "
            "are left, or once the limit has reset (by 2026-01-02T04:00:00Z), whichever comes "
            f"first; {KEPT}"
        )
    assert await outcomes(source, 2) == ["cost 10", "cost 10"]


@pytest.mark.anyio
async def test_a_cost_is_forgotten_once_the_clock_passes_its_reset() -> None:
    """The look can go on naming the same reset; the clock passing it ends the prediction too."""
    gh = watched(4760, 3900, costs=[3005, 10])
    clock = FixedClock()
    source = build_source(clock=clock, runner=gh)
    assert await outcomes(source, 2) == ["cost 3005", "skipped"]
    clock.at = datetime.fromtimestamp(RESET, UTC) - timedelta(seconds=1)
    assert await outcomes(source, 1) == ["skipped"]
    clock.at = datetime.fromtimestamp(RESET, UTC)
    assert await outcomes(source, 2) == ["cost 10", "cost 10"]


@pytest.mark.anyio
async def test_a_reset_later_than_an_hour_and_the_slack_is_not_kept() -> None:
    """A look that names a reset years away would hold the cost past every real reset.

    The cost is kept to an hour and five minutes after the look, and the skip names that time,
    which is the one that ends it.
    """
    far = rate_limit(4760, reset=MAX_RESET)
    gh = watched(far, rate_limit(3900, reset=RESET), costs=[3005, 10])
    clock = FixedClock()
    source = build_source(clock=clock, runner=gh)
    assert await outcomes(source, 1) == ["cost 3005"]
    skipped = await source.collect(config())
    assert isinstance(skipped, Skipped)
    assert "or once the limit has reset (by 2026-01-02T04:09:05Z), whichever" in skipped.reason
    clock.at = NOW + timedelta(hours=1, minutes=5)
    assert await outcomes(source, 1) == ["cost 10"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("reset", "problem"),
    [
        (10**18, "Input should be less than or equal to 32503680000"),
        (MAX_RESET + 1, "Input should be less than or equal to 32503680000"),
        (-1, "Input should be greater than or equal to 0"),
    ],
)
async def test_a_reset_that_is_no_time_fails_the_source_in_fixed_words(
    reset: int, problem: str
) -> None:
    """Not a date that can be written, and not one to hold a cost to: the look is refused."""
    gh = watched(rate_limit(4760, reset=reset))
    source = build_source(clock=FixedClock(), runner=gh)
    with pytest.raises(SourceError) as raised:
        await source.collect(config())
    assert str(raised.value) == (
        f"gh api rate_limit answered something else: resources.graphql.reset: {problem}"
    )
    assert gh.keys == ["GET rate_limit"]


@pytest.mark.anyio
@pytest.mark.parametrize("reset", [0, MAX_RESET])
async def test_a_reset_at_either_bound_is_read(reset: int) -> None:
    source = build_source(clock=FixedClock(), runner=watched(rate_limit(4760, reset=reset)))
    assert await outcomes(source, 1) == ["cost 400"]


@pytest.mark.anyio
async def test_a_stale_cost_ends_as_soon_as_the_points_are_enough_for_it() -> None:
    gh = watched(4760, 3900, 4005, 3900, costs=[3005, 10])
    source = build_source(clock=FixedClock(), runner=gh)
    assert await outcomes(source, 4) == ["cost 3005", "skipped", "cost 10", "cost 10"]


@pytest.mark.anyio
async def test_with_no_earlier_cycle_to_predict_from_the_floor_alone_decides() -> None:
    """A single run, a dry run and the watch's first cycle: 1,001 left, whatever it will cost."""
    gh = watched(1001)
    source = build_source(clock=FixedClock(), runner=gh)
    assert isinstance(await source.collect(config()), Collection)


@pytest.mark.anyio
async def test_a_stopped_cycle_is_not_a_completed_one_to_predict_from() -> None:
    """Only a cycle that ran to its end says what a cycle costs."""
    gh = watched(4760, 1399)
    gh.answers["OpenIssues acme/rocket"] = InTurn(
        [
            issues(issue_node("acme/rocket#1"), remaining=990, cost=395),
            issues(issue_node("acme/rocket#1"), cost=395),
        ]
    )
    source = build_source(clock=FixedClock(), runner=gh)
    assert isinstance(await source.collect(config()), Skipped)  # stopped part-way
    assert isinstance(await source.collect(config()), Collection)  # no cost to hold 1,399 to


@pytest.mark.anyio
async def test_a_skipped_cycle_is_reported_as_skipped(
    loader: StaticLoader, sender: RecordingSender
) -> None:
    loader.config = config()
    source = build_source(clock=FixedClock(), runner=FakeGh({}, remaining=12))
    service = CollectorService(
        loader=loader, sources=(source,), sender=sender, clock=FixedClock(), collector=COLLECTOR
    )
    report = await service.run()
    reason = f"rate limit: 12 points are left, below the floor of 1000; {KEPT}"
    assert [(result.outcome, result.detail) for result in report.results] == [("skipped", reason)]
    assert report.ok
    assert sender.sent == []
    # A dry run says it would skip, in the same words, with what is left.
    [trial] = (await service.dry_run()).results
    assert (trial.outcome, trial.detail, trial.complete) == ("skipped", reason, None)
    assert trial.usage is not None
    assert (trial.usage.rate_limit_cost, trial.usage.rate_limit_remaining) == (0, 12)


@pytest.mark.anyio
async def test_a_cycle_stopped_while_reading_epics_says_every_repo_was_read() -> None:
    """Every repo was read, and the cycle is skipped all the same: the reason must not read
    as a cycle that finished."""
    answers = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/launchpad"), busy_repo("acme/rocket")),
        "OpenIssues acme/rocket": issues(issue_node("acme/rocket#1", total=2)),
        "SubIssues acme/rocket#1": body(
            remaining=997, cost=1, repository={"issue": {"subIssues": page([])}}
        ),
    }
    with capture_logs() as logs:
        collection, _ = await collect(answers)
    assert isinstance(collection, Skipped)
    assert collection.reason == (
        "rate limit: 997 points are left, below the floor of 1000, after all 2 repos had been "
        f"read in detail, while the sub-issues of open epics were being read; {KEPT}"
    )
    [log] = logs
    assert (log["event"], log["repos_detailed"]) == ("github_cycle_skipped", 2)


@pytest.mark.anyio
async def test_the_points_left_are_the_lowest_any_answer_gave_not_the_last() -> None:
    """Found against the live API: answers come from counters that differ, in no order."""
    answers = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/rocket")),
        "Milestones acme/rocket": body(remaining=4500, cost=1, repository={"milestones": page([])}),
        "OpenIssues acme/rocket": issues(issue_node("acme/rocket#1"), remaining=4610, cost=2),
    }
    with capture_logs() as logs:
        _, collection, _ = await collected(answers)
    assert collection.complete
    assert collection.usage is not None
    assert collection.usage.model_dump() == {
        "queries": 6,
        "rate_limit_cost": 7,
        "rate_limit_remaining": 4500,
        "rate_limit_limit": 5000,
        "rate_limit_per_hour": 28,  # a cycle of no length every 900 s: four an hour
    }
    assert [entry["event"] for entry in logs] == ["github_collected"]
    assert logs[-1]["rate_limit_remaining"] == 4500


class CycleClock:
    """A ``Clock`` for one cycle: the start, then ``duration_s`` later every time after."""

    def __init__(self, duration_s: int) -> None:
        self.times = [FixedClock().now(), FixedClock().now() + timedelta(seconds=duration_s)]

    def now(self) -> datetime:
        return self.times.pop(0) if len(self.times) > 1 else self.times[0]


@pytest.mark.parametrize(
    ("interval_s", "duration_s", "floor", "per_hour", "warned"),
    [
        # 400 points a cycle, the size of a whole owner; the budget is 5,000 an hour less the
        # floor. The watch waits interval_s after a cycle ends: a period is the two together.
        (900, 0, 1000, 1600, False),
        (900, 262, 1000, 1239, False),
        (360, 0, 1000, 4000, False),  # exactly the budget
        (300, 0, 1000, 4800, True),
        (300, 262, 1000, 2562, False),  # the same interval: the cycle's own minutes spare it
        (60, 262, 1000, 4472, True),
        (900, 262, 3800, 1239, True),  # a floor that leaves three cycles, where the watch runs 3.1
    ],
)
@pytest.mark.anyio
async def test_a_period_the_hourly_budget_cannot_sustain_is_said_and_the_cycle_still_sent(
    interval_s: int, duration_s: int, floor: int, per_hour: int, warned: bool
) -> None:
    answers = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/rocket")),
        "OpenIssues acme/rocket": issues(issue_node("acme/rocket#1"), cost=395),
    }
    settings = config(interval_s=interval_s, rate_limit_floor=floor)
    source = build_source(clock=CycleClock(duration_s), runner=FakeGh(answers))
    with capture_logs() as logs:
        collection = await source.collect(settings)
    assert isinstance(collection, Collection)
    assert isinstance(collection.data, GithubData)
    assert collection.complete  # said, not acted on: the floor is what stops a cycle
    assert [issue.ref for issue in collection.data.issues] == ["acme/rocket#1"]
    assert collection.usage is not None
    assert (collection.usage.rate_limit_cost, collection.usage.rate_limit_per_hour) == (
        400,
        per_hour,
    )
    warnings = [entry for entry in logs if entry["event"] == "github_interval_over_budget"]
    assert bool(warnings) == warned
    if warned:
        assert warnings == [
            {
                "event": "github_interval_over_budget",
                "log_level": "warning",
                "source": "github",
                "rate_limit_cost": 400,
                "interval_s": interval_s,
                "duration_s": duration_s,
                "rate_limit_per_hour": per_hour,
                "rate_limit_limit": 5000,
                "rate_limit_floor": floor,
            }
        ]


@pytest.mark.anyio
async def test_a_counter_the_look_did_not_see_below_the_floor_skips_the_cycle(
    loader: StaticLoader, sender: RecordingSender
) -> None:
    """Two counters: the look before the cycle said 4,760; the listing's own is below the floor.

    Stopped before any repo was read in detail, so it is a skipped cycle: nothing is sent, and
    the source is not reported as failed.
    """
    answers = {
        "OwnerRepos acme": body(
            remaining=990,
            repositoryOwner={
                "repositories": page([busy_repo("acme/rocket"), busy_repo("acme/silo")])
            },
        ),
        # were a later answer asked for, its higher counter would not start the cycle again
        "OpenIssues acme/rocket": issues(remaining=4700),
    }
    loader.config = config()
    gh = FakeGh(answers)
    service = CollectorService(
        loader=loader,
        sources=(build_source(clock=FixedClock(), runner=gh),),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    with capture_logs() as logs:
        report = await service.run()
    reason = (
        "rate limit: 990 points are left, below the floor of 1000, "
        f"before any repo had been read in detail; {KEPT}"
    )
    assert [(result.outcome, result.detail) for result in report.results] == [("skipped", reason)]
    assert report.ok
    assert sender.sent == []
    assert gh.keys == ["GET rate_limit", "OwnerRepos acme"]  # no query after the floor
    [entry] = [log for log in logs if log["event"] == "github_cycle_skipped"]
    assert (entry["reason"], entry["rate_limit_remaining"], entry["rate_limit_cost"]) == (
        reason,
        990,
        1,
    )
    assert not [log for log in logs if log["event"] == "collection_failed"]


@pytest.mark.anyio
async def test_a_cycle_stopped_inside_its_first_repo_has_read_none_in_detail() -> None:
    answers = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/rocket"), busy_repo("acme/silo")),
        "OpenIssues acme/rocket": issues(issue_node("acme/rocket#1"), remaining=990),
    }
    skipped, gh = await collect(answers)
    assert isinstance(skipped, Skipped)
    assert gh.keys[-1] == "OpenIssues acme/rocket"
    assert skipped.reason == (
        "rate limit: 990 points are left, below the floor of 1000, "
        f"before any repo had been read in detail; {KEPT}"
    )


@pytest.mark.anyio
async def test_a_cycle_that_reaches_the_floor_part_way_is_skipped_and_sends_nothing(
    loader: StaticLoader, sender: RecordingSender
) -> None:
    """D14: what was read would replace the last whole snapshot (D2), so none of it is sent."""
    answers = {
        "OwnerRepos acme": owner_repos(
            busy_repo("acme/launchpad"), busy_repo("acme/rocket"), busy_repo("acme/silo")
        ),
        "OpenIssues acme/launchpad": issues(issue_node("acme/launchpad#1")),
        "OpenIssues acme/rocket": issues(issue_node("acme/rocket#1"), remaining=998, cost=3),
    }
    loader.config = config()
    gh = FakeGh(answers)
    service = CollectorService(
        loader=loader,
        sources=(build_source(clock=FixedClock(), runner=gh),),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    reason = (
        "rate limit: 998 points are left, below the floor of 1000, "
        f"after 1 of 3 repos had been read in detail; {KEPT}"
    )
    with capture_logs() as logs:
        report = await service.run()
    assert [(result.outcome, result.detail) for result in report.results] == [("skipped", reason)]
    assert report.ok
    assert sender.sent == []
    assert gh.keys[-1] == "OpenIssues acme/rocket"  # no query after the floor was reached
    [entry] = [log for log in logs if log["event"] == "github_cycle_skipped"]
    assert (entry["reason"], entry["repos_detailed"], entry["rate_limit_remaining"]) == (
        reason,
        1,
        998,
    )
    assert not [log for log in logs if log["event"] == "github_collected"]
    # A dry run of the same cycle says it would skip in the same words, and what it spent.
    [trial] = (await service.dry_run()).results
    assert (trial.outcome, trial.detail) == ("skipped", reason)
    assert trial.usage is not None
    assert (trial.usage.queries, trial.usage.rate_limit_cost) == (8, 10)


# --- never a short list presented as whole (D3)


@pytest.mark.anyio
async def test_a_failed_page_makes_the_snapshot_partial_and_names_what_failed() -> None:
    answers = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/launchpad"), busy_repo("acme/rocket")),
        "OpenIssues acme/launchpad": issues(issue_node("acme/launchpad#7")),
        "OpenIssues acme/rocket": issues(
            issue_node("acme/rocket#1"), total=3, cursor="cursor-issues-1"
        ),
        "OpenIssues acme/rocket after=cursor-issues-1": failed(
            "gh: HTTP 502: Bad Gateway (https://api.github.com/graphql)\nmore lines\n"
        ),  # every time it is asked: the one more try fails too
        "OpenPulls acme/rocket": pulls(pull_node("acme/rocket#5")),
    }
    data, collection, gh = await collected(answers)
    assert not collection.complete
    assert problems(collection) == [
        ("acme/rocket", "open issues: GitHub had a server error (HTTP 502)")
    ]
    assert gh.keys.count("OpenIssues acme/rocket after=cursor-issues-1") == 2  # and no third
    # The page before it, the rest of the repo and the other repo are still collected.
    assert [issue.ref for issue in data.issues] == ["acme/launchpad#7", "acme/rocket#1"]
    assert [pull.ref for pull in data.pulls] == ["acme/rocket#5"]
    assert gh.keys[-1] == "RecentPulls acme/rocket"


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (issues(issue_node("acme/rocket#1"), total=3), "open issues: GitHub counted 3, sent 1"),
        # A node GitHub will not show arrives as null: it is counted, and missing.
        (
            body(repository={"issues": page([issue_node("acme/rocket#1"), None])}),
            "open issues: GitHub counted 2, sent 1",
        ),
        # It says there is more and gives no way to ask for it.
        (
            body(
                repository={
                    "issues": {
                        "totalCount": 2,
                        "pageInfo": {"hasNextPage": True, "endCursor": None},
                        "nodes": [issue_node("acme/rocket#1")],
                    }
                }
            ),
            "open issues: GitHub counted 2, sent 1",
        ),
        (body(repository=None), "open issues: not found"),
        (failed("", {"message": "Bad credentials"}), "open issues: gh exited 1"),
        (
            CommandError("gh did not finish in 60 s"),
            "open issues: gh did not finish in 60 s",
        ),
        (
            failed(
                "gh: Something went wrong while executing your query.",
                {
                    "data": {"repository": {"issues": page([issue_node("acme/rocket#1")])}},
                    "errors": [{"type": "INTERNAL", "message": "Something went wrong."}],
                },
            ),
            "open issues: GitHub answered an error of type INTERNAL",
        ),
    ],
)
@pytest.mark.anyio
async def test_fewer_items_than_github_counted_is_an_error_never_a_whole_list(
    answer: Answer, message: str
) -> None:
    data, collection, _ = await collected(one_repo() | {"OpenIssues acme/rocket": answer})
    assert not collection.complete
    assert problems(collection) == [("acme/rocket", message)]
    assert [repo.repo for repo in data.repos] == ["acme/rocket"]


@pytest.mark.anyio
async def test_an_item_withheld_before_the_window_closes_is_an_error() -> None:
    """The merged and closed PRs stop early, so no count catches a null among them."""
    answers = one_repo() | {
        "RecentPulls acme/rocket": body(
            repository={
                "pullRequests": page(
                    [
                        pull_node("acme/rocket#7", state="MERGED", ended_at=IN_WINDOW),
                        None,
                        pull_node("acme/rocket#9", state="CLOSED", ended_at=LONG_AGO)
                        | {"updatedAt": LONG_AGO},
                        None,  # after the first one outside the window: not asked for
                    ],
                    total=40,
                    cursor="cursor-pulls-1",
                )
            }
        )
    }
    data, collection, gh = await collected(answers)
    assert problems(collection) == [
        ("acme/rocket", "merged and closed PRs: GitHub withheld 1 of the items listed")
    ]
    assert not collection.complete
    assert [pull.ref for pull in data.pulls] == ["acme/rocket#7"]
    assert "RecentPulls acme/rocket after=cursor-pulls-1" not in gh.keys


@pytest.mark.anyio
async def test_an_item_withheld_after_the_window_closed_is_not_missed() -> None:
    answers = one_repo() | {
        "RecentPulls acme/rocket": body(
            repository={
                "pullRequests": page(
                    [
                        pull_node("acme/rocket#7", state="MERGED", ended_at=IN_WINDOW),
                        pull_node("acme/rocket#9", state="CLOSED", ended_at=LONG_AGO)
                        | {"updatedAt": LONG_AGO},
                        None,
                    ],
                    total=40,
                    cursor="cursor-pulls-1",
                )
            }
        )
    }
    data, collection, _ = await collected(answers)
    assert collection.complete
    assert [pull.ref for pull in data.pulls] == ["acme/rocket#7"]


@pytest.mark.parametrize(
    ("latest", "key", "connection", "message"),
    [
        ("latestIssue", "ClosedIssues acme/rocket", "issues", "closed issues"),
        (
            "latestPull",
            "RecentPulls acme/rocket",
            "pullRequests",
            "merged and closed PRs",
        ),
    ],
)
@pytest.mark.anyio
async def test_a_withheld_latest_item_counts_as_activity(
    latest: str, key: str, connection: str, message: str
) -> None:
    """Nothing open and no push: only the latest item could say the repo is active, and it is
    null. The repo is detailed all the same, and what is missing there makes it partial."""
    idle = repo_node("acme/rocket", pushed_at=LONG_AGO) | {latest: {"nodes": [None]}}
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(idle),
        key: body(repository={connection: page([None])}),
    }
    data, collection, gh = await collected(answers)
    assert key in gh.keys
    assert problems(collection) == [("acme/rocket", f"{message}: GitHub counted 1, sent 0")]
    assert not collection.complete
    assert [repo.repo for repo in data.repos] == ["acme/rocket"]


# --- an item's nested lists are paged for the item that overflows


@pytest.mark.parametrize(
    ("field", "query", "nodes", "attribute", "expected"),
    [
        (
            "labels",
            "IssueLabels",
            [{"name": "kind:build"}, {"name": "area:engine"}, {"name": "size:small"}],
            "labels",
            ["kind:build", "area:engine", "size:small"],
        ),
        (
            "assignees",
            "IssueAssignees",
            [
                {"login": "ada-example"},
                {"login": "grace-example"},
                {"login": "alan-example"},
            ],
            "assignees",
            ["ada-example", "grace-example", "alan-example"],
        ),
        (
            "blockedBy",
            "IssueBlockedBy",
            [item("acme/rocket#2"), item("acme/launchpad#8"), item("acme/rocket#4")],
            "blocked_by",
            ["acme/rocket#2", "acme/launchpad#8", "acme/rocket#4"],
        ),
    ],
)
@pytest.mark.anyio
async def test_an_issues_list_longer_than_its_page_is_paged_to_its_end(
    field: str, query: str, nodes: list[Json], attribute: str, expected: list[str]
) -> None:
    short = issue_node("acme/rocket#1") | {field: page(nodes[:1], total=3)}
    answers = one_repo() | {
        "OpenIssues acme/rocket": issues(short, issue_node("acme/rocket#2")),
        f"{query} acme/rocket#1": issue_list(
            field, page(nodes[:2], total=3, cursor="cursor-list-1")
        ),
        f"{query} acme/rocket#1 after=cursor-list-1": issue_list(field, page(nodes[2:], total=3)),
    }
    data, collection, gh = await collected(answers)
    assert (collection.complete, collection.errors) == (True, ())
    first, second = data.issues
    assert getattr(first, attribute) == expected
    assert getattr(second, attribute) == []
    # Only the list that overflowed, and only for the item it overflowed on.
    assert [key for key in gh.keys if key.startswith("Issue")] == [
        f"{query} acme/rocket#1",
        f"{query} acme/rocket#1 after=cursor-list-1",
    ]


@pytest.mark.anyio
async def test_a_pulls_closing_issues_longer_than_their_page_are_paged_to_their_end() -> None:
    closes = [f"acme/rocket#{number}" for number in range(1, 4)]
    short = pull_node("acme/rocket#5") | {
        "closingIssuesReferences": page([item(closes[0])], total=3)
    }
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(short),
        "PullClosingIssues acme/rocket#5": pull_list(
            "closingIssuesReferences",
            page([item(ref) for ref in closes[:2]], total=3, cursor="cursor-list-1"),
        ),
        "PullClosingIssues acme/rocket#5 after=cursor-list-1": pull_list(
            "closingIssuesReferences", page([item(closes[2])], total=3)
        ),
    }
    data, collection, gh = await collected(answers)
    assert (collection.complete, collection.errors) == (True, ())
    assert [pull.closes for pull in data.pulls] == [closes]
    assert not [key for key in gh.keys if key.startswith("PullChecks")]


@pytest.mark.anyio
async def test_a_pull_with_more_than_a_page_of_checks_gets_its_state_from_all_of_them() -> None:
    """The first 100 pass and the 101st fails: the PR is failing, and the snapshot complete."""
    passing = [check_run(f"shard-{number}", "SUCCESS") for number in range(100)]
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(
            pull_node("acme/rocket#5", checks=passing, checks_total=101),
            pull_node("acme/rocket#6", checks=[check_run("lint", "SUCCESS")]),
        ),
        "PullChecks acme/rocket#5": pull_list(
            "contexts", page(passing, total=101, cursor="cursor-checks-1")
        ),
        "PullChecks acme/rocket#5 after=cursor-checks-1": pull_list(
            "contexts", page([check_run("deploy", "FAILURE")], total=101)
        ),
    }
    data, collection, gh = await collected(answers)
    assert (collection.complete, collection.errors) == (True, ())
    assert [(pull.checks.state, pull.checks.failing) for pull in data.pulls] == [
        ("failing", ["deploy"]),
        ("passing", []),
    ]
    assert [key for key in gh.keys if key.startswith("Pull")] == [
        "PullChecks acme/rocket#5",
        "PullChecks acme/rocket#5 after=cursor-checks-1",
    ]


def refused_checks(pull: Json, state: str, total: int = 2) -> Json:
    """The PR as GitHub answers a token without the Checks permission: each check is null."""
    sent = min(total, 100)
    contexts = page([None] * sent, total=total)
    return {**pull, "statusCheckRollup": {"state": state, "contexts": contexts}}


def refusal(position: int, *path: str) -> Json:
    where = ["repository", "pullRequests", "nodes", position, *path, 0]
    return {"type": "FORBIDDEN", "message": HOSTILE_MESSAGE, "path": where}


CHECKS_PATH = ("statusCheckRollup", "contexts", "nodes")


@pytest.mark.parametrize("returncode", [0, 1])  # the API's client, and `gh`, which exits 1
@pytest.mark.anyio
async def test_checks_github_will_not_show_leave_the_pull_with_the_state_of_them_all(
    returncode: int,
) -> None:
    states = ["SUCCESS", "FAILURE", "ERROR", "PENDING", "EXPECTED"]
    nodes = [
        refused_checks(pull_node(f"acme/rocket#{number}"), state, total=number * 25)
        for number, state in enumerate(states, start=1)
    ]
    answer = pulls(*nodes) | {"errors": [refusal(number, *CHECKS_PATH) for number in range(5)]}
    answers = one_repo() | {
        "OpenPulls acme/rocket": CommandResult(
            returncode=returncode, stdout=json.dumps(answer), stderr="gh: refused"
        )
    }
    data, collection, gh = await collected(answers)
    assert (collection.complete, collection.errors) == (True, ())
    unnamed = ["(names not readable with this token)"]
    assert {pull.ref: (pull.checks.state, pull.checks.failing) for pull in data.pulls} == {
        "acme/rocket#1": ("passing", []),
        "acme/rocket#2": ("failing", unnamed),
        "acme/rocket#3": ("failing", unnamed),
        "acme/rocket#4": ("pending", []),
        "acme/rocket#5": ("pending", []),  # 125 checks: not asked for again, to be refused again
    }
    assert not [key for key in gh.keys if key.startswith("PullChecks")]


@pytest.mark.parametrize(
    ("state", "shown", "checks"),
    [
        ("SUCCESS", "SUCCESS", ("passing", [])),
        ("PENDING", "SUCCESS", ("pending", [])),
        ("FAILURE", "SUCCESS", ("failing", ["(names not readable with this token)"])),
        ("FAILURE", "FAILURE", ("failing", ["ci/example"])),
        ("SOMETHING_NEW", "SUCCESS", ("pending", [])),  # never passing on a word not known
    ],
)
@pytest.mark.anyio
async def test_a_commit_status_is_still_read_beside_checks_github_will_not_show(
    state: str, shown: str, checks: tuple[str, list[str]]
) -> None:
    node = pull_node("acme/rocket#1")
    contexts = page([None, status_context("ci/example", shown)], total=2)
    node = {**node, "statusCheckRollup": {"state": state, "contexts": contexts}}
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(node) | {"errors": [refusal(0, *CHECKS_PATH)]}
    }
    data, collection, gh = await collected(answers)
    assert (collection.complete, collection.errors) == (True, ())
    assert [(pull.checks.state, pull.checks.failing) for pull in data.pulls] == [checks]
    assert not [key for key in gh.keys if key.startswith("PullChecks")]


@pytest.mark.anyio
async def test_a_refusal_of_anything_but_a_check_still_refuses_the_page() -> None:
    node = refused_checks(pull_node("acme/rocket#1"), "SUCCESS")
    answer = pulls(node) | {
        "errors": [refusal(0, *CHECKS_PATH), refusal(0, "closingIssuesReferences", "nodes")]
    }
    answers = one_repo() | {"OpenPulls acme/rocket": answer}
    data, collection, _ = await collected(answers)
    assert data.pulls == []
    assert [error.message for error in collection.errors] == ["open PRs: GitHub refused access"]


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (failed("gh: HTTP 404: Not Found"), "PR #5: checks: not found"),
        (body(repository={"pullRequest": None}), "PR #5: checks: not found"),
        # A check GitHub will not show arrives as null: the list is still not whole.
        (
            pull_list("contexts", page([check_run("lint", "SUCCESS"), None], total=2)),
            "PR #5: checks: GitHub counted 2, sent 1",
        ),
    ],
)
@pytest.mark.anyio
async def test_a_nested_list_that_cannot_be_read_whole_is_an_error(
    answer: Answer, message: str
) -> None:
    """The item is kept with the page that came with it, and the snapshot is partial."""
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(
            pull_node("acme/rocket#5", checks=[check_run("lint", "SUCCESS")], checks_total=2)
        ),
        "PullChecks acme/rocket#5": answer,
    }
    data, collection, _ = await collected(answers)
    assert problems(collection) == [("acme/rocket", message)]
    assert not collection.complete
    # Not ``passing``: the check that was not read may be the failing one.
    assert [(pull.ref, pull.checks.state) for pull in data.pulls] == [("acme/rocket#5", "pending")]


@pytest.mark.parametrize(
    ("nested", "message"),
    [
        (failed("gh: HTTP 502: Bad Gateway"), "GitHub had a server error (HTTP 502)"),
        (CommandError("gh did not finish in 60 s"), "gh did not finish in 60 s"),
    ],
)
@pytest.mark.anyio
async def test_a_pull_whose_checks_could_not_be_read_whole_is_not_sent_as_passing(
    nested: Answer, message: str
) -> None:
    """101 checks, the last one failing, and the read of the whole list fails."""
    passing = [check_run(f"shard-{number}", "SUCCESS") for number in range(100)]
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(
            pull_node("acme/rocket#5", checks=passing, checks_total=101),
            pull_node("acme/rocket#6", checks=[check_run("lint", "SUCCESS")]),
        ),
        "PullChecks acme/rocket#5": nested,
    }
    data, collection, _ = await collected(answers)
    assert problems(collection) == [("acme/rocket", f"PR #5: checks: {message}")]
    assert not collection.complete
    assert [(pull.ref, pull.checks.state, pull.checks.failing) for pull in data.pulls] == [
        ("acme/rocket#5", "pending", []),
        ("acme/rocket#6", "passing", []),
    ]


@pytest.mark.parametrize(
    ("first_page", "state", "failing"),
    [
        # A failure that was seen is a failure, whatever the rest holds.
        ([check_run("lint", "FAILURE"), check_run("unit", "SUCCESS")], "failing", ["lint"]),
        ([check_run("lint", "SUCCESS"), check_run("unit", None, "IN_PROGRESS")], "pending", []),
        # Every check of the page withheld: there are checks, so not ``none`` either.
        ([None, None], "pending", []),
    ],
)
@pytest.mark.anyio
async def test_checks_read_in_part_say_what_was_seen_and_never_that_all_pass(
    first_page: list[Json | None], state: str, failing: list[str]
) -> None:
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(
            pull_node("acme/rocket#5", checks=first_page, checks_total=3)
        ),
        "PullChecks acme/rocket#5": failed("gh: HTTP 404: Not Found"),
    }
    data, collection, _ = await collected(answers)
    assert not collection.complete
    assert [(pull.checks.state, pull.checks.failing) for pull in data.pulls] == [(state, failing)]


@pytest.mark.anyio
async def test_a_normal_cycle_asks_for_no_nested_list() -> None:
    """The recorded cycle overflows nowhere: it costs what it did before nested lists paged."""
    _, _, gh = await collected(recorded())
    nested = (
        "IssueLabels",
        "IssueAssignees",
        "IssueBlockedBy",
        "PullClosingIssues",
        "PullChecks",
    )
    assert not [key for key in gh.keys if key.startswith(nested)]


# --- paging that does not advance ends with an error


@pytest.mark.parametrize(
    ("pages", "message", "asked", "kept"),
    [
        # The third page hands back the first page's cursor: followed, it would never end.
        (
            {
                "OpenIssues acme/rocket": issues(
                    issue_node("acme/rocket#1"), total=9, cursor="cursor-a"
                ),
                "OpenIssues acme/rocket after=cursor-a": issues(
                    issue_node("acme/rocket#2"), total=9, cursor="cursor-b"
                ),
                "OpenIssues acme/rocket after=cursor-b": issues(
                    issue_node("acme/rocket#3"), total=9, cursor="cursor-a"
                ),
            },
            "open issues: GitHub sent the same cursor twice",
            3,
            3,
        ),
        # A page that points at itself.
        (
            {
                "OpenIssues acme/rocket": issues(
                    issue_node("acme/rocket#1"), total=9, cursor="cursor-a"
                ),
                "OpenIssues acme/rocket after=cursor-a": issues(
                    issue_node("acme/rocket#2"), total=9, cursor="cursor-a"
                ),
            },
            "open issues: GitHub sent the same cursor twice",
            2,
            2,
        ),
        # A page that adds nothing and says there is more.
        (
            {
                "OpenIssues acme/rocket": issues(
                    issue_node("acme/rocket#1"), total=2, cursor="cursor-a"
                ),
                "OpenIssues acme/rocket after=cursor-a": issues(total=2, cursor="cursor-b"),
            },
            "open issues: GitHub sent a page with nothing in it and said there is more",
            2,
            1,
        ),
        # More items than GitHub counted, with more still to come.
        (
            {
                "OpenIssues acme/rocket": issues(
                    issue_node("acme/rocket#1"), total=1, cursor="cursor-a"
                ),
                "OpenIssues acme/rocket after=cursor-a": issues(
                    issue_node("acme/rocket#2"), total=1, cursor="cursor-b"
                ),
            },
            "open issues: GitHub counted 1, sent more",
            2,
            2,
        ),
    ],
)
@pytest.mark.anyio
async def test_paging_that_does_not_advance_stops_with_an_error(
    pages: dict[str, Answer], message: str, asked: int, kept: int
) -> None:
    data, collection, gh = await collected(one_repo() | pages)
    assert problems(collection) == [("acme/rocket", message)]
    assert not collection.complete
    assert len([key for key in gh.keys if key.startswith("OpenIssues")]) == asked
    assert len(data.issues) == kept


class Endless(FakeGh):
    """A ``gh`` whose list of open issues never ends: each page names a next one, for ever."""

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        if "query=" + queries.OPEN_ISSUES in argv:
            number = len(self.keys) + 1
            self.answers[_open_issues_key(argv)] = issues(
                issue_node(f"acme/rocket#{number}"), total=10**9, cursor=f"cursor-{number}"
            )
        return await super().run(argv, timeout_s=timeout_s)


def _open_issues_key(argv: Sequence[str]) -> str:
    after = [pair.partition("=")[2] for pair in argv if pair.startswith("after=")]
    return "OpenIssues acme/rocket" + (f" after={after[0]}" if after else "")


@pytest.mark.anyio
async def test_a_list_that_never_ends_stops_after_a_fixed_number_of_pages() -> None:
    gh = Endless(one_repo())
    source = build_source(clock=FixedClock(), runner=gh)
    collection = await source.collect(config())
    assert isinstance(collection, Collection)
    assert isinstance(collection.data, GithubData)
    assert problems(collection) == [
        ("acme/rocket", f"open issues: stopped after {MAX_PAGES} pages, with more to read")
    ]
    assert not collection.complete
    assert len([key for key in gh.keys if key.startswith("OpenIssues")]) == MAX_PAGES
    assert len(collection.data.issues) == MAX_PAGES  # what was read is still sent
    assert gh.keys[-1] == "RecentPulls acme/rocket"  # and the cycle went on to the rest


@pytest.mark.anyio
async def test_a_list_that_ends_on_its_last_allowed_page_is_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(github, "MAX_PAGES", 2)
    answers = one_repo() | {
        "OpenIssues acme/rocket": issues(issue_node("acme/rocket#1"), total=2, cursor="cursor-a"),
        "OpenIssues acme/rocket after=cursor-a": issues(issue_node("acme/rocket#2"), total=2),
    }
    data, collection, _ = await collected(answers)
    assert (collection.complete, collection.errors) == (True, ())
    assert [issue.ref for issue in data.issues] == ["acme/rocket#1", "acme/rocket#2"]


# --- what gh says on stderr never reaches the snapshot

HOSTILE = (
    "gh: open /invented/place/hosts.yml: permission denied\n"
    "<script>alert(1)</script> an invented credential, acme/hidden-repo\n"
)


@pytest.mark.anyio
async def test_gh_stderr_never_reaches_the_snapshots_errors() -> None:
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(
            repo_node("acme/ideas", open_issues=1, branch=None),
            busy_repo("acme/rocket"),
        ),
        "GET repos/acme/ideas": failed(HOSTILE),
        "Milestones acme/rocket": failed(HOSTILE),
        "OpenIssues acme/rocket": failed(HOSTILE, {"data": None}),
        "OpenPulls acme/rocket": failed(HOSTILE + "gh: HTTP 418: I'm a teapot"),
    }
    _, collection, _ = await collected(answers)
    assert problems(collection) == [
        ("acme/ideas", "default branch: gh exited 1"),
        ("acme/rocket", "milestones: gh exited 1"),
        ("acme/rocket", "open issues: gh exited 1"),
        ("acme/rocket", "open PRs: GitHub answered HTTP 418"),
    ]


HOSTILE_MESSAGE = (
    "Could not resolve to a Repository with the name 'acme/hidden-repo'. "
    "<script>alert(1)</script> /invented/place/hosts.yml an invented credential"
)
"""What a GraphQL error's ``message`` may hold: GitHub wrote it, about anything it likes."""


def graphql_errors(*errors: Json) -> CommandResult:
    """``gh`` exiting 1 on a GraphQL answer that carries ``errors``, its stderr hostile too."""
    return failed(HOSTILE, {"data": None, "errors": list(errors)})


@pytest.mark.parametrize(
    ("errors", "message"),
    [
        ([{"type": "NOT_FOUND", "message": HOSTILE_MESSAGE}], "not found"),
        ([{"type": "FORBIDDEN", "message": HOSTILE_MESSAGE}], "GitHub refused access"),
        (
            [{"type": "INSUFFICIENT_SCOPES", "message": HOSTILE_MESSAGE}],
            "gh's sign-in lacks a scope the query needs",
        ),
        (
            [{"type": "MAX_NODE_LIMIT_EXCEEDED", "message": HOSTILE_MESSAGE}],
            "the query asks for more than GitHub's node limit",
        ),
        # A type not known here is named, as it is only capitals and underscores.
        (
            [{"type": "SOMETHING_NEW", "message": HOSTILE_MESSAGE}],
            "GitHub answered an error of type SOMETHING_NEW",
        ),
        ([{"type": "A" * 40, "message": "x"}], f"GitHub answered an error of type {'A' * 40}"),
        # One that is anything else is not: too long, other characters, empty, absent.
        ([{"type": "A" * 41, "message": "x"}], "GitHub answered an error of no known type"),
        (
            [{"type": "<script>alert(1)</script>", "message": HOSTILE_MESSAGE}],
            "GitHub answered an error of no known type",
        ),
        (
            [{"type": "NOT_FOUND\n/invented/place", "message": "x"}],
            "GitHub answered an error of no known type",
        ),
        ([{"type": "not_found", "message": "x"}], "GitHub answered an error of no known type"),
        ([{"type": "", "message": HOSTILE_MESSAGE}], "GitHub answered an error of no known type"),
        ([{"message": HOSTILE_MESSAGE}], "GitHub answered an error of no known type"),
        ([{}], "GitHub answered an error of no known type"),
        # Each reason once, in the order met.
        (
            [
                {"type": "NOT_FOUND", "message": HOSTILE_MESSAGE},
                {"type": "FORBIDDEN", "message": HOSTILE_MESSAGE},
                {"type": "NOT_FOUND", "message": "another"},
            ],
            "not found; GitHub refused access",
        ),
        # However many errors come, three reasons are told and the rest counted.
        (
            [{"type": f"TYPE_{letter}", "message": HOSTILE_MESSAGE} for letter in "ABCDEFG"],
            (
                "GitHub answered an error of type TYPE_A; "
                "GitHub answered an error of type TYPE_B; "
                "GitHub answered an error of type TYPE_C; and 4 more"
            ),
        ),
    ],
)
@pytest.mark.anyio
async def test_a_graphql_errors_message_never_reaches_the_snapshots_errors(
    errors: list[Json], message: str
) -> None:
    answers = one_repo() | {"OpenIssues acme/rocket": graphql_errors(*errors)}
    _, collection, _ = await collected(answers)
    assert problems(collection) == [("acme/rocket", f"open issues: {message}")]
    sent = json.dumps([error.model_dump() for error in collection.errors])
    for leaked in ("hidden-repo", "script", "invented", "credential", "another"):
        assert leaked not in sent


@pytest.mark.anyio
async def test_a_graphql_errors_message_is_not_in_the_reason_a_cycle_fails_for_either() -> None:
    """No repo could be listed at all: the source's own error is built from the same words."""
    gh = FakeGh(
        {"OwnerRepos acme": graphql_errors({"type": "NOT_FOUND", "message": HOSTILE_MESSAGE})}
    )
    with pytest.raises(SourceError) as raised:
        await build_source(clock=FixedClock(), runner=gh).collect(config())
    assert str(raised.value) == "acme: repos: not found"


@pytest.mark.parametrize(
    "error",
    [
        {"type": "RATE_LIMITED", "message": HOSTILE_MESSAGE},
        # No type, as a secondary limit may come: told apart by its message, which is not kept.
        {"message": "You have exceeded a secondary rate limit. " + HOSTILE_MESSAGE},
    ],
)
@pytest.mark.anyio
async def test_a_rate_limit_error_stops_the_cycle_in_fixed_words(error: Json) -> None:
    answers = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/launchpad"), busy_repo("acme/rocket")),
        "RecentPulls acme/launchpad": graphql_errors(error),
    }
    skipped, gh = await collect(answers)
    assert isinstance(skipped, Skipped)
    # Fixed words: nothing of GitHub's message is in the reason.
    assert skipped.reason == (
        f"rate limit: GitHub refused a query, before any repo had been read in detail; {KEPT}"
    )
    assert gh.keys[-1] == "RecentPulls acme/launchpad"


@pytest.mark.anyio
async def test_gh_stderr_is_not_in_the_reason_a_cycle_fails_for_either() -> None:
    gh = FakeGh({"GET rate_limit": failed(HOSTILE)})
    with pytest.raises(SourceError) as raised:
        await build_source(clock=FixedClock(), runner=gh).collect(config())
    assert str(raised.value) == "gh api rate_limit failed: gh exited 1"


@pytest.mark.parametrize(
    ("stderr", "text"),
    [
        (
            "gh: HTTP 502: Bad Gateway (https://api.github.com/graphql)",
            "GitHub had a server error (HTTP 502)",
        ),
        (
            "gh: HTTP 401: Bad credentials (https://api.github.com/graphql)",
            "gh is not signed in",
        ),
        (
            "To get started with GitHub CLI, please run:  gh auth login",
            "gh is not signed in",
        ),
        (
            "gh: Resource not accessible by integration (HTTP 403)",
            "GitHub refused access",
        ),
        (
            "gh: API rate limit exceeded for user ID 1. (HTTP 403)",
            "GitHub's rate limit was reached",
        ),
        (
            "gh: You have exceeded a secondary rate limit",
            "GitHub's rate limit was reached",
        ),
        ("gh: Not Found (HTTP 404)", "not found"),
        # GitHub answered, whatever the status is called: "Gateway Timeout" is no lost connection.
        (
            "gh: HTTP 504: Gateway Timeout (https://api.github.com/graphql)",
            "GitHub had a server error (HTTP 504)",
        ),
        ("gh: HTTP 504: 504 Gateway Time-out", "GitHub had a server error (HTTP 504)"),
        ("gh: Gateway Timeout (HTTP 504)", "GitHub had a server error (HTTP 504)"),
        ("gh: HTTP 408: Request Timeout", "GitHub answered HTTP 408"),
        ("error connecting to api.github.com", "GitHub could not be reached"),
        (
            'Post "https://api.github.com/graphql": net/http: TLS handshake timeout',
            "GitHub could not be reached",
        ),
        ("dial tcp: lookup api.github.com: i/o timeout", "GitHub could not be reached"),
        ("gh: HTTP 422: Unprocessable", "GitHub answered HTTP 422"),
        ("something nobody has seen before", "gh exited 3"),
        ("", "gh exited 3"),
    ],
)
def test_a_known_gh_failure_is_named_in_fixed_words(stderr: str, text: str) -> None:
    assert failure(CommandResult(returncode=3, stdout="", stderr=stderr)) == text


# --- odd answers


@pytest.mark.parametrize(
    ("key", "answer", "message"),
    [
        (
            "OpenIssues acme/rocket",
            issues(issue_node("acme/rocket#1", updated_at="2025-12-30T10:00:00")),
            "open issues: an answer that is not the data asked for: ",
        ),
        # On the path that compares it with the window's start, where it used to raise.
        (
            "RecentPulls acme/rocket",
            pulls(
                pull_node(
                    "acme/rocket#7",
                    state="MERGED",
                    ended_at=IN_WINDOW,
                    updated_at="2025-12-30T10:00:00",
                )
            ),
            "merged and closed PRs: an answer that is not the data asked for: ",
        ),
    ],
)
@pytest.mark.anyio
async def test_a_timestamp_without_a_time_zone_is_a_validation_error_not_a_crash(
    key: str, answer: Answer, message: str
) -> None:
    _, collection, _ = await collected(one_repo() | {key: answer})
    [(target, problem)] = problems(collection)
    assert target == "acme/rocket"
    assert problem.startswith(message)
    assert problem.endswith("updatedAt: Input should have timezone info")
    assert not collection.complete


@pytest.mark.anyio
async def test_one_malformed_repo_is_skipped_and_recorded_not_the_owners_whole_listing() -> None:
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(
            busy_repo("acme/launchpad"),
            {"nameWithOwner": "acme/broken", "url": 7},
            repo_node("acme/silo", open_issues=1, pushed_at="2025-06-01T00:00:00"),
            busy_repo("acme/rocket") | {"nameWithOwner": "<script>alert(1)</script>", "url": None},
            busy_repo("acme/rocket"),
        ),
    }
    data, collection, gh = await collected(answers)
    assert [repo.repo for repo in data.repos] == ["acme/launchpad", "acme/rocket"]
    assert not collection.complete
    assert [(target, message.split(";")[0]) for target, message in problems(collection)] == [
        ("acme", "repo acme/broken: url: Input should be a valid string"),
        ("acme", "repo acme/silo: pushedAt: Input should have timezone info"),
        ("acme", "repo (unnamed): url: Input should be a valid string"),
    ]
    assert "OpenIssues acme/rocket" in gh.keys
    assert not [key for key in gh.keys if "broken" in key or "silo" in key]


# --- a server error is tried once more


@pytest.mark.anyio
async def test_a_server_error_on_a_query_is_tried_once_more() -> None:
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(
            repo_node("acme/ideas", open_issues=1, branch=None),
            busy_repo("acme/rocket"),
        ),
        "GET repos/acme/ideas": InTurn([failed("gh: HTTP 503"), {"default_branch": "trunk"}]),
        "OpenIssues acme/ideas": issues(issue_node("acme/ideas#1")),
        "OpenIssues acme/rocket": InTurn(
            [failed("gh: HTTP 502: Bad Gateway"), issues(issue_node("acme/rocket#1"))]
        ),
    }
    data, collection, gh = await collected(answers)
    assert (collection.complete, collection.errors) == (True, ())
    assert [issue.ref for issue in data.issues] == ["acme/ideas#1", "acme/rocket#1"]
    assert gh.keys.count("OpenIssues acme/rocket") == 2
    assert gh.keys.count("GET repos/acme/ideas") == 2


@pytest.mark.anyio
async def test_a_failure_that_is_not_a_server_error_is_not_tried_again() -> None:
    answers = one_repo() | {
        "OpenIssues acme/rocket": InTurn(
            [failed("gh: HTTP 404: Not Found"), issues(issue_node("acme/rocket#1"))]
        ),
    }
    data, collection, gh = await collected(answers)
    assert problems(collection) == [("acme/rocket", "open issues: not found")]
    assert gh.keys.count("OpenIssues acme/rocket") == 1
    assert data.issues == []


@pytest.mark.anyio
async def test_an_item_the_contract_refuses_is_left_out_and_reported() -> None:
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(
            pull_node("acme/rocket#5", url="https://example.com/acme/rocket/pull/5"),
            pull_node("acme/rocket#6"),
        )
    }
    data, collection, _ = await collected(answers)
    assert [pull.ref for pull in data.pulls] == ["acme/rocket#6"]
    [(target, message)] = problems(collection)
    assert target == "acme/rocket"
    assert message.startswith("PR #5: url: String should match pattern")
    assert "example.com" not in message  # the problem, not the value


@pytest.mark.anyio
async def test_a_repo_a_milestone_or_an_issue_the_contract_refuses_is_reported_too() -> None:
    milestone = {
        "number": 1,
        "title": "First flight",
        "state": "PAUSED",
        "dueOn": None,
        "url": "https://github.com/acme/rocket/milestone/1",
        "openIssues": {"totalCount": 1},
        "closedIssues": {"totalCount": 0},
    }
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(
            busy_repo("acme/rocket"),
            busy_repo("acme/silo") | {"url": "https://example.com/acme/silo"},
        ),
        "Milestones acme/rocket": body(repository={"milestones": page([milestone])}),
        "OpenIssues acme/rocket": issues(
            issue_node("acme/rocket#1") | {"stateReason": "SOMETHING_NEW"}
        ),
    }
    data, collection, gh = await collected(answers)
    assert [message.split(": Input")[0] for _, message in problems(collection)] == [
        "milestone 1: state",
        "issue acme/rocket#1: state_reason",
        "repo: url: String should match pattern '^https://github\\.com/\\S*$'",
    ]
    assert (data.milestones, data.issues) == ([], [])
    assert [repo.repo for repo in data.repos] == ["acme/rocket"]
    assert "OpenIssues acme/silo" not in gh.keys


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (CommandError("gh did not finish in 60 s"), "gh did not finish in 60 s"),
        ({"name": "ideas"}, "default_branch: Field required"),
        (failed(""), "gh exited 1"),
    ],
)
@pytest.mark.anyio
async def test_a_default_branch_that_cannot_be_read_leaves_the_repo_out(
    answer: Answer, message: str
) -> None:
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(repo_node("acme/ideas", open_issues=1, branch=None)),
        "GET repos/acme/ideas": answer,
    }
    data, collection, _ = await collected(answers)
    assert problems(collection) == [("acme/ideas", f"default branch: {message}")]
    assert data.repos == []


@pytest.mark.anyio
async def test_an_epic_whose_children_cannot_be_read_is_an_error() -> None:
    answers = one_repo() | {
        "OpenIssues acme/rocket": issues(issue_node("acme/rocket#1", total=2, completed=2)),
        "SubIssues acme/rocket#1": body(repository={"issue": None}),
    }
    data, collection, _ = await collected(answers)
    assert problems(collection) == [("acme/rocket", "sub-issues of #1: not found")]
    assert [issue.ref for issue in data.issues] == ["acme/rocket#1"]


@pytest.mark.anyio
async def test_a_rate_limited_query_stops_the_cycle_and_it_is_skipped() -> None:
    limited = failed(
        "gh: API rate limit exceeded for user ID 1.",
        {"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded for user ID 1."}]},
    )
    answers = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/launchpad"), busy_repo("acme/rocket")),
        "RecentPulls acme/launchpad": limited,
    }
    skipped, gh = await collect(answers)
    assert isinstance(skipped, Skipped)
    assert skipped.reason == (
        f"rate limit: GitHub refused a query, before any repo had been read in detail; {KEPT}"
    )
    assert gh.keys[-1] == "RecentPulls acme/launchpad"


@pytest.mark.anyio
async def test_an_exhausted_budget_is_reported_with_the_points_left() -> None:
    exhausted = failed(
        "gh: API rate limit exceeded for user ID 1.",
        {
            "data": {"rateLimit": {"cost": 0, "remaining": 0}},
            "errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded."}],
        },
    )
    answers = one_repo() | {"OpenIssues acme/rocket": exhausted}
    skipped, _ = await collect(answers)
    assert isinstance(skipped, Skipped)
    assert skipped.reason == (
        "rate limit: 0 points are left, below the floor of 1000, "
        f"before any repo had been read in detail; {KEPT}"
    )
    assert skipped.usage is not None
    assert skipped.usage.rate_limit_remaining == 0


@pytest.mark.anyio
async def test_an_answer_that_is_not_json_is_an_error() -> None:
    garbled = CommandResult(returncode=0, stdout="<html>", stderr="")
    _, collection, _ = await collected(one_repo() | {"Milestones acme/rocket": garbled})
    [(target, message)] = problems(collection)
    assert target == "acme/rocket"
    assert message.startswith("milestones: an answer that is not the data asked for: ")


@pytest.mark.anyio
async def test_a_repo_or_an_owner_that_cannot_be_read_is_an_error_beside_the_rest() -> None:
    not_found = failed(
        "gh: Could not resolve to a Repository with the name 'acme/gone'.",
        {
            "data": {"repo": None},
            "errors": [
                {
                    "type": "NOT_FOUND",
                    "message": "Could not resolve to a Repository with the name 'acme/gone'.",
                }
            ],
        },
    )
    answers: dict[str, Answer] = {
        "OwnerRepos acme": owner_repos(repo_node("acme/rocket", open_issues=1)),
        "OwnerRepos nobody": body(repositoryOwner=None),
        "RepoCounts acme/gone": not_found,
        "RepoCounts acme/hidden": body(repo=None),
    }
    settings = config(owners=["acme", "nobody"], repos=["acme/gone", "acme/hidden"])
    data, collection, _ = await collected(answers, settings)
    assert problems(collection) == [
        ("nobody", "repos: not found"),
        ("acme/gone", "repo: not found"),
        ("acme/hidden", "repo: not found"),
    ]
    assert [repo.repo for repo in data.repos] == ["acme/rocket"]


# --- when nothing can be collected at all


@pytest.mark.parametrize(
    ("answers", "settings", "message"),
    [
        ({}, config(owners=[]), r"nothing to scan: set owners or repos in the config's \[github\]"),
        (
            {"GET rate_limit": CommandError("gh could not be started: not found")},
            None,
            "gh cannot be run: gh could not be started: not found",
        ),
        (
            {
                "GET rate_limit": failed(
                    "To get started with GitHub CLI, please run:  gh auth login"
                )
            },
            None,
            "gh api rate_limit failed: gh is not signed in",
        ),
        (
            {"GET rate_limit": {"message": "nope"}},
            None,
            "gh api rate_limit answered something else: resources: Field required",
        ),
        (
            {"OwnerRepos acme": failed("gh: HTTP 502: Bad Gateway")},
            None,
            r"acme: repos: GitHub had a server error \(HTTP 502\)",
        ),
    ],
)
@pytest.mark.anyio
async def test_a_source_that_can_collect_nothing_fails_without_crashing_the_run(
    answers: dict[str, Answer],
    settings: CollectorConfig | None,
    message: str,
    loader: StaticLoader,
    sender: RecordingSender,
) -> None:
    gh = FakeGh(answers)
    source = build_source(clock=FixedClock(), runner=gh)
    settings = settings if settings is not None else config()
    with pytest.raises(SourceError, match=message):
        await source.collect(settings)
    loader.config = settings
    service = CollectorService(
        loader=loader, sources=(source,), sender=sender, clock=FixedClock(), collector=COLLECTOR
    )
    report = await service.run()
    assert [result.outcome for result in report.results] == ["failed"]
    assert sender.sent == []


# --- the [github] config section


def test_the_committed_example_has_a_valid_github_section() -> None:
    settings = TomlConfigLoader(EXAMPLE_CONFIG, app_url=LOCAL_RUN).load()
    assert settings.github.model_dump(mode="json") == {
        "owners": ["acme"],
        "repos": ["initech/tps-reports"],
        "interval_s": 900,
        "rate_limit_floor": 1000,
        # Invented names, for the collector service alone (design D20): never a token.
        "tokens": {
            "environment_id": None,
            "environment_name": "example-mission-control",
            "variables": {"acme": "GITHUB_TOKEN_ACME", "initech": "GITHUB_TOKEN_INITECH"},
        },
    }


def test_the_github_section_is_optional(tmp_path: Path) -> None:
    file = tmp_path / "collector.toml"
    file.write_text(MINIMAL_CONFIG)
    github = TomlConfigLoader(file).load().github
    assert (github.owners, github.repos, github.rate_limit_floor) == ((), (), 1000)
    assert github.interval_s == 900  # the slow clock: a cycle spends the shared rate limit


@pytest.mark.parametrize(
    ("section", "problem"),
    [
        ('[github]\nowners = ["acme/rocket"]', "is invalid: github.owners.0: "),
        ('[github]\nrepos = ["rocket"]', "is invalid: github.repos.0: "),
        ("[github]\nrate_limit_floor = -1", "is invalid: github.rate_limit_floor: "),
        ("[github]\ninterval_s = 0", "is invalid: github.interval_s: "),
        ("[github]\nunknown = 1", "github.unknown: Extra inputs are not permitted"),
    ],
)
def test_an_invalid_github_section_is_a_clear_error(
    tmp_path: Path, section: str, problem: str
) -> None:
    file = tmp_path / "collector.toml"
    file.write_text(MINIMAL_CONFIG + section)
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    assert problem in str(raised.value)
