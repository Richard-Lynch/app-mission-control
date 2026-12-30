"""The committed examples (``contract/examples/``): each is its model, and they agree."""

import json

import pytest
from pydantic import BaseModel, ValidationError

from app_mission_control.modules.snapshots.ports.models import (
    LIVE_STATES,
    GithubSnapshot,
    SessionsSnapshot,
    SystemSnapshot,
)
from app_mission_control.modules.workstreams.domain.models import (
    AttentionItem,
    IssueNode,
    MilestonesResponse,
    OverviewResponse,
    PullsResponse,
    SessionNode,
    SessionsResponse,
    SystemResponse,
    WorkstreamResponse,
)
from tests.conftest import EXAMPLES, example

MODELS: dict[str, type[BaseModel]] = {
    "snapshot-github": GithubSnapshot,
    "snapshot-sessions": SessionsSnapshot,
    "snapshot-system": SystemSnapshot,
    "read-overview": OverviewResponse,
    "read-workstream": WorkstreamResponse,
    "read-sessions": SessionsResponse,
    "read-milestones": MilestonesResponse,
    "read-pulls": PullsResponse,
    "read-system": SystemResponse,
}
NOW = "2026-01-01T12:01:00Z"  # when the read examples were answered (contract/PURPOSE.md)
EPIC = "acme/rocket#1"
FORK_PULL = "acme/launchpad#10"  # merged from a fork's `main`, closing an issue of the epic
ON_MAIN = "33333333-3333-4333-8333-333333333333"  # a session on `main` of acme/launchpad

GITHUB = GithubSnapshot.model_validate(example("snapshot-github"))
SESSIONS = SessionsSnapshot.model_validate(example("snapshot-sessions"))
OVERVIEW = OverviewResponse.model_validate(example("read-overview"))
WORKSTREAM = WorkstreamResponse.model_validate(example("read-workstream"))
TEAMS = SessionsResponse.model_validate(example("read-sessions"))
MILESTONES = MilestonesResponse.model_validate(example("read-milestones"))
PULLS = PullsResponse.model_validate(example("read-pulls"))
SYSTEM = SystemSnapshot.model_validate(example("snapshot-system"))
MAC = SystemResponse.model_validate(example("read-system"))


def test_there_is_one_example_per_snapshot_source_and_read_endpoint() -> None:
    assert sorted(path.name for path in EXAMPLES.iterdir()) == sorted(
        f"{name}.json" for name in MODELS
    )


@pytest.mark.parametrize("name", sorted(MODELS))
def test_each_example_validates_against_its_model_and_round_trips(name: str) -> None:
    document = example(name)
    parsed = MODELS[name].model_validate(document)
    assert json.loads(parsed.model_dump_json()) == document


@pytest.mark.parametrize("name", sorted(MODELS))
def test_the_examples_are_invented(name: str) -> None:
    """D9: only the invented owner, and nothing that looks like a host path."""
    text = (EXAMPLES / f"{name}.json").read_text()
    owners = {word.split("/")[0].strip('"') for word in text.split() if "#" in word and "/" in word}
    assert owners <= {"acme"}
    for forbidden in ("/Users/", "/home/", "C:\\\\"):
        assert forbidden not in text


def flat(nodes: list[SessionNode]) -> list[SessionNode]:
    return [found for node in nodes for found in (node, *flat(node.children))]


def tree_nodes(node: IssueNode) -> list[IssueNode]:
    return [node, *(found for child in node.children for found in tree_nodes(child))]


def test_every_response_carries_the_snapshots_freshness() -> None:
    for response in (OVERVIEW, WORKSTREAM, TEAMS, MILESTONES, PULLS, MAC):
        assert response.freshness == OVERVIEW.freshness
    github, sessions = OVERVIEW.freshness.github, OVERVIEW.freshness.sessions
    assert github is not None
    assert sessions is not None
    system = OVERVIEW.freshness.system
    assert system is not None
    for fresh, snapshot, age_s, limit_s in (
        (github, GITHUB, 60, 1800),
        (sessions, SESSIONS, 30, 900),
        (system, SYSTEM, 15, 300),
    ):
        assert fresh.collected_at == snapshot.collected_at
        assert (fresh.complete, fresh.errors) == (snapshot.complete, snapshot.errors)
        assert (fresh.age_s, fresh.stale) == (age_s, False)
        assert fresh.stale_after_s == limit_s  # each source's default limit (rule R1)


def repo_then_number(ref: str) -> tuple[str, int]:
    repo, _, number = ref.partition("#")
    return repo, int(number)


def test_the_pulls_are_the_snapshots_placed() -> None:
    sent = {pull.ref: pull.model_dump() for pull in GITHUB.data.pulls}
    answered = {
        pull.ref: pull.model_dump(exclude={"workstream", "sessions"}) for pull in PULLS.pulls
    }
    assert answered == sent
    # In the snapshot's order, which is by repo, then number (launchpad's 9 before its 10).
    assert [pull.ref for pull in PULLS.pulls] == [pull.ref for pull in GITHUB.data.pulls]
    assert [pull.ref for pull in PULLS.pulls] == sorted(answered, key=repo_then_number)
    # Each of these by its ref: a PR added to the examples is not this test's to list.
    placed = {
        "acme/launchpad#9": None,
        FORK_PULL: EPIC,
        "acme/rocket#5": EPIC,
        "acme/rocket#6": EPIC,
    }
    assert {pull.ref: pull.workstream for pull in PULLS.pulls if pull.ref in placed} == placed
    in_workstream = [pull for pull in PULLS.pulls if pull.workstream == EPIC]
    assert WORKSTREAM.pulls == in_workstream


