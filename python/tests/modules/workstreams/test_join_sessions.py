"""Sessions attach by evidence only, first match wins (design D6, G5, G8), on invented data."""

import pytest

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
from app_mission_control.modules.workstreams.domain.sessions import (
    branch_numbers,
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


# --- step 3: the branch names an issue or a PR of its repo (G12)

BRANCH_REFERENCES = [
    "2-fix-the-loop",  # as GitHub names a branch made from an issue
    "2_fix",
    "feat/2-fix-the-loop",  # after one prefix
    "10-follow-up",  # the number of a PR that is in the workstream
    "issue-2",
    "Issue-2",  # the two words before a number are taken in any case
    "ISSUE_2",
    "gh-2",
    "GH-2-loop",
    "fix/issue_2-loop",
    "#2",
    "#2-fix",
    "fix/#2",
    "rocket-2",  # the repo's own name, then the number: the whole branch
    "Rocket_2",
    "rocket#2",
    "acme/rocket#2",  # its owner/name too
    "ACME/Rocket#2",
    "acme/rocket-2",
    "fix/issue-2",
    "wip/#2",  # a prefix that is no repo the snapshots hold
    # Kept on trust (Q11 of https://github.com/Richard-Lynch/app-mission-control/pull/50): each
    # has a form of G12 and may not mean the issue.
    "2-way-merge",  # a count, in the form GitHub gives an issue's branch
    "initech/issue-2",  # another owner's repo, which no snapshot holds: read as a prefix
]
# Kept on trust (Q11), where the repo has that issue in a workstream: a count and a year.
COUNTS_AND_YEARS = [("3-way-merge", 3), ("2026-plans", 2026)]
# Kept on trust too (Q11): the repo's name and a number is a version where the repo is named
# after a product. In ``acme/python``, each of these is read as issue 3.
PRODUCT_VERSIONS = [
    {"branch": "python-3"},
    {"name": "python-3 upgrade"},
    {"name": "upgrade to python-3"},
]
NO_BRANCH_REFERENCE = [
    # a number alone, or one that is no item in a workstream
    "fix-2",
    "review-2",
    "v2",
    "2",
    "02-fix",  # no issue has a leading zero
    "2fast",
    "20-fix",  # another number: nothing is #20
    "3-fix",  # an issue of the repo, in no workstream
    "404-fix",  # no such issue
    "main",
    # versions, counters and dates
    "release-2.0",
    "release/2-0",
    "release/2",
    "2-0-stable",
    "renovate/2-x",
    "hotfix/1-2",
    "user/2",
    "v/2",
    "issues/2",
    "issue/2",
    "issues-2",
    "GH2",
    "github.com/acme/rocket/issues/2",
    "issue-2.1",
    "issue-2-0",
    "#2.5",
    "#2-0",
    "2026-12-24-notes",
    "rocket-2-0",
    "rocket-2.1",
    "rocket-2-upgrade",  # the repo-name form is the whole branch, or it is a version of it
    # a form inside a longer branch
    "feat/deep/2-fix",  # only one prefix
    "fix-#2",
    "fix-issue-2",
    "wip/rocket-2",
    # another repo's item is not this repo's
    "launchpad/#2",  # a prefix that is another repo's name, or its owner
    "launchpad/2-fix-the-loop",
    "Launchpad/issue-2",
    "launchpad-2",
    "launchpad#2",
    "initech/api#2",
    "initech/rocket#2",
    "sprocket-2",  # not the repo's name, only its end
    "sprocket#2",
    "other-rocket-2",
]


@pytest.mark.parametrize("branch", BRANCH_REFERENCES)
def test_a_branch_that_names_an_issue_or_pull_of_its_repo_in_a_workstream_attaches(
    branch: str,
) -> None:
    assert placed([session("s1", repo="acme/rocket", branch=branch)])["s1"] == (EPIC, "branch-ref")


@pytest.mark.parametrize("branch", NO_BRANCH_REFERENCE)
def test_a_branch_that_names_nothing_in_a_workstream_is_no_evidence(branch: str) -> None:
    assert placed([session("s1", repo="acme/rocket", branch=branch)])["s1"] == (None, None)


def test_a_prefix_that_names_a_repo_only_a_session_is_in_is_another_repos_too() -> None:
    """``initech/`` is no ordinary prefix once a snapshot holds a repo of that owner."""
    sessions = [
        session("s1", repo="acme/rocket", branch="initech/issue-2"),
        session("s2", repo="acme/rocket", branch="api/#2"),
        session("s3", repo="acme/rocket", branch="acme/issue-2"),  # its own owner
        session("s4", repo="acme/rocket", branch="rocket/#2"),  # its own name
        session("other", repo="initech/api"),
    ]
    found = placed(sessions)
    assert [found[key] for key in ("s1", "s2", "s3", "s4")] == [
        (None, None),
        (None, None),
        (EPIC, "branch-ref"),
        (EPIC, "branch-ref"),
    ]


@pytest.mark.parametrize(
    "branch",
    [
        "docs/2-update-readme",
        "fix/2-loop",
        "feature/2-thing",
        "release/issue-2",
        "ada-example/2-fix-loop",  # a login used as a prefix, where it owns held repos
    ],
)
def test_an_ordinary_prefix_that_is_a_held_repos_owner_or_name_is_refused_too(branch: str) -> None:
    """Q11 (e) of https://github.com/Richard-Lynch/app-mission-control/pull/50: the price of
    refusing another repo's prefix. The session is left unattached, never attached wrongly;
    with none of those repos held, the same branch attaches."""
    held = ["acme/docs", "acme/fix", "acme/release", "Initech/Feature", "ada-example/notes"]
    others = [session(f"in-{n}", repo=repo) for n, repo in enumerate(held)]
    one = session("s1", repo="acme/rocket", branch=branch)
    assert placed([one, *others])["s1"] == (None, None)
    assert placed([one])["s1"] == (EPIC, "branch-ref")


def test_a_prefix_that_names_a_repo_the_snapshot_lists_is_another_repos() -> None:
    assert branch_numbers("silo/#2", "acme/rocket", frozenset({"acme", "silo"})) == []
    assert branch_numbers("feat/#2", "acme/rocket", frozenset({"acme", "silo"})) == ["2"]


@pytest.mark.parametrize(("branch", "number"), COUNTS_AND_YEARS)
def test_a_count_or_a_year_in_the_form_of_an_issues_branch_is_read_as_the_issue(
    branch: str, number: int
) -> None:
    issues = [
        issue("acme/rocket#1", sub_issues_total=1),
        issue(f"acme/rocket#{number}", parent="acme/rocket#1"),
    ]
    found = placed([session("s1", repo="acme/rocket", branch=branch)], pulls=[], issues=issues)
    assert found["s1"] == (EPIC, "branch-ref")


@pytest.mark.parametrize("where", PRODUCT_VERSIONS)
def test_the_repos_name_and_a_number_is_read_as_its_issue_also_where_it_is_a_version(
    where: dict[str, str],
) -> None:
    issues = [
        issue("acme/python#1", sub_issues_total=1),
        issue("acme/python#3", parent="acme/python#1"),
    ]
    [reason] = where
    found = placed([session("s1", repo="acme/python", **where)], pulls=[], issues=issues)
    assert found["s1"] == ("acme/python#1", f"{reason}-ref")


def test_a_version_of_the_repos_own_name_is_no_reference() -> None:
    """``python-3-upgrade`` in ``acme/python`` names Python 3, not the repo's issue 3."""
    issues = [
        issue("acme/python#1", sub_issues_total=1),
        issue("acme/python#3", parent="acme/python#1"),
    ]
    sessions = [
        session("upgrade", repo="acme/python", branch="python-3-upgrade", name="python-3-upgrade"),
        session("issue", repo="acme/python", branch="python-3"),
    ]
    assert placed(sessions, pulls=[], issues=issues) == {
        "upgrade": (None, None),
        "issue": ("acme/python#1", "branch-ref"),
    }


def test_a_number_is_read_in_the_sessions_own_repo_and_needs_one() -> None:
    sessions = [
        session("pad", repo="acme/launchpad", branch="2-fix"),
        session("no-repo", branch="2-fix"),
        session("elsewhere", repo="acme/zeppelin", branch="2-fix"),
    ]
    assert placed(sessions) == {
        "pad": (OTHER, "branch-ref"),
        "no-repo": (None, None),
        "elsewhere": (None, None),
    }


def test_numbers_that_name_two_workstreams_are_no_evidence_and_nothing_is_picked() -> None:
    issues = [
        *ISSUES,
        issue("acme/rocket#4", sub_issues_total=1),
        issue("acme/rocket#5", parent="acme/rocket#4"),
    ]
    sessions = [
        session("two", repo="acme/rocket", name="rocket-2 rocket-5"),
        session("same", repo="acme/rocket", name="rocket-2 issue-1"),  # both in one workstream
        session("one-known", repo="acme/rocket", name="rocket-2 gh-404"),  # the other names nothing
    ]
    assert placed(sessions, issues=issues) == {
        "two": (None, None),
        "same": (EPIC, "name-ref"),
        "one-known": (EPIC, "name-ref"),
    }


# --- step 4: the name names an issue or a PR of its repo (G12)

NAME_REFERENCES = [
    "#2",  # the whole name
    "rocket-2",
    "Rocket#2 loop",  # a whole word of the name
    "review rocket_10",
    "review Rocket#2 loop",
    "issue-2",
    "fix Issue-2 again",
    "GH-2",
]
NO_NAME_REFERENCE = [
    "2-fix-the-loop",  # a leading number is a branch's convention, not a name's
    "review-2",
    "#3",  # in no workstream
    # prose: a count, a colour, a version
    "fix #2",
    "attempt #2",
    "take #2 of the fix",
    "#2.5",
    "colour #2a2b2c",
    "a#2b",
    "#2 #2",
    "rocket-2b",
    "rocket-v2",
    "rocket-2-0",
    "rocket-2.1",
    "rocket-2-upgrade",
    "issue-2-0",
    "issues-2",
    "issue 2",
    "GH2",
    "fix-issue-2",
    # another repo's item is not this repo's
    "launchpad-2",
    "launchpad#2",
    "see api#2",
    "sprocket#2",
    "other-rocket-2",
]


@pytest.mark.parametrize("name", NAME_REFERENCES)
def test_a_name_that_names_an_issue_or_pull_of_its_repo_in_a_workstream_attaches(name: str) -> None:
    assert placed([session("s1", name=name, repo="acme/rocket")])["s1"] == (EPIC, "name-ref")


@pytest.mark.parametrize("name", NO_NAME_REFERENCE)
def test_a_name_that_names_nothing_in_a_workstream_is_no_evidence(name: str) -> None:
    assert placed([session("s1", name=name, repo="acme/rocket")])["s1"] == (None, None)


def test_a_name_names_nothing_without_a_repo() -> None:
    assert placed([session("s1", name="#2")])["s1"] == (None, None)


# --- the order of evidence (D6): first match wins


def test_each_kind_of_evidence_wins_over_every_one_after_it() -> None:
    """Explicit, then the PR's head branch, then the branch's number, then the name's, then
    lineage: each session carries every kind from its own down, each pointing somewhere else."""
    issues = [
        *ISSUES,
        *(
            node
            for number in (20, 30, 40)
            for node in (
                issue(f"acme/rocket#{number}", sub_issues_total=1),
                issue(f"acme/rocket#{number + 1}", parent=f"acme/rocket#{number}"),
            )
        ),
    ]
    # The head branch of a PR in workstream #20 names an issue of #30; the names name #40.
    head = pull("acme/rocket#12", head_ref="31-on-a-pull", closes=["acme/rocket#21"])
    sessions = [
        session("root", attached_to=OTHER),
        session(
            "explicit",
            attached_to=EPIC,
            repo="acme/rocket",
            branch="31-on-a-pull",
            name="#41",
            parent_session_id="root",
        ),
        session(
            "branch",
            repo="acme/rocket",
            branch="31-on-a-pull",
            name="#41",
            parent_session_id="root",
        ),
        session(
            "branch-ref",
            repo="acme/rocket",
            branch="31-loose",
            name="#41",
            parent_session_id="root",
        ),
        session(
            "name-ref", repo="acme/rocket", branch="main", name="#41", parent_session_id="root"
        ),
        session(
            "lineage", repo="acme/rocket", branch="main", name="tidy", parent_session_id="root"
        ),
    ]
    assert placed(sessions, pulls=[head], issues=issues) == {
        "root": (OTHER, "explicit"),
        "explicit": (EPIC, "explicit"),
        "branch": ("acme/rocket#20", "branch"),
        "branch-ref": ("acme/rocket#30", "branch-ref"),
        "name-ref": ("acme/rocket#40", "name-ref"),
        "lineage": (OTHER, "lineage"),
    }


def test_explicit_evidence_that_names_no_workstream_falls_through_to_the_next_kinds() -> None:
    sessions = [
        session("s1", attached_to="acme/rocket#3", repo="acme/rocket", branch="2-fix"),
        session("s2", attached_to="acme/rocket#404", repo="acme/rocket", name="#2"),
    ]
    assert placed(sessions) == {"s1": (EPIC, "branch-ref"), "s2": (EPIC, "name-ref")}


# --- weak evidence: in a repo, workstream unknown


def test_a_session_known_only_to_be_in_a_repo_is_in_no_workstream_and_counted_in_its_repo() -> None:
    """On the default branch of a repo that has workstreams: nothing says which it works on, so
    it is not attached to one, even where the repo has only one. It keeps its repo."""
    issues = ISSUES[:2]  # acme/rocket has exactly one workstream
    sessions = [
        session("on-main", repo="acme/rocket", branch="main", name="tidy-up"),
        session("ended", repo="acme/rocket", branch="main", state="stopped"),
        session("nowhere"),
    ]
    model = model_of(sessions, pulls=[], issues=issues)
    assert {s.session_id: (s.repo, s.workstream, s.attach_reason) for s in model.sessions} == {
        "on-main": ("acme/rocket", None, None),
        "ended": ("acme/rocket", None, None),
        "nowhere": (None, None, None),
    }
    assert [row.model_dump() for row in model.unattached] == [
        {"repo": "acme/rocket", "open_issues": 0, "open_pulls": 0, "live_sessions": 1},
        {"repo": None, "open_issues": 0, "open_pulls": 0, "live_sessions": 1},
    ]


# --- step 5: crew lineage


def test_lineage_follows_an_ancestor_attached_by_its_branch_or_its_name() -> None:
    sessions = [
        session("lead", repo="acme/rocket", branch="2-fix"),
        session("worker", parent_session_id="lead"),
        session("named", repo="acme/launchpad", name="launchpad-2"),
        session("helper", parent_session_id="named"),
    ]
    assert placed(sessions) == {
        "lead": (EPIC, "branch-ref"),
        "worker": (EPIC, "lineage"),
        "named": (OTHER, "name-ref"),
        "helper": (OTHER, "lineage"),
    }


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
    added = {"last_activity_at", "workstream", "attach_reason", "resources"}
    assert answered.model_dump(exclude=added) == record.model_dump(exclude={"attached_to"})
