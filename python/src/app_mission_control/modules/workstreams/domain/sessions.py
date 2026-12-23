"""Sessions placed in workstreams by evidence only (design D6, G5), and the forest by lineage.

First match wins: an explicit ``attached_to``, then the session's branch (the head branch, in the
PR's head repo, of a PR that belongs to a workstream), then crew lineage (the nearest ancestor
attached by either of those). Anything else is unattached. An ``attached_to`` that names an issue
in a workstream's tree attaches to that workstream; one that names nothing in a workstream is no
evidence, and the next step is tried.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal

from app_mission_control.modules.snapshots.ports.models import (
    GithubPull,
    SessionRecord,
)
from app_mission_control.modules.workstreams.domain.models import (
    Pull,
    Session,
    SessionNode,
)
from app_mission_control.modules.workstreams.domain.order import (
    Number,
    assemble,
    number_of,
    session_key,
)

type AttachReason = Literal["explicit", "branch", "lineage"]
type Attachment = tuple[str, AttachReason]
type Branch = tuple[str, str]
"""A repo and a branch in it."""


def head_branch(pull: GithubPull) -> Branch | None:
    """The repo and branch a PR's commits come from (G5); None when the head repo is not known.

    A PR from a fork has its head branch in the fork, so a session in the PR's own repo on a
    branch of the same name (``main``, say) is not on it, and a session in the fork is.
    """
    return None if pull.head_repo is None else (pull.head_repo, pull.head_ref)


def last_activity(record: SessionRecord) -> datetime:
    """The later of the agent's and the user's last message; ``started_at`` when there is none."""
    times = [at for at in (record.last_agent_at, record.last_user_at) if at is not None]
    return max(times, default=record.started_at)


def unique_sessions(records: Sequence[SessionRecord]) -> list[SessionRecord]:
    """One record per ``session_id``, by ``started_at`` then ``session_id`` (G4)."""
    by_id = {record.session_id: record for record in records}
    return sorted(by_id.values(), key=session_key)


def sessions_by_branch(records: Sequence[SessionRecord]) -> dict[Branch, list[str]]:
    """The ids of the sessions on each repo's branch, in the order of ``records``."""
    found: dict[Branch, list[str]] = {}
    for record in records:
        if record.repo is not None and record.branch is not None:
            found.setdefault((record.repo, record.branch), []).append(record.session_id)
    return found


def _branch_preference(pull: Pull) -> tuple[bool, float, Number]:
    """G5: an open PR first, then the latest ``updated_at``, then the lowest number."""
    return pull.state != "open", -pull.updated_at.timestamp(), number_of(pull.ref)


def attach(
    records: Sequence[SessionRecord], pulls: Sequence[Pull], workstream_of: Mapping[str, str]
) -> dict[str, Attachment]:
    """Attach each session it can, first match wins (D6).

    Returns:
        Per attached ``session_id``, its workstream and the evidence; unattached ones are absent.
    """
    direct = _attach_directly(records, pulls, workstream_of)
    by_id = {record.session_id: record for record in records}
    attached = dict(direct)
    for record in records:
        if record.session_id in direct:
            continue
        seen = {record.session_id}
        parent = record.parent_session_id
        while parent is not None and parent in by_id and parent not in seen:
            if parent in direct:
                attached[record.session_id] = (direct[parent][0], "lineage")
                break
            seen.add(parent)
            parent = by_id[parent].parent_session_id
    return attached


def _attach_directly(
    records: Sequence[SessionRecord], pulls: Sequence[Pull], workstream_of: Mapping[str, str]
) -> dict[str, Attachment]:
    """The sessions attached by their own evidence: explicitly, else by their branch."""
    by_branch: dict[Branch, str] = {}
    for pull in sorted(pulls, key=_branch_preference):
        branch = head_branch(pull)
        if pull.workstream is not None and branch is not None:
            by_branch.setdefault(branch, pull.workstream)

    direct: dict[str, Attachment] = {}
    for record in records:
        explicit = None if record.attached_to is None else workstream_of.get(record.attached_to)
        if explicit is not None:
            direct[record.session_id] = (explicit, "explicit")
        elif record.repo is not None and record.branch is not None:
            workstream = by_branch.get((record.repo, record.branch))
            if workstream is not None:
                direct[record.session_id] = (workstream, "branch")
    return direct


def place_sessions(
    records: Sequence[SessionRecord], attached: Mapping[str, Attachment]
) -> list[Session]:
    """Each record as the read API answers it, in the order of ``records``."""
    placed: list[Session] = []
    for record in records:
        workstream, reason = attached.get(record.session_id, (None, None))
        placed.append(
            Session.model_validate(
                {
                    **record.model_dump(exclude={"attached_to"}),
                    "last_activity_at": last_activity(record),
                    "workstream": workstream,
                    "attach_reason": reason,
                }
            )
        )
    return placed


def teams(sessions: Sequence[Session]) -> list[SessionNode]:
    """The forest by lineage: a root is a session whose parent is null or not in the snapshot.

    ``sessions`` must be ordered by ``started_at`` then ``session_id``; roots and children keep
    that order. Sessions whose parents form a cycle have no root by that rule: the earliest of
    them is made one, so every session is listed exactly once.

    Returns:
        The roots, each with the sessions it started below it.
    """
    by_id = {session.session_id: session for session in sessions}
    children: dict[str, list[str]] = {}
    for session in sessions:
        parent = session.parent_session_id
        if parent is not None and parent in by_id and parent != session.session_id:
            children.setdefault(parent, []).append(session.session_id)

    def make(session_id: str, below: list[SessionNode]) -> SessionNode:
        return SessionNode.model_validate({**by_id[session_id].model_dump(), "children": below})

    def children_of(session_id: str) -> Sequence[str]:
        return children.get(session_id, ())

    seen: set[str] = set()
    rooted = [
        session.session_id
        for session in sessions
        if session.parent_session_id is None or session.parent_session_id not in by_id
    ]
    # Roots first, then whatever a cycle kept from every root: `seen` grows as each is assembled.
    forest = [
        assemble(session_id, children_of, make, seen)
        for session_id in (*rooted, *by_id)
        if session_id not in seen
    ]
    forest.sort(key=session_key)
    return forest