def test_a_session_on_the_branch_name_of_a_forks_pull_is_unattached() -> None:
    """G5, in the examples: a fork's PR from its ``main`` is in the workstream, and the session
    on ``main`` of the PR's own repo is not on its head branch, so it stays unattached."""
    fork = next(pull for pull in PULLS.pulls if pull.ref == FORK_PULL)
    repo = fork.ref.partition("#")[0]
    assert fork.workstream == EPIC  # so its branch would be evidence, were it this repo's
    assert fork.head_repo not in {None, repo}
    on_the_name = [
        session
        for session in SESSIONS.data.sessions
        if (session.repo, session.branch) == (repo, fork.head_ref)
    ]
    (on_main,) = on_the_name
    assert on_main.session_id == ON_MAIN
    assert on_main.attached_to is None  # nothing else would place it
    assert on_main.parent_session_id is None
    assert fork.sessions == []
    by_id = {node.session_id: node for node in flat(TEAMS.teams)}
    assert (by_id[ON_MAIN].workstream, by_id[ON_MAIN].attach_reason) == (None, None)
    assert ON_MAIN not in {session.session_id for session in WORKSTREAM.sessions}
    # And the rule that does attach, beside it: a same-repo PR's head branch takes its session.
    same_repo = next(pull for pull in PULLS.pulls if pull.ref == "acme/rocket#5")
    assert same_repo.head_repo == same_repo.ref.partition("#")[0]
    (on_its_branch,) = same_repo.sessions
    attached = by_id[on_its_branch]
    assert (attached.repo, attached.branch) == (same_repo.head_repo, same_repo.head_ref)
    assert (attached.workstream, attached.attach_reason) == (EPIC, "branch")


def test_the_sessions_the_tool_cannot_classify_are_counted_not_listed() -> None:
    """D16: the read example carries the snapshot's count, and no session stands for them."""
    assert SESSIONS.data.state_unknown == 2
    assert TEAMS.state_unknown == SESSIONS.data.state_unknown
    assert len(flat(TEAMS.teams)) == len(SESSIONS.data.sessions)


def test_the_sessions_are_the_snapshots_placed() -> None:
    sent = {
        session.session_id: session.model_dump(exclude={"attached_to"})
        for session in SESSIONS.data.sessions
    }
    added = {"last_activity_at", "workstream", "attach_reason", "children", "resources"}
    answered = {node.session_id: node.model_dump(exclude=added) for node in flat(TEAMS.teams)}
    assert answered == sent
    by_id = {node.session_id: node for node in flat(TEAMS.teams)}
    for record in SESSIONS.data.sessions:
        node = by_id[record.session_id]
        times = [at for at in (record.last_agent_at, record.last_user_at) if at is not None]
        assert node.last_activity_at == max(times, default=record.started_at)
        if record.attached_to is not None:
            assert (node.workstream, node.attach_reason) == (record.attached_to, "explicit")
        assert (node.workstream is None) == (node.attach_reason is None)
        for child in node.children:
            assert child.parent_session_id == node.session_id
    assert [root.parent_session_id for root in TEAMS.teams] == [None, None, None]
    assert [root.started_at for root in TEAMS.teams] == sorted(r.started_at for r in TEAMS.teams)
    assert {node.attach_reason for node in by_id.values()} == {
        "explicit",
        "branch",
        "lineage",
        None,
    }
    attached = [
        node.model_dump(exclude={"children"}) for node in by_id.values() if node.workstream == EPIC
    ]
    assert sorted(attached, key=lambda session: session["started_at"]) == [
        session.model_dump() for session in WORKSTREAM.sessions
    ]


def test_the_macs_resources_are_the_snapshots_named_and_summed() -> None:
    """D21: the system view, and the same share on each live session it measured."""
    assert MAC.system is not None
    assert (MAC.system.machine, MAC.system.other) == (SYSTEM.data.machine, SYSTEM.data.other)
    nodes = {node.session_id: node for node in flat(TEAMS.teams)}
    measured = {session.session_id: session.model_dump() for session in SYSTEM.data.sessions}
    for row in MAC.system.sessions:
        node = nodes[row.session_id]
        assert (row.name, row.account, row.workstream) == (node.name, node.account, node.workstream)
        assert row.model_dump(include=set(measured[row.session_id])) == measured[row.session_id]
        assert node.resources is not None
        assert node.resources.memory_bytes == row.memory_bytes
        assert node.resources.measured_at == SYSTEM.collected_at
    assert {i for i, node in nodes.items() if node.resources is not None} == set(measured)
    assert MAC.system.attributed.memory_bytes == sum(r.memory_bytes for r in MAC.system.sessions)
    assert MAC.system.attributed.processes == sum(r.processes for r in MAC.system.sessions)


