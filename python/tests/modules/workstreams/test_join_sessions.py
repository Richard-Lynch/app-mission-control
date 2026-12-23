"""Sessions attach by evidence only, first match wins (design D6, G5, G8), on invented data."""

from app_mission_control.modules.snapshots.ports.models import (
    GithubIssue,
    GithubPull,
    SessionRecord,
)
from app_mission_control.modules.workstreams.domain.join import (
    ReadModel,
)
from app_mission_control.modules.workstreams.domain.models import (
    SessionNode,
)
from tests.modules.workstreams.builders import at, issue, joined, pull, session

EPIC = "acme/rocket#1"
OTHER = "acme/launchpad#1"
ISSUES = [
    issue(EPIC, sub_issues_total=1),
    issue("acme/rocket#2", parent=EPIC),
    issue(OTHER, sub_issues_total=1),
    issue("acme/launchpad#2", parent=OTHER),
    issue("acme/rocket#3"),  # in no workstream
]
ROCKET = pull("acme/rocket#10", head_ref="feat/loop", closes=["acme/rocket#2"])
LAUNCHPAD = pull("acme/launchpad#10", head_ref="feat/pad", closes=["acme/launchpad#2"])
LOOSE = pull("acme/rocket#11", head_ref="feat/loose", closes=["acme/rocket#3"])


def placed(
    sessions: list[SessionRecord],
    pulls: list[GithubPull] | None = None,
    issues: list[GithubIssue] | None = None,
) -> dict[str, tuple[str | None, str | None]]:
    model = model_of(sessions, pulls, issues)
    return {s.session_id: (s.workstream, s.attach_reason) for s in model.sessions}


def model_of(
    sessions: list[SessionRecord],
    pulls: list[GithubPull] | None = None,
    issues: list[GithubIssue] | None = None,
) -> ReadModel:
    return joined(
        issues=ISSUES if issues is None else issues,
        pulls=[ROCKET, LAUNCHPAD, LOOSE] if pulls is None else pulls,
        sessions=sessions,
    )


def shape(node: SessionNode) -> tuple[str, list[object]]:
    return node.session_id, [shape(child) for child in node.children]


# --- step 1: explicit


def test_an_explicit_attachment_wins_over_the_branch_and_the_lineage() -> None:
    sessions = [
        session("parent", repo="acme/rocket", branch="feat/loop"),
        session(
            "s1",
            attached_to=OTHER,
            repo="acme/rocket",
            branch="feat/loop",
            parent_session_id="parent",
        ),
    ]
    assert placed(sessions)["s1"] == (OTHER, "explicit")


def test_an_explicit_attachment_to_an_issue_in_a_tree_takes_its_workstream() -> None:
    assert placed([session("s1", attached_to="acme/rocket#2")])["s1"] == (EPIC, "explicit")


def test_an_explicit_attachment_to_what_is_no_workstream_is_no_evidence() -> None:
    """The next step is tried: here the branch, and with none, nothing."""
    sessions = [
        session("s1", attached_to="acme/rocket#3", repo="acme/rocket", branch="feat/loop"),
        session("s2", attached_to="acme/rocket#404"),
    ]
    assert placed(sessions) == {"s1": (EPIC, "branch"), "s2": (None, None)}


# --- step 2: branch -> PR -> issue -> epic


def test_a_session_attaches_by_the_head_branch_of_a_pull_in_a_workstream() -> None:
    sessions = [
        session("s1", repo="acme/rocket", branch="feat/loop"),
        session("s2", repo="acme/launchpad", branch="feat/pad"),
    ]
    assert placed(sessions) == {"s1": (EPIC, "branch"), "s2": (OTHER, "branch")}


def test_the_repo_and_the_branch_must_both_be_set_and_both_match() -> None:
    sessions = [
        session("other-repo", repo="acme/launchpad", branch="feat/loop"),
        session("other-branch", repo="acme/rocket", branch="feat/loo"),
        session("no-branch", repo="acme/rocket"),
        session("no-repo", branch="feat/loop"),
        session("default-branch", repo="acme/rocket", branch="main"),
    ]
    assert set(placed(sessions).values()) == {(None, None)}


