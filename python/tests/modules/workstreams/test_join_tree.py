"""What a workstream is and what its tree counts (design D5, G1, G2), on invented data."""

from app_mission_control.modules.snapshots.ports.models import (
    GithubIssue,
    GithubPull,
)
from app_mission_control.modules.workstreams.domain.models import (
    Card,
    IssueNode,
)
from tests.modules.workstreams.builders import at, issue, joined, milestone, pull, session

EPIC = "acme/rocket#1"


def three_levels() -> list[GithubIssue]:
    """An epic, its children and theirs, across two repos.

    ::

        rocket#1 (epic)
        ├── rocket#2     open, a sub-tree
        │   ├── launchpad#3   closed
        │   ├── launchpad#4   open, blocked by an issue outside the snapshot
        │   └── launchpad#5   open
        ├── rocket#6     closed
        ├── rocket#7     open, blocked only by a closed issue
        ├── rocket#8     open, its one child closed
        │   └── launchpad#10  closed
        └── rocket#11    open, blocked by rocket#7, with a child
            └── launchpad#12  open
    """
    return [
        issue(EPIC, sub_issues_total=5, sub_issues_completed=1),
        issue("acme/rocket#2", parent=EPIC, sub_issues_total=3, sub_issues_completed=1),
        issue("acme/launchpad#3", parent="acme/rocket#2", state="closed"),
        issue("acme/launchpad#4", parent="acme/rocket#2", blocked_by=["acme/rocket#99"]),
        issue("acme/launchpad#5", parent="acme/rocket#2"),
        issue("acme/rocket#6", parent=EPIC, state="closed"),
        issue("acme/rocket#7", parent=EPIC, blocked_by=["acme/launchpad#3"]),
        issue("acme/rocket#8", parent=EPIC, sub_issues_total=1, sub_issues_completed=1),
        issue("acme/launchpad#10", parent="acme/rocket#8", state="closed"),
        issue("acme/rocket#11", parent=EPIC, sub_issues_total=1, blocked_by=["acme/rocket#7"]),
        issue("acme/launchpad#12", parent="acme/rocket#11"),
    ]


def only_card(issues: list[GithubIssue]) -> Card:
    (card,) = joined(issues=issues).cards
    return card


def shape(node: IssueNode) -> tuple[str, list[object]]:
    return node.ref, [shape(child) for child in node.children]


def ready_refs(issues: list[GithubIssue], pulls: list[GithubPull] | None = None) -> set[str]:
    model = joined(issues=issues, pulls=pulls)
    return {item.ref for item in model.attention if item.rule == "issue-ready"}


def test_a_child_with_children_is_a_sub_tree_never_a_second_workstream() -> None:
    model = joined(issues=three_levels())
    assert [card.id for card in model.cards] == [EPIC]
    assert list(model.trees) == [EPIC]
    assert model.counts.workstreams == 1


def test_the_tree_is_every_descendant_in_any_repo_children_in_number_order() -> None:
    assert shape(joined(issues=three_levels()).trees[EPIC]) == (
        EPIC,
        [
            (
                "acme/rocket#2",
                [("acme/launchpad#3", []), ("acme/launchpad#4", []), ("acme/launchpad#5", [])],
            ),
            ("acme/rocket#6", []),
            ("acme/rocket#7", []),
            ("acme/rocket#8", [("acme/launchpad#10", [])]),
            ("acme/rocket#11", [("acme/launchpad#12", [])]),
        ],
    )


def test_progress_counts_the_whole_tree_across_repos_not_the_direct_children() -> None:
    card = only_card(three_levels())
    assert card.progress.model_dump() == {"total": 10, "completed": 3, "missing": 0}
    assert card.repo == "acme/rocket"


def test_ready_is_every_open_issue_below_with_no_open_child_or_blocker() -> None:
    """G1: at any depth, never the epic; a closed blocker or a closed child does not hold it."""
    assert only_card(three_levels()).ready == 4
    assert ready_refs(three_levels()) == {
        "acme/launchpad#5",
        "acme/rocket#7",
        "acme/rocket#8",
        "acme/launchpad#12",
    }


