"""A ref's number has no length bound in the snapshot contract: the read model still answers.

Python refuses to parse an ``int`` of more than 4,300 digits, so no ordering may parse one.
"""

import pytest
from fastapi.testclient import TestClient

from app_mission_control.modules.workstreams.application.service import (
    WorkstreamsService,
)
from tests.modules.workstreams.builders import (
    issue,
    joined,
    milestone,
    pull,
    session,
    stored_github,
    stored_sessions,
)
from tests.modules.workstreams.fakes import FakeSnapshots

BASE = "/api/workstreams"
EPIC = "acme/rocket#1"
DIGITS = 5000
NINES = f"acme/rocket#{'9' * DIGITS}"
ONE_AND_ZEROS = f"acme/rocket#1{'0' * (DIGITS - 1)}"
OTHER = f"acme/launchpad#{'7' * DIGITS}"
URL = "https://github.com/acme/rocket/issues/2"


@pytest.mark.anyio
async def test_a_ref_number_too_long_for_an_int_is_ordered_and_answered(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {
        "github": stored_github(
            issues=[
                issue(EPIC, sub_issues_total=3),
                issue(NINES, parent=EPIC, url=URL, title="T"),
                issue(ONE_AND_ZEROS, parent=EPIC, url=URL, title="T", milestone=1),
                issue("acme/rocket#2", parent=EPIC, title="T"),
                issue(OTHER, url=URL, sub_issues_total=1),
            ],
            pulls=[
                pull(NINES, url=URL, head_ref="feat/x", state="closed", closes=[OTHER]),
                pull("acme/rocket#30", head_ref="feat/x", state="closed", closes=[ONE_AND_ZEROS]),
            ],
            milestones=[milestone("acme/rocket", 1)],
        ),
        "sessions": stored_sessions(
            [session("s1", repo="acme/rocket", branch="feat/x", state="stopped")]
        ),
    }
    overview = await service.overview()
    assert [card.id for card in overview.workstreams] == [OTHER, EPIC]
    assert [item.ref for item in overview.attention if item.rule == "issue-ready"] == [
        "acme/rocket#2",
        ONE_AND_ZEROS,
        NINES,
    ]
    tree = (await service.get(EPIC)).tree
    assert [child.ref for child in tree.children] == ["acme/rocket#2", ONE_AND_ZEROS, NINES]
    assert (await service.get(OTHER)).workstream.id == OTHER
    assert [p.ref for p in (await service.pulls()).pulls] == ["acme/rocket#30", NINES]
    assert [m.workstreams for m in (await service.milestones()).milestones] == [[EPIC]]
    (team,) = (await service.sessions()).teams
    assert (team.workstream, team.attach_reason) == (EPIC, "branch")  # the lower number wins


def test_numbers_order_as_numbers_whatever_their_length() -> None:
    numbers = ["9", "10", "99", "100", "1" + "0" * 30, "2" + "0" * 30, "9" * DIGITS]
    model = joined(pulls=[pull(f"acme/rocket#{n}", url=URL) for n in reversed(numbers)])
    assert [p.ref.rsplit("#", 1)[1] for p in model.pulls] == numbers


def test_an_item_number_too_long_for_an_int_is_a_422_not_a_500(client: TestClient) -> None:
    assert client.get(f"{BASE}/items/acme/rocket/{'9' * DIGITS}").status_code == 422
