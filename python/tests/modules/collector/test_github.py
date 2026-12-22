"""The ``github`` source and its ``[github]`` config section.

This file is the GitHub collector stream's (S2), and no other test file names this source. The
source runs over ``FakeGh`` (``github_fake.py``): recorded answers in the live API's shape with
invented names (``github_responses.json``), and answers built for one case at a time. The clock
says 2026-01-02T03:04:05Z, so the 14-day window opens at 2025-12-19T03:04:05Z.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.adapters.github import (
    build_source,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    ConfigError,
    SourceError,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
    GithubSnapshot,
)
from tests.conftest import FixedClock, Json, example
from tests.modules.collector.conftest import COLLECTOR, EXAMPLE_CONFIG, LOCAL_RUN, MINIMAL_CONFIG
from tests.modules.collector.fakes import (
    RecordingSender,
    StaticLoader,
)
from tests.modules.collector.github_fake import (
    Answer,
    FakeGh,
    body,
    busy_repo,
    check_run,
    failed,
    issue_node,
    issues,
    owner_repos,
    page,
    pull_node,
    pulls,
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
) -> tuple[Collection | None, FakeGh]:
    gh = FakeGh(answers, remaining=remaining)
    source = build_source(clock=FixedClock(), runner=gh)
    return await source.collect(settings if settings is not None else config()), gh


async def collected(
    answers: Mapping[str, Answer], settings: CollectorConfig | None = None
) -> tuple[GithubData, Collection, FakeGh]:
    collection, gh = await collect(answers, settings)
    assert collection is not None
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
    assert problems(collection) == [("acme/notes", "default branch: gh: Not Found (HTTP 404)")]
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
        assert collection is not None
        return
    assert collection is None
    assert gh.keys == ["GET rate_limit"]  # the look costs nothing; nothing else was asked
    [entry] = logs
    assert (entry["event"], entry["rate_limit_remaining"]) == ("github_cycle_skipped", remaining)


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
    assert [(result.outcome, result.detail) for result in report.results] == [("skipped", None)]
    assert report.ok
    assert sender.sent == []


@pytest.mark.anyio
async def test_a_cycle_that_reaches_the_floor_stops_there_and_is_sent_as_partial() -> None:
    answers = {
        "OwnerRepos acme": owner_repos(
            repo_node("acme/launchpad", open_issues=1, open_pulls=1, issue_updated_at=IN_WINDOW)
            | {"latestPull": {"nodes": [{"updatedAt": IN_WINDOW}]}},
            busy_repo("acme/rocket"),
            busy_repo("acme/silo"),
        ),
        "OpenIssues acme/launchpad": issues(issue_node("acme/launchpad#1"), remaining=998, cost=3),
    }
    data, collection, gh = await collected(answers)
    reason = "rate limit: 998 points are left, below the floor of 1000; not collected this cycle"
    assert problems(collection) == [
        ("acme/launchpad", f"closed issues: {reason}"),
        ("acme/launchpad", f"open PRs: {reason}"),
        ("acme/launchpad", f"merged and closed PRs: {reason}"),
        ("acme/rocket", reason),
        ("acme/silo", reason),
    ]
    assert not collection.complete
    assert gh.keys[-1] == "OpenIssues acme/launchpad"  # no query after the floor was reached
    # What was read is still sent, and every repo is still listed.
    assert [issue.ref for issue in data.issues] == ["acme/launchpad#1"]
    assert len(data.repos) == 3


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
        ),
        "OpenPulls acme/rocket": pulls(pull_node("acme/rocket#5")),
    }
    data, collection, gh = await collected(answers)
    assert not collection.complete
    assert problems(collection) == [
        ("acme/rocket", "open issues: gh: HTTP 502: Bad Gateway (https://api.github.com/graphql)")
    ]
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
        (
            issues(issue_node("acme/rocket#1", labels=page([{"name": "kind:build"}], total=60))),
            "issue acme/rocket#1: more labels than sent",
        ),
        (body(repository=None), "open issues: not found"),
        (failed("", {"message": "Bad credentials"}), "open issues: gh exited 1 with no data"),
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
            "open issues: Something went wrong.",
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
async def test_a_pull_with_more_checks_than_sent_is_an_error() -> None:
    answers = one_repo() | {
        "OpenPulls acme/rocket": pulls(
            pull_node("acme/rocket#5", checks=[check_run("lint", "SUCCESS")], checks_total=140)
        )
    }
    data, collection, _ = await collected(answers)
    assert problems(collection) == [("acme/rocket", "PR #5: more checks than sent")]
    assert [pull.ref for pull in data.pulls] == ["acme/rocket#5"]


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
async def test_a_rate_limited_query_stops_the_cycle_and_is_sent_as_partial() -> None:
    limited = failed(
        "gh: API rate limit exceeded for user ID 1.",
        {"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded for user ID 1."}]},
    )
    answers = {
        "OwnerRepos acme": owner_repos(busy_repo("acme/launchpad"), busy_repo("acme/rocket")),
        "RecentPulls acme/launchpad": limited,
    }
    _, collection, gh = await collected(answers)
    assert not collection.complete
    assert problems(collection) == [
        ("acme/launchpad", "merged and closed PRs: API rate limit exceeded for user ID 1."),
        ("acme/rocket", "rate limit: GitHub refused a query; not collected this cycle"),
    ]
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
    _, collection, _ = await collected(answers)
    reason = "rate limit: 0 points are left, below the floor of 1000; not collected this cycle"
    assert problems(collection) == [
        ("acme/rocket", "open issues: API rate limit exceeded."),
        ("acme/rocket", f"closed issues: {reason}"),
        ("acme/rocket", f"open PRs: {reason}"),
        ("acme/rocket", f"merged and closed PRs: {reason}"),
    ]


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
        ("acme/gone", "repo: Could not resolve to a Repository with the name 'acme/gone'."),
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
            "gh api rate_limit failed: To get started with GitHub CLI, please run:  gh auth login",
        ),
        (
            {"GET rate_limit": {"message": "nope"}},
            None,
            "gh api rate_limit answered something else: resources: Field required",
        ),
        (
            {"OwnerRepos acme": failed("gh: HTTP 502: Bad Gateway")},
            None,
            "acme: repos: gh: HTTP 502: Bad Gateway",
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
