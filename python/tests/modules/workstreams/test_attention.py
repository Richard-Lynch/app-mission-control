"""The attention rules R1 to R8, each firing and not firing (design section 5), on invented data."""

from datetime import timedelta

import pytest

from app_mission_control.modules.snapshots.ports.models import (
    GithubPull,
    SessionRecord,
)
from app_mission_control.modules.workstreams.domain.join import (
    ReadModel,
)
from app_mission_control.modules.workstreams.domain.models import (
    AttentionRule,
    Freshness,
)
from tests.modules.workstreams.builders import NOW, fresh, issue, joined, pull, session

EPIC = "acme/rocket#1"
TREE = [issue(EPIC, sub_issues_total=1), issue("acme/rocket#2", parent=EPIC, state="closed")]
FAILING = {"state": "failing", "failing": ["lint"]}


def fired(model: ReadModel, rule: AttentionRule) -> list[dict[str, object]]:
    return [item.model_dump(exclude={"rule"}) for item in model.attention if item.rule == rule]


def refs(model: ReadModel, rule: AttentionRule) -> list[str]:
    return [item.ref for item in model.attention if item.rule == rule]


# --- R1 stale-source, R2 partial-source


def test_nothing_fires_for_fresh_complete_sources_with_nothing_in_them() -> None:
    assert list(joined().attention) == []


def test_r1_fires_for_a_stale_source_and_for_one_that_never_reported() -> None:
    model = joined(
        freshness=Freshness(github=fresh(age_s=901, stale=True), sessions=None, system=None)
    )
    assert fired(model, "stale-source") == [
        {
            "severity": "act",
            "title": "github",
            "ref": "source:github",
            "url": None,
            "workstream": None,
        },
        {
            "severity": "act",
            "title": "sessions",
            "ref": "source:sessions",
            "url": None,
            "workstream": None,
        },
    ]


def test_r1_fires_for_the_system_source_only_once_it_has_reported() -> None:
    """D21: it is optional, so never having had it is no alarm; losing it is."""
    never = joined(freshness=Freshness(github=fresh(), sessions=fresh(), system=None))
    assert list(never.attention) == []
    lost = Freshness(github=fresh(), sessions=fresh(), system=fresh(age_s=301, stale=True))
    assert refs(joined(freshness=lost), "stale-source") == ["source:system"]


def test_r1_does_not_fire_for_a_source_inside_its_limit() -> None:
    model = joined(
        freshness=Freshness(github=fresh(age_s=900), sessions=fresh(age_s=1), system=None)
    )
    assert fired(model, "stale-source") == []


def test_r2_fires_for_a_source_whose_last_snapshot_is_not_complete() -> None:
    model = joined(freshness=Freshness(github=fresh(), sessions=fresh(complete=False), system=None))
    assert fired(model, "partial-source") == [
        {
            "severity": "watch",
            "title": "sessions",
            "ref": "source:sessions",
            "url": None,
            "workstream": None,
        }
    ]


def test_r2_does_not_fire_for_a_complete_source_or_one_that_never_reported() -> None:
    model = joined(freshness=Freshness(github=fresh(), sessions=None, system=None))
    assert fired(model, "partial-source") == []


def test_a_source_can_be_both_stale_and_partial() -> None:
    both = fresh(age_s=5000, stale=True, complete=False)
    model = joined(freshness=Freshness(github=both, sessions=fresh(), system=None))
    assert [(i.rule, i.ref) for i in model.attention] == [
        ("stale-source", "source:github"),
        ("partial-source", "source:github"),
    ]


# --- R3 pr-failing, R4 pr-ready


def with_pull(**fields: object) -> ReadModel:
    return joined(issues=TREE, pulls=[pull("acme/rocket#9", closes=["acme/rocket#2"], **fields)])


def test_r3_fires_for_an_open_non_draft_pull_with_failing_checks() -> None:
    assert fired(with_pull(checks=FAILING, title="Loop"), "pr-failing") == [
        {
            "severity": "act",
            "title": "Loop",
            "ref": "acme/rocket#9",
            "url": "https://github.com/acme/rocket/pull/9",
            "workstream": EPIC,
        }
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"checks": {"state": "passing", "failing": []}},
        {"checks": {"state": "pending", "failing": []}},
        {"checks": {"state": "none", "failing": []}},
        {"checks": FAILING, "draft": True},
        {"checks": FAILING, "state": "closed"},
        {"checks": FAILING, "state": "merged"},
    ],
)
def test_r3_does_not_fire_otherwise(fields: dict[str, object]) -> None:
    assert fired(with_pull(**fields), "pr-failing") == []


