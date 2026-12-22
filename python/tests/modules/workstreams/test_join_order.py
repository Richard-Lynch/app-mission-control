"""Every ordering ends in a unique key (design G4): the same data, the same order, however sent."""

from app_mission_control.modules.workstreams.domain.models import (
    SessionNode,
)
from tests.modules.workstreams.builders import at, issue, joined, milestone, pull, session

EPIC = "acme/rocket#1"


def test_attention_is_by_severity_then_title_then_ref_with_numbers_as_numbers() -> None:
    model = joined(
        issues=[
            issue("acme/rocket#10", title="Same"),  # watch
            issue("acme/rocket#9", title="Same"),
            issue("acme/launchpad#30", title="Same"),
            issue("acme/rocket#3", title="Zeta"),
            issue("acme/rocket#4", title="alpha"),  # code points: upper case sorts first
        ],
        pulls=[
            pull("acme/rocket#20", title="Same", merge_state="clean"),  # act
            pull("acme/rocket#7", title="Zeta", merge_state="clean"),
        ],
        sessions=[session("s1", name="Same", state="failed", ended_at=at(1))],  # watch
    )
    assert [(i.severity, i.title, i.ref) for i in model.attention] == [
        ("act", "Same", "acme/rocket#20"),
        ("act", "Zeta", "acme/rocket#7"),
        ("watch", "Same", "acme/launchpad#30"),
        ("watch", "Same", "acme/rocket#9"),
        ("watch", "Same", "acme/rocket#10"),
        ("watch", "Same", "session:s1"),
        ("watch", "Zeta", "acme/rocket#3"),
        ("watch", "alpha", "acme/rocket#4"),
    ]


def test_workstreams_are_newest_first_then_by_id() -> None:
    model = joined(
        issues=[
            issue("acme/rocket#10", sub_issues_total=1, updated_at=at(5)),
            issue("acme/rocket#9", sub_issues_total=1, updated_at=at(5)),
            issue("acme/launchpad#40", sub_issues_total=1, updated_at=at(5)),
            issue("acme/rocket#2", sub_issues_total=1, updated_at=at(9)),
            issue("acme/rocket#3", sub_issues_total=1, updated_at=at(1)),
        ]
    )
    assert [card.id for card in model.cards] == [
        "acme/rocket#3",
        "acme/launchpad#40",
        "acme/rocket#9",
        "acme/rocket#10",
        "acme/rocket#2",
    ]


def test_pulls_and_milestones_are_by_repo_then_number_as_a_number() -> None:
    model = joined(
        pulls=[pull(f"acme/{repo}#{n}") for repo, n in (("rocket", 10), ("rocket", 9), ("a", 11))],
        milestones=[
            milestone(f"acme/{repo}", n) for repo, n in (("rocket", 10), ("rocket", 9), ("a", 11))
        ],
    )
    assert [p.ref for p in model.pulls] == ["acme/a#11", "acme/rocket#9", "acme/rocket#10"]
    assert [(m.repo, m.number) for m in model.milestones] == [
        ("acme/a", 11),
        ("acme/rocket", 9),
        ("acme/rocket", 10),
    ]


def test_a_trees_children_are_by_number_then_repo() -> None:
    model = joined(
        issues=[
            issue(EPIC, sub_issues_total=4),
            issue("acme/rocket#10", parent=EPIC),
            issue("acme/rocket#9", parent=EPIC),
            issue("acme/launchpad#9", parent=EPIC),
            issue("acme/launchpad#11", parent=EPIC),
        ]
    )
    assert [child.ref for child in model.trees[EPIC].children] == [
        "acme/launchpad#9",
        "acme/rocket#9",
        "acme/rocket#10",
        "acme/launchpad#11",
    ]


def test_sessions_roots_and_children_are_by_start_then_session_id() -> None:
    def ids(nodes: list[SessionNode]) -> list[str]:
        return [node.session_id for node in nodes]

    model = joined(
        sessions=[
            session("b", started_at=at(5)),
            session("a", started_at=at(5)),
            session("c", started_at=at(9)),
            session("y", parent_session_id="c", started_at=at(3)),
            session("x", parent_session_id="c", started_at=at(3)),
            session("w", parent_session_id="c", started_at=at(2)),
        ]
    )
    assert ids(list(model.teams)) == ["c", "a", "b"]
    assert ids(model.teams[0].children) == ["x", "y", "w"]
    assert [s.session_id for s in model.sessions] == ["c", "a", "b", "x", "y", "w"]


def test_the_answer_does_not_depend_on_the_order_the_snapshot_lists_things_in() -> None:
    issues = [
        issue(EPIC, sub_issues_total=2),
        issue("acme/rocket#2", parent=EPIC, title="T"),
        issue("acme/launchpad#2", parent=EPIC, title="T"),
        issue("acme/rocket#30", sub_issues_total=1),
        issue("acme/rocket#31", parent="acme/rocket#30", title="T"),
        issue("acme/rocket#40", title="T"),
    ]
    pulls = [
        pull("acme/rocket#50", head_ref="feat/x", state="closed", closes=["acme/rocket#2"]),
        pull("acme/rocket#51", head_ref="feat/x", state="closed", closes=["acme/rocket#31"]),
        pull("acme/rocket#52", merge_state="clean", title="T"),
    ]
    sessions = [
        session("s1", repo="acme/rocket", branch="feat/x"),
        session("s2", repo="acme/rocket", branch="feat/x", waiting=True, name="T"),
        session("s3", parent_session_id="s1"),
    ]
    expected = joined(issues=issues, pulls=pulls, sessions=sessions)
    for turn in range(1, 7):
        again = joined(
            issues=turned(issues, turn), pulls=turned(pulls, turn), sessions=turned(sessions, turn)
        )
        assert again == expected


def turned[T](items: list[T], turn: int) -> list[T]:
    """``items`` rotated by ``turn``, and reversed on every other turn."""
    cut = turn % len(items)
    rotated = [*items[cut:], *items[:cut]]
    return rotated[::-1] if turn % 2 else rotated