def test_a_same_repo_pull_from_the_default_branch_takes_every_session_on_it() -> None:
    """G5: the rule knows no default branch. A PR whose head is ``main`` in its own repo (a PR
    from ``main`` into a release branch, say) is evidence for every session sitting on ``main``
    there that is not attached explicitly (D6: that comes first), and for none on ``main`` of
    another repo."""
    release = pull(
        "acme/rocket#12", head_ref="main", base_ref="release/1", closes=["acme/rocket#2"]
    )
    assert release.head_repo == "acme/rocket"
    sessions = [
        session("on-main-1", repo="acme/rocket", branch="main"),
        session("on-main-2", repo="acme/rocket", branch="main"),
        session("on-main-explicit", repo="acme/rocket", branch="main", attached_to=OTHER),
        session("elsewhere", repo="acme/launchpad", branch="main"),
    ]
    model = model_of(sessions, [release])
    assert {s.session_id: (s.workstream, s.attach_reason) for s in model.sessions} == {
        "on-main-1": (EPIC, "branch"),
        "on-main-2": (EPIC, "branch"),
        "on-main-explicit": (OTHER, "explicit"),
        "elsewhere": (None, None),
    }
    # The PR lists every session on its head branch, attached to it or not (G5's last sentence).
    assert sorted(model.pulls[0].sessions) == ["on-main-1", "on-main-2", "on-main-explicit"]


def test_a_forks_pull_does_not_take_a_session_on_the_same_branch_name() -> None:
    """A fork's PR from its ``main`` is not the repo's ``main``: the head repo must match (G5)."""
    fork = pull(
        "acme/rocket#12", head_ref="main", head_repo="zed-example/rocket", closes=["acme/rocket#2"]
    )
    sessions = [
        session("in-the-repo", repo="acme/rocket", branch="main"),
        session("in-the-fork", repo="zed-example/rocket", branch="main"),
    ]
    model = model_of(sessions, [fork])
    assert {s.session_id: (s.workstream, s.attach_reason) for s in model.sessions} == {
        "in-the-repo": (None, None),
        "in-the-fork": (EPIC, "branch"),
    }
    assert model.pulls[0].sessions == ["in-the-fork"]


def test_a_pull_whose_head_repo_is_not_known_takes_no_session_by_its_branch() -> None:
    """A deleted fork, or a snapshot from before the field: null, and so no evidence."""
    for unknown in (
        pull("acme/rocket#12", head_ref="main", head_repo=None, closes=["acme/rocket#2"]),
        GithubPull.model_validate(
            {
                key: value
                for key, value in ROCKET.model_dump(mode="json").items()
                if key != "head_repo"
            }
        ),
    ):
        assert unknown.head_repo is None
        on_it = session("s1", repo="acme/rocket", branch=unknown.head_ref)
        model = model_of([on_it], [unknown])
        assert (model.sessions[0].workstream, model.sessions[0].attach_reason) == (None, None)
        assert model.pulls[0].sessions == []


def test_the_branch_of_a_pull_in_no_workstream_attaches_nothing() -> None:
    """Yet the PR still lists the session: G5's last sentence."""
    model = model_of([session("s1", repo="acme/rocket", branch="feat/loose")])
    assert (model.sessions[0].workstream, model.sessions[0].attach_reason) == (None, None)
    assert {p.ref: p.sessions for p in model.pulls} == {
        "acme/launchpad#10": [],
        "acme/rocket#10": [],
        "acme/rocket#11": ["s1"],
    }


def test_of_several_pulls_on_a_branch_an_open_one_wins() -> None:
    pulls = [
        pull(
            "acme/rocket#10",
            head_ref="feat/x",
            state="merged",
            updated_at=at(1),
            closes=["acme/rocket#2"],
        ),
        pull("acme/rocket#12", head_ref="feat/x", updated_at=at(9), closes=["acme/launchpad#2"]),
    ]
    assert placed([session("s1", repo="acme/rocket", branch="feat/x")], pulls)["s1"] == (
        OTHER,
        "branch",
    )