def test_r4_fires_for_an_open_non_draft_pull_that_can_merge_now() -> None:
    model = joined(pulls=[pull("acme/launchpad#4", merge_state="clean", title="Paint")])
    assert fired(model, "pr-ready") == [
        {
            "severity": "act",
            "title": "Paint",
            "ref": "acme/launchpad#4",
            "url": "https://github.com/acme/launchpad/pull/4",
            "workstream": None,
        }
    ]


@pytest.mark.parametrize(
    "fields",
    [
        *(
            {"merge_state": state}
            for state in ("blocked", "behind", "dirty", "unstable", "unknown")
        ),
        {"merge_state": "clean", "draft": True},
        {"merge_state": "clean", "state": "closed"},
        {"merge_state": "clean", "state": "merged"},
    ],
)
def test_r4_does_not_fire_otherwise(fields: dict[str, object]) -> None:
    assert fired(with_pull(**fields), "pr-ready") == []


def test_a_pull_can_be_both_failing_and_ready() -> None:
    model = with_pull(checks=FAILING, merge_state="clean")
    assert [i.rule for i in model.attention] == ["pr-failing", "pr-ready"]


# --- R5 session-waiting, R6 session-failed


def with_session(**fields: object) -> ReadModel:
    return joined(issues=TREE, sessions=[session("s1", **fields)])


@pytest.mark.parametrize(
    "fields",
    [
        {"pending_approvals": 2},
        {"waiting": True},
        {"waiting": True, "pending_approvals": None, "state": "idle"},
    ],
)
def test_r5_fires_for_a_live_session_with_pending_approvals_or_waiting(
    fields: dict[str, object],
) -> None:
    assert fired(with_session(attached_to=EPIC, **fields), "session-waiting") == [
        {"severity": "act", "title": "s1", "ref": "session:s1", "url": None, "workstream": EPIC}
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"pending_approvals": None},
        {"pending_approvals": 3, "state": "stopped"},
        {"waiting": True, "state": "failed"},
    ],
)
def test_r5_does_not_fire_otherwise(fields: dict[str, object]) -> None:
    assert fired(with_session(**fields), "session-waiting") == []


def test_a_session_is_titled_by_its_name_when_it_has_one() -> None:
    model = with_session(name="guidance-lead", waiting=True)
    assert [(i.title, i.ref, i.workstream) for i in model.attention] == [
        ("guidance-lead", "session:s1", None)
    ]


@pytest.mark.parametrize("state", ["failed", "dead"])
@pytest.mark.parametrize(
    "ago", [timedelta(0), timedelta(hours=23, minutes=59), timedelta(hours=24)]
)
def test_r6_fires_for_a_session_that_failed_or_died_in_the_last_24_hours(
    state: str, ago: timedelta
) -> None:
    model = with_session(state=state, ended_at=NOW - ago, attached_to=EPIC)
    assert fired(model, "session-failed") == [
        {"severity": "watch", "title": "s1", "ref": "session:s1", "url": None, "workstream": EPIC}
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"state": "failed", "ended_at": NOW - timedelta(hours=24, seconds=1)},
        {"state": "dead", "ended_at": NOW - timedelta(days=6)},
        {"state": "stopped", "ended_at": NOW - timedelta(minutes=1)},
        {"state": "busy"},
        {"state": "idle"},
    ],
)
def test_r6_does_not_fire_otherwise(fields: dict[str, object]) -> None:
    assert fired(with_session(**fields), "session-failed") == []


def test_r6_measures_its_24_hours_from_the_clock_handed_in() -> None:
    """G9: the app's clock when it answers, not the snapshot's."""
    record: SessionRecord = session("s1", state="failed", ended_at=NOW - timedelta(hours=30))
    assert refs(joined(sessions=[record], now=NOW), "session-failed") == []
    earlier = NOW - timedelta(hours=7)
    assert refs(joined(sessions=[record], now=earlier), "session-failed") == ["session:s1"]


# --- R7 issue-ready, R8 issue-orphan