def test_blocked_is_every_open_issue_below_with_an_open_blocker() -> None:
    """G2: a blocker outside the snapshot is open; an issue with children can be blocked."""
    model = joined(issues=three_levels())
    assert model.cards[0].blocked == 2
    nodes = {node.ref: node for node in flat(model.trees[EPIC])}
    assert [b.model_dump() for b in nodes["acme/launchpad#4"].blocked_by] == [
        {"ref": "acme/rocket#99", "open": True}
    ]
    assert [b.model_dump() for b in nodes["acme/rocket#7"].blocked_by] == [
        {"ref": "acme/launchpad#3", "open": False}
    ]
    assert [b.model_dump() for b in nodes["acme/rocket#11"].blocked_by] == [
        {"ref": "acme/rocket#7", "open": True}
    ]


def flat(node: IssueNode) -> list[IssueNode]:
    return [node, *(found for child in node.children for found in flat(child))]


def test_no_issue_is_both_ready_and_blocked() -> None:
    model = joined(issues=three_levels())
    blocked = {
        node.ref
        for node in flat(model.trees[EPIC])
        if node.state == "open" and any(blocker.open for blocker in node.blocked_by)
    }
    assert blocked == {"acme/launchpad#4", "acme/rocket#11"}
    assert ready_refs(three_levels()).isdisjoint(blocked)


def test_an_open_issue_that_blocks_itself_is_blocked_and_never_ready() -> None:
    issues = [
        issue(EPIC, sub_issues_total=2),
        issue("acme/rocket#2", parent=EPIC, blocked_by=["acme/rocket#2"]),
        issue("acme/rocket#3", parent=EPIC, state="closed", blocked_by=["acme/rocket#3"]),
    ]
    model = joined(issues=issues)
    assert (model.cards[0].blocked, model.cards[0].ready) == (1, 0)
    assert ready_refs(issues) == set()
    nodes = {node.ref: node for node in flat(model.trees[EPIC])}
    assert [b.model_dump() for b in nodes["acme/rocket#2"].blocked_by] == [
        {"ref": "acme/rocket#2", "open": True}
    ]
    assert [b.model_dump() for b in nodes["acme/rocket#3"].blocked_by] == [
        {"ref": "acme/rocket#3", "open": False}
    ]


def test_an_open_pull_draft_or_not_takes_an_issue_out_of_ready() -> None:
    """G3."""
    issues = [
        issue(EPIC, sub_issues_total=2),
        *(issue(f"acme/rocket#{n}", parent=EPIC) for n in (2, 3)),
    ]
    draft = pull("acme/rocket#20", draft=True, merge_state="draft", closes=["acme/rocket#2"])
    merged = pull("acme/rocket#21", state="merged", closes=["acme/rocket#3"])
    assert ready_refs(issues, [draft, merged]) == {"acme/rocket#3"}


def test_a_live_session_on_a_closing_pulls_branch_takes_an_issue_out_of_ready() -> None:
    issues = [
        issue(EPIC, sub_issues_total=2),
        *(issue(f"acme/rocket#{n}", parent=EPIC) for n in (2, 3)),
    ]
    pulls = [
        pull("acme/rocket#20", state="closed", head_ref="feat/two", closes=["acme/rocket#2"]),
        pull("acme/rocket#21", state="closed", head_ref="feat/three", closes=["acme/rocket#3"]),
    ]
    sessions = [
        session("live", repo="acme/rocket", branch="feat/two", state="idle"),
        session("ended", repo="acme/rocket", branch="feat/three", state="stopped"),
    ]
    model = joined(issues=issues, pulls=pulls, sessions=sessions)
    assert {i.ref for i in model.attention if i.rule == "issue-ready"} == {"acme/rocket#3"}
    nodes = {node.ref: node for node in flat(model.trees[EPIC])}
    assert (nodes["acme/rocket#2"].pulls, nodes["acme/rocket#2"].sessions) == (
        ["acme/rocket#20"],
        ["live"],
    )
    assert nodes["acme/rocket#3"].sessions == ["ended"]