def test_the_milestones_are_the_snapshots_placed() -> None:
    sent = [milestone.model_dump() for milestone in GITHUB.data.milestones]
    assert [m.model_dump(exclude={"workstreams"}) for m in MILESTONES.milestones] == sent
    assert [(m.repo, m.number, m.workstreams) for m in MILESTONES.milestones] == [
        ("acme/launchpad", 1, []),
        ("acme/rocket", 1, [EPIC]),
    ]
    assert WORKSTREAM.milestones == [m for m in MILESTONES.milestones if EPIC in m.workstreams]


def test_the_tree_is_the_epic_and_every_descendant() -> None:
    issues = {issue.ref: issue for issue in GITHUB.data.issues}
    nodes = tree_nodes(WORKSTREAM.tree)
    assert WORKSTREAM.tree.ref == EPIC
    descendants = {ref for ref, issue in issues.items() if issue.parent == EPIC}
    assert {node.ref for node in nodes} == {EPIC, *descendants}
    closing: dict[str, list[str]] = {}
    for pull in GITHUB.data.pulls:  # in the snapshot's order: by repo, then number
        for closed in pull.closes:
            closing.setdefault(closed, []).append(pull.ref)
    assert closing["acme/rocket#2"] == [FORK_PULL, "acme/rocket#6"]
    for node in nodes:
        issue = issues[node.ref]
        assert (node.title, node.state, node.state_reason, node.url, node.labels) == (
            issue.title,
            issue.state,
            issue.state_reason,
            issue.url,
            issue.labels,
        )
        assert (node.milestone.number if node.milestone else None) == issue.milestone
        assert [blocker.ref for blocker in node.blocked_by] == issue.blocked_by
        assert node.pulls == closing.get(node.ref, [])
        numbers = [int(child.ref.rsplit("#", 1)[1]) for child in node.children]
        assert numbers == sorted(numbers)
    card = WORKSTREAM.workstream
    below = [issues[node.ref] for node in nodes[1:]]
    assert card.progress.model_dump() == {
        "total": len(below),
        "completed": sum(issue.state == "closed" for issue in below),
        "missing": 0,  # the snapshot holds all four of the sub-issues the epic counts
    }
    assert issues[EPIC].sub_issues_total == len(below)
    assert (card.id, card.title, card.url) == (EPIC, issues[EPIC].title, issues[EPIC].url)


def test_the_overview_counts_what_the_snapshots_hold() -> None:
    counts = OVERVIEW.counts
    assert OVERVIEW.workstreams == [WORKSTREAM.workstream]
    assert counts.workstreams == len(OVERVIEW.workstreams)
    assert counts.open_issues == sum(issue.state == "open" for issue in GITHUB.data.issues)
    assert counts.open_pulls == sum(pull.state == "open" for pull in GITHUB.data.pulls)
    live = [session for session in SESSIONS.data.sessions if session.state in LIVE_STATES]
    assert counts.live_sessions == len(live)
    severities = [item.severity for item in OVERVIEW.attention]
    assert (counts.attention_act, counts.attention_watch) == (
        severities.count("act"),
        severities.count("watch"),
    )
    assert [u.model_dump() for u in OVERVIEW.unattached] == [
        {"repo": "acme/launchpad", "open_issues": 1, "open_pulls": 1, "live_sessions": 1}
    ]


def test_an_unattached_row_may_have_no_repo() -> None:
    """Live sessions in no workstream and no repo are one row, ``repo`` null (design G8)."""
    row = {"repo": None, "open_issues": 0, "open_pulls": 0, "live_sessions": 2}
    document = example("read-overview")
    rows = document["unattached"]
    assert isinstance(rows, list)
    overview = OverviewResponse.model_validate({**document, "unattached": [*rows, row]})
    assert [u.repo for u in overview.unattached] == ["acme/launchpad", None]
    assert row in overview.model_dump(mode="json")["unattached"]
    with pytest.raises(ValidationError):
        OverviewResponse.model_validate({**document, "unattached": [{**row, "repo": ""}]})


def ordered(items: list[AttentionItem]) -> list[AttentionItem]:
    return sorted(items, key=lambda item: (item.severity != "act", item.title))


def test_the_attention_lists_agree_and_are_ordered() -> None:
    assert OVERVIEW.attention == ordered(OVERVIEW.attention)
    mine = [item for item in OVERVIEW.attention if item.workstream == EPIC]
    assert WORKSTREAM.attention == mine
    card = WORKSTREAM.workstream.attention
    assert (card.act, card.watch) == (
        sum(item.severity == "act" for item in mine),
        sum(item.severity == "watch" for item in mine),
    )
    assert {item.rule for item in OVERVIEW.attention} == {
        "partial-source",
        "pr-failing",
        "pr-ready",
        "session-waiting",
        "session-failed",
        "issue-ready",
        "issue-orphan",
    }
    urls = {item.ref: item.url for item in OVERVIEW.attention}
    for ref, url in urls.items():
        assert (url is None) == ref.startswith(("session:", "source:"))