def test_r7_fires_for_an_open_leaf_in_a_workstream_with_nothing_holding_it() -> None:
    model = joined(issues=[issue(EPIC, sub_issues_total=1), issue("acme/launchpad#2", parent=EPIC)])
    assert fired(model, "issue-ready") == [
        {
            "severity": "watch",
            "title": "Issue acme/launchpad#2",
            "ref": "acme/launchpad#2",
            "url": "https://github.com/acme/launchpad/issues/2",
            "workstream": EPIC,
        }
    ]
    assert model.cards[0].ready == 1


def test_r7_does_not_fire_for_what_is_held_closed_or_the_epic_itself() -> None:
    held: list[GithubPull] = [pull("acme/rocket#20", closes=["acme/rocket#4"])]
    model = joined(
        issues=[
            issue(EPIC, sub_issues_total=5),
            issue("acme/rocket#2", parent=EPIC, state="closed"),
            issue("acme/rocket#3", parent=EPIC, blocked_by=["acme/rocket#4"]),
            issue("acme/rocket#4", parent=EPIC),  # an open PR closes it
            issue("acme/rocket#5", parent=EPIC, sub_issues_total=1),  # an open child
            issue("acme/rocket#6", parent="acme/rocket#5", blocked_by=["acme/rocket#404"]),
        ],
        pulls=held,
    )
    assert fired(model, "issue-ready") == []
    assert model.cards[0].ready == 0


def test_r7_and_the_cards_ready_count_the_same_issues() -> None:
    model = joined(
        issues=[
            issue(EPIC, sub_issues_total=3),
            *(issue(f"acme/rocket#{n}", parent=EPIC) for n in (2, 3)),
            issue("acme/rocket#4", parent=EPIC, blocked_by=["acme/rocket#2"]),
        ]
    )
    assert refs(model, "issue-ready") == ["acme/rocket#2", "acme/rocket#3"]
    assert (model.cards[0].ready, model.cards[0].attention.watch) == (2, 2)


def test_r8_fires_for_an_open_issue_in_no_workstream() -> None:
    """G7: no epic above it, a closed root above it, or a parent the snapshot lacks."""
    model = joined(
        issues=[
            issue("acme/rocket#3", title="Alone"),
            issue("acme/rocket#4", state="closed", sub_issues_total=1),
            issue("acme/rocket#5", parent="acme/rocket#4", title="Under a closed root"),
            issue("acme/rocket#6", parent="acme/rocket#404", title="Parent not in the snapshot"),
        ]
    )
    assert fired(model, "issue-orphan") == [
        {
            "severity": "watch",
            "title": title,
            "ref": ref,
            "url": f"https://github.com/acme/rocket/issues/{ref[-1]}",
            "workstream": None,
        }
        for title, ref in (
            ("Alone", "acme/rocket#3"),
            ("Parent not in the snapshot", "acme/rocket#6"),
            ("Under a closed root", "acme/rocket#5"),
        )
    ]


def test_r8_does_not_fire_for_an_epic_its_tree_or_a_closed_issue() -> None:
    model = joined(
        issues=[
            issue(EPIC, sub_issues_total=1),
            issue("acme/rocket#2", parent=EPIC, sub_issues_total=1),
            issue("acme/rocket#3", parent="acme/rocket#2"),
            issue("acme/rocket#4", state="closed"),
        ]
    )
    assert fired(model, "issue-orphan") == []


# --- the list as a whole


def test_the_counts_and_each_cards_attention_count_the_items() -> None:
    other = "acme/launchpad#1"
    model = joined(
        issues=[
            *TREE,
            issue(other, sub_issues_total=1),
            issue("acme/launchpad#2", parent=other),  # ready: watch, other
            issue("acme/launchpad#3"),  # orphan: watch, no workstream
        ],
        pulls=[
            pull("acme/rocket#9", closes=["acme/rocket#2"], merge_state="clean"),  # act, EPIC
            pull("acme/rocket#10", closes=[EPIC], checks=FAILING),  # act, EPIC
        ],
        sessions=[session("s1", attached_to=other, waiting=True)],  # act, other
    )
    assert (model.counts.attention_act, model.counts.attention_watch) == (3, 2)
    assert {card.id: card.attention.model_dump() for card in model.cards} == {
        EPIC: {"act": 2, "watch": 0},
        other: {"act": 1, "watch": 1},
    }
