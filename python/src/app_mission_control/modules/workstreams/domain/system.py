"""The Mac's resources (design D21): the system view, and each live session's share of it."""

from collections.abc import Mapping, Sequence

from app_mission_control.modules.snapshots.ports.models import (
    LIVE_STATES,
    SessionRecord,
    SystemData,
    SystemUsage,
)
from app_mission_control.modules.workstreams.domain.models import (
    Session,
    SessionResources,
    SourceFreshness,
    SystemSessionRow,
    SystemView,
)


def resources_of(
    records: Sequence[SessionRecord], system: SystemData | None, fresh: SourceFreshness | None
) -> dict[str, SessionResources]:
    """What each live session of ``records`` used, by its id; nothing from a stale snapshot.

    An old measurement is not what a session uses now, and a session that has ended uses
    nothing: neither has an entry, which the reader is told as "not known".
    """
    if system is None or fresh is None or fresh.stale:
        return {}
    live = {record.session_id for record in records if record.state in LIVE_STATES}
    return {
        measured.session_id: SessionResources(
            cpu_percent=measured.cpu_percent,
            memory_bytes=measured.memory_bytes,
            processes=measured.processes,
            measured_at=fresh.collected_at,
        )
        for measured in system.sessions
        if measured.session_id in live
    }


def system_view(system: SystemData, sessions: Sequence[Session]) -> SystemView:
    """The view of ``system``, its sessions named from the placed ``sessions``."""
    by_id: Mapping[str, Session] = {session.session_id: session for session in sessions}
    rows = [
        SystemSessionRow.model_validate(
            {
                **measured.model_dump(),
                "name": known.name if known is not None else None,
                "account": known.account if known is not None else None,
                "workstream": known.workstream if known is not None else None,
            }
        )
        for measured in sorted(system.sessions, key=lambda s: (-s.memory_bytes, s.session_id))
        for known in (by_id.get(measured.session_id),)
    ]
    attributed = SystemUsage(
        # Each share is rounded, so their sum can pass the whole by a little.
        cpu_percent=min(100.0, round(sum(row.cpu_percent for row in rows), 1)),
        memory_bytes=sum(row.memory_bytes for row in rows),
        processes=sum(row.processes for row in rows),
    )
    traced = attributed.cpu_percent + system.other.cpu_percent
    return SystemView(
        machine=system.machine,
        attributed=attributed,
        other=system.other,
        untraced_cpu_percent=max(0.0, round(system.machine.cpu_percent - traced, 1)),
        sessions=rows,
    )
