"""Parents chain without bound in a snapshot; a response nests no deeper than ``MAX_DEPTH``.

A serialiser refuses a document nested past a few hundred levels, so a deep chain of issues or of
sessions would otherwise join and then fail the endpoint. Every node is still answered and counted.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app_mission_control.modules.snapshots.ports.models import (
    GithubIssue,
    SessionRecord,
)
from app_mission_control.modules.workstreams.application.service import (
    WorkstreamsService,
)
from app_mission_control.modules.workstreams.domain.order import (
    MAX_DEPTH,
)
from tests.modules.workstreams.builders import (
    at,
    issue,
    joined,
    session,
    stored_github,
    stored_sessions,
)
from tests.modules.workstreams.fakes import FakeSnapshots

BASE = "/api/workstreams"
EPIC = "acme/rocket#1"
LENGTHS = [MAX_DEPTH - 1, MAX_DEPTH, MAX_DEPTH + 1, 3000]


def depth(node: dict[str, object]) -> int:
    """How many nodes deep the tree under ``node`` goes; a node alone is 0."""
    deepest = 0
    stack: list[tuple[dict[str, object], int]] = [(node, 0)]
    while stack:
        current, level = stack.pop()
        deepest = max(deepest, level)
        children = current["children"]
        assert isinstance(children, list)
        stack.extend((child, level + 1) for child in children)
    return deepest


def count(node: dict[str, object]) -> int:
    """How many nodes the tree under ``node`` holds, itself included."""
    total = 0
    stack = [node]
    while stack:
        current = stack.pop()
        total += 1
        children = current["children"]
        assert isinstance(children, list)
        stack.extend(children)
    return total


def issue_chain(length: int) -> list[GithubIssue]:
    """An epic and ``length`` issues below it, each the parent of the next."""
    return [
        issue(EPIC, sub_issues_total=1),
        *(issue(f"acme/rocket#{n}", parent=f"acme/rocket#{n - 1}") for n in range(2, length + 2)),
    ]


def session_chain(length: int) -> list[SessionRecord]:
    """A root session and ``length`` below it, each started by the one before."""
    return [
        session("s0", started_at=at(5000)),
        *(
            session(f"s{n}", parent_session_id=f"s{n - 1}", started_at=at(5000 - n))
            for n in range(1, length + 1)
        ),
    ]


@pytest.mark.parametrize("length", LENGTHS)
def test_an_issue_tree_of_any_depth_is_answered_whole_and_no_deeper_than_the_cap(
    client: TestClient, snapshots: FakeSnapshots, length: int
) -> None:
    snapshots.stored = {"github": stored_github(issue_chain(length))}
    r = client.get(f"{BASE}/items/acme/rocket/1")
    assert r.status_code == 200
    tree = r.json()["tree"]
    assert (count(tree), depth(tree)) == (length + 1, min(length, MAX_DEPTH))
    assert r.json()["workstream"]["progress"] == {"total": length, "completed": 0, "missing": 0}
    assert r.json()["workstream"]["ready"] == 1


@pytest.mark.parametrize("length", LENGTHS)
def test_a_team_of_any_depth_is_answered_whole_and_no_deeper_than_the_cap(
    client: TestClient, snapshots: FakeSnapshots, length: int
) -> None:
    snapshots.stored = {"sessions": stored_sessions(session_chain(length))}
    r = client.get(f"{BASE}/sessions")
    assert r.status_code == 200
    (team,) = r.json()["teams"]
    assert (count(team), depth(team)) == (length + 1, min(length, MAX_DEPTH))


def test_issues_past_the_cap_are_children_of_their_last_nested_ancestor_nearest_first() -> None:
    (tree,) = joined(issues=issue_chain(MAX_DEPTH + 3)).trees.values()
    node = tree
    for _ in range(MAX_DEPTH - 1):
        (node,) = node.children
    assert [child.ref for child in node.children] == [
        f"acme/rocket#{MAX_DEPTH + n}" for n in (1, 2, 3, 4)
    ]
    assert all(child.children == [] for child in node.children)


def test_sessions_past_the_cap_are_children_of_their_last_nested_ancestor() -> None:
    (team,) = joined(sessions=session_chain(MAX_DEPTH + 2)).teams
    node = team
    for _ in range(MAX_DEPTH - 1):
        (node,) = node.children
    assert [child.session_id for child in node.children] == [f"s{MAX_DEPTH + n}" for n in (0, 1, 2)]
    # each still names its real parent, so nothing about the lineage is lost
    assert [child.parent_session_id for child in node.children] == [
        f"s{MAX_DEPTH + n}" for n in (-1, 0, 1)
    ]


def test_a_tree_wide_below_the_cap_keeps_every_branch() -> None:
    """Two branches pass the cap: each one's issues stay under its own last nested ancestor."""
    left = [
        issue(f"acme/rocket#{n}", parent=f"acme/rocket#{n - 1}") for n in range(3, MAX_DEPTH + 4)
    ]
    right = [
        issue(f"acme/launchpad#{n}", parent=f"acme/launchpad#{n - 1}")
        for n in range(3, MAX_DEPTH + 4)
    ]
    (tree,) = joined(
        issues=[
            issue(EPIC, sub_issues_total=2),
            issue("acme/rocket#2", parent=EPIC),
            issue("acme/launchpad#2", parent=EPIC),
            *left,
            *right,
        ]
    ).trees.values()
    for branch, repo in zip(tree.children, ("acme/launchpad", "acme/rocket"), strict=True):
        node = branch
        for _ in range(MAX_DEPTH - 2):
            (node,) = node.children
        assert [child.ref for child in node.children] == [
            f"{repo}#{MAX_DEPTH + n}" for n in (1, 2, 3)
        ]


@pytest.mark.anyio
async def test_a_deep_tree_and_team_serialise_as_a_tool_or_a_command_would(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {
        "github": stored_github(issue_chain(1000)),
        "sessions": stored_sessions(session_chain(1000)),
    }
    document = json.loads((await service.get(EPIC)).model_dump_json())
    assert count(document["tree"]) == 1001
    (team,) = json.loads((await service.sessions()).model_dump_json())["teams"]
    assert count(team) == 1001