def test_what_is_not_a_workstream() -> None:
    """D5: open, with sub-issues, no parent. Each of these lacks one of the three."""
    model = joined(
        issues=[
            issue("acme/rocket#1"),  # no sub-issues
            issue("acme/rocket#2", state="closed", sub_issues_total=1),  # closed
            issue("acme/rocket#3", parent="acme/rocket#2"),
            issue("acme/rocket#4", parent="acme/rocket#77", sub_issues_total=1),  # has a parent
            issue("acme/rocket#5", parent="acme/rocket#4"),
        ]
    )
    assert (list(model.cards), dict(model.trees)) == ([], {})


def test_an_epic_whose_children_the_snapshot_lacks_is_still_a_workstream() -> None:
    """A partial snapshot must not turn an epic into an orphan: its count says it has children."""
    card = only_card([issue(EPIC, sub_issues_total=3, sub_issues_completed=1)])
    assert (card.id, card.progress.model_dump()) == (
        EPIC,
        {"total": 0, "completed": 0, "missing": 3},  # G10: 0 of 0 is flagged, never bare
    )


def test_progress_flags_what_github_counts_and_the_snapshot_lacks_anywhere_in_the_tree() -> None:
    """G10: the gap is summed over the epic and every issue below it, and is never below 0."""
    card = only_card(
        [
            issue(EPIC, sub_issues_total=3),  # two of its three are here
            issue("acme/rocket#2", parent=EPIC, state="closed"),
            issue("acme/rocket#3", parent=EPIC, sub_issues_total=4),  # one of its four is here
            issue("acme/rocket#4", parent="acme/rocket#3", sub_issues_total=0),
            # a count behind what the snapshot holds takes nothing off the gap
            issue("acme/rocket#5", parent="acme/rocket#4", sub_issues_total=0),
        ]
    )
    assert card.progress.model_dump() == {"total": 4, "completed": 1, "missing": 1 + 3}


def test_progress_has_no_gap_when_the_snapshot_holds_every_counted_child() -> None:
    card = only_card(
        [
            issue(EPIC, sub_issues_total=2),
            issue("acme/rocket#2", parent=EPIC, state="closed"),
            issue("acme/launchpad#3", parent=EPIC),
        ]
    )
    assert card.progress.model_dump() == {"total": 2, "completed": 1, "missing": 0}


def test_an_issue_named_as_a_parent_is_a_workstream_whatever_its_count_says() -> None:
    card = only_card([issue(EPIC), issue("acme/rocket#2", parent=EPIC, state="closed")])
    assert card.progress.model_dump() == {"total": 1, "completed": 1, "missing": 0}


def test_a_cycle_of_parents_neither_hangs_nor_joins_a_workstream() -> None:
    model = joined(
        issues=[
            issue(EPIC, sub_issues_total=1),
            issue("acme/rocket#2", parent=EPIC),
            issue("acme/rocket#3", parent="acme/rocket#4", sub_issues_total=1),
            issue("acme/rocket#4", parent="acme/rocket#3", sub_issues_total=1),
            issue("acme/rocket#5", parent="acme/rocket#5", sub_issues_total=1),  # its own parent
        ]
    )
    assert shape(model.trees[EPIC]) == (EPIC, [("acme/rocket#2", [])])
    assert {i.ref for i in model.attention if i.rule == "issue-orphan"} == {
        "acme/rocket#3",
        "acme/rocket#4",
        "acme/rocket#5",
    }


def test_an_issue_listed_twice_is_one_node() -> None:
    twice = issue("acme/rocket#2", parent=EPIC)
    model = joined(issues=[issue(EPIC, sub_issues_total=1), twice, twice])
    assert shape(model.trees[EPIC]) == (EPIC, [("acme/rocket#2", [])])
    assert model.cards[0].progress.total == 1


def test_a_very_deep_tree_is_walked_without_recursion() -> None:
    depth = 3000
    issues = [issue(EPIC, sub_issues_total=1)]
    issues += [
        issue(f"acme/rocket#{n}", parent=f"acme/rocket#{n - 1}") for n in range(2, depth + 2)
    ]
    model = joined(issues=issues)
    assert model.cards[0].progress.total == depth
    assert model.cards[0].ready == 1


