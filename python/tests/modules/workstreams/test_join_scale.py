"""The join is linear in what it is given: a card never rescans every pull, session and item."""

import time

import pytest

from app_mission_control.modules.snapshots.ports.models import (
    GithubIssue,
    GithubMilestone,
    GithubPull,
    SessionRecord,
)
from app_mission_control.modules.workstreams.domain.join import (
    ReadModel,
)
from tests.modules.workstreams.builders import issue, joined, milestone, pull, session

WORKSTREAMS = 10_000
OTHERS = 3_000


def timed(
    issues: list[GithubIssue],
    pulls: list[GithubPull],
    sessions: list[SessionRecord],
    milestones: list[GithubMilestone],
) -> tuple[ReadModel, float]:
    started = time.perf_counter()
    model = joined(issues=issues, pulls=pulls, sessions=sessions, milestones=milestones)
    return model, time.perf_counter() - started


@pytest.mark.slow
def test_many_workstreams_and_many_pulls_cost_their_sum_not_their_product() -> None:
    """Joined together, the two halves cost about what they cost apart.

    Were each card to look at every pull, session, attention item and milestone, joining them
    together would take ten times as long as apart at this size; the bound allows three, and a
    second on top for a busy machine.
    """
    epics = [issue(f"acme/rocket#{n}", sub_issues_total=1) for n in range(1, WORKSTREAMS + 1)]
    pulls = [pull(f"acme/launchpad#{n}", merge_state="clean") for n in range(1, OTHERS + 1)]
    sessions = [session(f"s{n}", waiting=True) for n in range(OTHERS)]
    milestones = [milestone("acme/launchpad", n) for n in range(1, OTHERS + 1)]

    _, epics_alone = timed(epics, [], [], [])
    _, others_alone = timed([], pulls, sessions, milestones)
    model, together = timed(epics, pulls, sessions, milestones)

    assert (len(model.cards), len(model.pulls), len(model.sessions)) == (
        WORKSTREAMS,
        OTHERS,
        OTHERS,
    )
    assert (model.counts.attention_act, len(model.trees)) == (2 * OTHERS, WORKSTREAMS)
    apart = epics_alone + others_alone
    assert together < 3 * apart + 1, f"together {together:.1f} s, apart {apart:.1f} s"