def test_then_the_latest_updated_then_the_lowest_number() -> None:
    def on_x(ref: str, closes: str, hours_ago: float) -> GithubPull:
        return pull(
            ref, head_ref="feat/x", state="closed", updated_at=at(hours_ago), closes=[closes]
        )

    one = [session("s1", repo="acme/rocket", branch="feat/x")]
    latest = [
        on_x("acme/rocket#10", "acme/rocket#2", 5),
        on_x("acme/rocket#12", "acme/launchpad#2", 2),
    ]
    assert placed(one, latest)["s1"] == (OTHER, "branch")
    lowest = [
        on_x("acme/rocket#12", "acme/launchpad#2", 2),
        on_x("acme/rocket#9", "acme/rocket#2", 2),
    ]
    assert placed(one, lowest)["s1"] == (EPIC, "branch")
    # a pull in no workstream is not a candidate, however fresh
    loose = [on_x("acme/rocket#10", "acme/rocket#2", 5), on_x("acme/rocket#12", "acme/rocket#3", 1)]
    assert placed(one, loose)["s1"] == (EPIC, "branch")


def test_a_pull_lists_every_session_on_its_head_branch_by_start() -> None:
    sessions = [
        session("late", repo="acme/rocket", branch="feat/loop", started_at=at(1)),
        session("early", repo="acme/rocket", branch="feat/loop", started_at=at(9)),
        session(
            "explicit", repo="acme/rocket", branch="feat/loop", started_at=at(5), attached_to=OTHER
        ),
        session("elsewhere", repo="acme/launchpad", branch="feat/loop"),
    ]
    model = model_of(sessions)
    assert {p.ref: p.sessions for p in model.pulls}["acme/rocket#10"] == [
        "early",
        "explicit",
        "late",
    ]


# --- step 3: crew lineage


def test_a_session_takes_the_workstream_of_its_nearest_attached_ancestor() -> None:
    sessions = [
        session("root", attached_to=OTHER),
        session("lead", repo="acme/rocket", branch="feat/loop", parent_session_id="root"),
        session("worker", parent_session_id="lead"),
        session("helper", parent_session_id="worker"),  # through an ancestor attached by lineage
    ]
    assert placed(sessions) == {
        "root": (OTHER, "explicit"),
        "lead": (EPIC, "branch"),
        "worker": (EPIC, "lineage"),
        "helper": (EPIC, "lineage"),
    }


def test_lineage_never_flows_down_to_a_parent_or_across_to_a_sibling() -> None:
    sessions = [
        session("root"),
        session("attached", attached_to=EPIC, parent_session_id="root"),
        session("sibling", parent_session_id="root"),
    ]
    assert placed(sessions) == {
        "root": (None, None),
        "attached": (EPIC, "explicit"),
        "sibling": (None, None),
    }


def test_a_missing_parent_or_a_cycle_of_parents_attaches_nothing_and_ends() -> None:
    sessions = [
        session("lost", parent_session_id="gone"),
        session("a", parent_session_id="b"),
        session("b", parent_session_id="a"),
        session("self", parent_session_id="self"),
    ]
    assert set(placed(sessions).values()) == {(None, None)}


# --- otherwise: unattached, per repo