def test_last_activity_is_the_latest_of_the_epic_its_tree_pulls_and_sessions() -> None:
    def latest(**ages: float) -> Card:
        (card,) = joined(
            issues=[
                issue(EPIC, sub_issues_total=1, updated_at=at(ages.get("epic", 50))),
                issue("acme/rocket#2", parent=EPIC, updated_at=at(ages.get("child", 50))),
                issue("acme/rocket#3", updated_at=at(1)),  # not in the workstream
            ],
            pulls=[
                pull("acme/rocket#9", closes=["acme/rocket#2"], updated_at=at(ages.get("pull", 50)))
            ],
            sessions=[
                session(
                    "s1",
                    attached_to=EPIC,
                    started_at=at(60),
                    last_agent_at=at(ages.get("session", 50)),
                )
            ],
        ).cards
        return card

    for part in ("epic", "child", "pull", "session"):
        assert latest(**{part: 5}).last_activity_at == at(5), part


def test_a_card_counts_its_pulls_and_sessions() -> None:
    issues = [issue(EPIC, sub_issues_total=1), issue("acme/rocket#2", parent=EPIC)]
    closes = ["acme/rocket#2"]
    failing = {"state": "failing", "failing": ["lint"]}
    (card,) = joined(
        issues=issues,
        pulls=[
            pull("acme/rocket#10", closes=closes),
            pull("acme/rocket#11", closes=closes, checks=failing, draft=True, merge_state="draft"),
            pull("acme/rocket#12", closes=closes, checks=failing, state="closed"),
            pull("acme/rocket#13", checks=failing),  # in no workstream
        ],
        sessions=[
            session("s1", attached_to=EPIC, state="busy"),
            session("s2", attached_to=EPIC, state="busy"),
            session("s3", attached_to=EPIC, state="idle"),
            session("s4", attached_to=EPIC, state="stopped"),
            session("s5", attached_to=EPIC, state="dead"),
            session("s6", state="busy"),  # unattached
        ],
    ).cards
    assert (card.open_pulls, card.failing_pulls) == (2, 1)
    assert card.sessions.model_dump() == {"busy": 2, "idle": 1, "ended": 2}


def test_a_pull_belongs_to_the_workstream_of_the_first_issue_it_closes_that_is_in_one() -> None:
    other = "acme/launchpad#1"
    model = joined(
        issues=[
            issue(EPIC, sub_issues_total=1),
            issue("acme/rocket#2", parent=EPIC),
            issue(other, sub_issues_total=1),
            issue("acme/launchpad#2", parent=other),
            issue("acme/launchpad#3"),
        ],
        pulls=[
            pull(
                "acme/rocket#10", closes=["acme/launchpad#3", "acme/launchpad#2", "acme/rocket#2"]
            ),
            pull("acme/rocket#11", closes=["acme/launchpad#3", "acme/rocket#404"]),
            pull("acme/rocket#12", closes=[EPIC]),
        ],
    )
    assert {p.ref: p.workstream for p in model.pulls} == {
        "acme/rocket#10": other,
        "acme/rocket#11": None,
        "acme/rocket#12": EPIC,
    }


def test_a_milestone_names_the_workstreams_with_an_issue_in_it() -> None:
    other = "acme/rocket#30"
    model = joined(
        issues=[
            issue(EPIC, sub_issues_total=1),
            issue("acme/launchpad#2", parent=EPIC, milestone=1),
            issue(other, sub_issues_total=1, milestone=2),
            issue("acme/rocket#31", parent=other, milestone=2),
            issue("acme/rocket#40", milestone=3),  # an orphan's milestone names no workstream
            issue("acme/rocket#32", parent=other, milestone=9),  # not in the snapshot
        ],
        milestones=[
            milestone("acme/rocket", 3),
            milestone("acme/rocket", 2),
            milestone("acme/launchpad", 1),
            milestone("acme/rocket", 1),  # same number as launchpad's, another repo
        ],
    )
    assert [(m.repo, m.number, m.workstreams) for m in model.milestones] == [
        ("acme/launchpad", 1, [EPIC]),
        ("acme/rocket", 1, []),
        ("acme/rocket", 2, [other]),
        ("acme/rocket", 3, []),
    ]
    nodes = {node.ref: node for node in flat(model.trees[other])}
    named = nodes["acme/rocket#31"].milestone
    assert named is not None
    assert named.model_dump() == {"repo": "acme/rocket", "number": 2, "title": "Milestone 2"}
    assert nodes["acme/rocket#32"].milestone is None
