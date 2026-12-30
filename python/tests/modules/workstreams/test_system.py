"""The system view and each session's share of the Mac (design D21), on invented data."""

from app_mission_control.modules.snapshots.ports.models import (
    SystemData,
)
from app_mission_control.modules.workstreams.domain.models import (
    Freshness,
)
from app_mission_control.modules.workstreams.domain.system import (
    system_view,
)
from tests.conftest import changed, example
from tests.modules.workstreams.builders import fresh, joined, session

ALL = Freshness(github=fresh(), sessions=fresh(), system=fresh())


def mac(*shares: tuple[str, float, int], busy: float = 50.0, other: float = 10.0) -> SystemData:
    """The example's machine, with these sessions as (id, CPU, bytes)."""
    document = changed(example("snapshot-system"), ("data", "machine", "cpu_percent"), busy)
    document = changed(document, ("data", "other", "cpu_percent"), other)
    sessions = [
        {"session_id": name, "cpu_percent": cpu, "memory_bytes": size, "processes": 1}
        for name, cpu, size in shares
    ]
    return SystemData.model_validate(changed(document, ("data", "sessions"), sessions)["data"])


def test_only_a_live_session_that_was_measured_has_a_share() -> None:
    model = joined(
        sessions=[session("live"), session("unmeasured"), session("over", state="stopped")],
        system=mac(("live", 2.0, 5), ("over", 3.0, 6)),
        freshness=ALL,
    )
    shares = {answered.session_id: answered.resources for answered in model.sessions}
    assert shares["live"] is not None
    assert (shares["live"].cpu_percent, shares["live"].memory_bytes) == (2.0, 5)
    assert (shares["unmeasured"], shares["over"]) == (None, None)


def test_the_largest_comes_first_and_one_the_sessions_source_lacks_is_kept_unnamed() -> None:
    data = mac(("small", 1.0, 1), ("b", 2.0, 9), ("a", 3.0, 9))
    model = joined(sessions=[session("a", name="lead")], system=data, freshness=ALL)
    view = system_view(data, model.sessions)
    assert [(row.session_id, row.name) for row in view.sessions] == [
        ("a", "lead"),
        ("b", None),
        ("small", None),
    ]
    assert (view.attributed.cpu_percent, view.attributed.memory_bytes) == (6.0, 19)
    assert view.untraced_cpu_percent == 34.0


def test_parts_that_round_past_the_whole_leave_nothing_untraced() -> None:
    assert system_view(mac(("a", 45.0, 1)), []).untraced_cpu_percent == 0.0