def test_what_is_in_no_workstream_is_counted_per_repo_and_the_null_repo_row_is_last() -> None:
    """G8. Only open issues, open PRs and live sessions count; a row of zeros is omitted."""
    model = joined(
        issues=[
            *ISSUES,
            issue("acme/launchpad#7"),
            issue("acme/launchpad#8", state="closed"),
            issue("acme/zeppelin#1", state="closed"),
        ],
        pulls=[
            ROCKET,
            LOOSE,
            pull("acme/launchpad#20"),
            pull("acme/launchpad#21", draft=True, merge_state="draft"),
            pull("acme/launchpad#22", state="merged"),
        ],
        sessions=[
            session("attached", attached_to=EPIC, repo="acme/zeppelin"),
            session("s1", repo="acme/rocket", state="idle"),
            session("s2", repo="acme/zeppelin"),
            session("s3", repo="acme/zeppelin", state="stopped"),
            session("s4"),
            session("s5", state="idle"),
            session("s6", state="failed"),
            session("s7", repo="acme/Zeppelin"),  # code point order: upper case sorts first
        ],
    )
    assert [row.model_dump() for row in model.unattached] == [
        {"repo": "acme/Zeppelin", "open_issues": 0, "open_pulls": 0, "live_sessions": 1},
        {"repo": "acme/launchpad", "open_issues": 1, "open_pulls": 2, "live_sessions": 0},
        {"repo": "acme/rocket", "open_issues": 1, "open_pulls": 1, "live_sessions": 1},
        {"repo": "acme/zeppelin", "open_issues": 0, "open_pulls": 0, "live_sessions": 1},
        {"repo": None, "open_issues": 0, "open_pulls": 0, "live_sessions": 2},
    ]


def test_nothing_unattached_is_no_rows() -> None:
    model = model_of([session("s1", attached_to=EPIC)], pulls=[ROCKET], issues=ISSUES[:4])
    assert list(model.unattached) == []


# --- the forest by lineage, and a session's own fields


def test_teams_are_a_forest_by_lineage_and_a_missing_parent_makes_a_root() -> None:
    model = model_of(
        [
            session("lead", started_at=at(9)),
            session("worker-2", parent_session_id="lead", started_at=at(5)),
            session("worker-1", parent_session_id="lead", started_at=at(7)),
            session("helper", parent_session_id="worker-1", started_at=at(6)),
            session("lost", parent_session_id="gone", started_at=at(20)),
            session("solo", started_at=at(1)),
        ]
    )
    assert [shape(team) for team in model.teams] == [
        ("lost", []),
        ("lead", [("worker-1", [("helper", [])]), ("worker-2", [])]),
        ("solo", []),
    ]
    assert [s.session_id for s in model.sessions] == [
        "lost",
        "lead",
        "worker-1",
        "helper",
        "worker-2",
        "solo",
    ]


def test_sessions_in_a_cycle_of_parents_are_still_listed_once_each() -> None:
    model = model_of(
        [
            session("a", parent_session_id="c", started_at=at(3)),
            session("b", parent_session_id="a", started_at=at(2)),
            session("c", parent_session_id="b", started_at=at(1)),
            session("self", parent_session_id="self", started_at=at(9)),
            session("solo", started_at=at(5)),
        ]
    )
    assert [shape(team) for team in model.teams] == [
        ("self", []),
        ("solo", []),
        ("a", [("b", [("c", [])])]),
    ]


def test_a_session_listed_twice_is_one_session() -> None:
    model = model_of([session("s1"), session("s1")])
    assert [shape(team) for team in model.teams] == [("s1", [])]
    assert model.counts.live_sessions == 1


def test_last_activity_is_the_later_of_agent_and_user_else_the_start() -> None:
    model = model_of(
        [
            session("agent", started_at=at(9), last_agent_at=at(2), last_user_at=at(5)),
            session("user", started_at=at(8), last_agent_at=at(6), last_user_at=at(3)),
            session("one", started_at=at(7), last_user_at=at(4)),
            session("none", started_at=at(6)),
        ]
    )
    assert [s.last_activity_at for s in model.sessions] == [at(2), at(3), at(4), at(6)]


def test_a_session_keeps_its_fields_and_drops_attached_to() -> None:
    record = session(
        "s1", attached_to=EPIC, name="lead", repo="acme/rocket", pending_approvals=None
    )
    (answered,) = model_of([record]).sessions
    assert answered.model_dump(exclude={"last_activity_at", "workstream", "attach_reason"}) == (
        record.model_dump(exclude={"attached_to"})
    )
