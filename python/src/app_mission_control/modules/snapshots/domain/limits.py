"""What ingest refuses beyond the models: sizes the read side would otherwise have to survive.

The models (``models.py``) say what a snapshot is; these say how far one may go. They are held at
ingest and not in the models, so a file already in the store is still read: the read model keeps
its own defences for that, and with these bounds a new snapshot never needs them.

One of them is a field, not a size: a PR's ``head_repo`` must be sent, null when GitHub names
none. The model lets a snapshot leave it out only so that one stored before the field existed is
still read; a collector that leaves it out has stopped asking for it, and every PR would then
lose its sessions without a word (G5).

Another is a count: a sessions snapshot must say how many sessions the tool lists in its state
``unknown`` (``state_unknown``, a number, D16). The model lets it be absent for the same reason:
a snapshot stored before the count existed is still read, as null. A collector that leaves it
out has stopped counting, and those sessions would then go unaccounted for without a word.
"""

from collections.abc import Iterable, Mapping

from app_mission_control.modules.snapshots.domain.models import (
    MAX_BYTES,
    MAX_PROCESSES,
    GithubData,
    GithubSnapshot,
    SessionsData,
    SessionsSnapshot,
    SystemData,
    SystemSnapshot,
)

MAX_REF_NUMBER_DIGITS = 10
"""An issue's or a PR's number: ten digits holds any 32-bit number."""
MAX_PARENT_DEPTH = 100
"""How many ancestors an issue or a session may have in its snapshot: what the read model nests."""


def limit_broken(snapshot: GithubSnapshot | SessionsSnapshot | SystemSnapshot) -> str | None:
    """The first limit ``snapshot`` breaks, in fixed words (never a value from it), else None."""
    data = snapshot.data
    if isinstance(data, GithubData):
        return _github_limit_broken(data)
    if isinstance(data, SystemData):
        return _system_limit_broken(data)
    return _sessions_limit_broken(data)


def _github_limit_broken(data: GithubData) -> str | None:
    if any("head_repo" not in pull.model_fields_set for pull in data.pulls):
        return HEAD_REPO_MISSING
    refs = (
        ref
        for issue in data.issues
        for ref in (issue.ref, issue.parent, *issue.blocked_by)
        if ref is not None
    )
    pull_refs = (ref for pull in data.pulls for ref in (pull.ref, *pull.closes))
    if _number_too_long(refs) or _number_too_long(pull_refs):
        return _NUMBER_TOO_LONG
    if _chain_too_deep({issue.ref: issue.parent for issue in data.issues}):
        return f"an issue's parent chain is deeper than {MAX_PARENT_DEPTH}, or loops"
    return None


def _sessions_limit_broken(data: SessionsData) -> str | None:
    if data.state_unknown is None:  # left out, or sent as null: either way, not a count
        return STATE_UNKNOWN_MISSING
    attached = (s.attached_to for s in data.sessions if s.attached_to is not None)
    if _number_too_long(attached):
        return _NUMBER_TOO_LONG
    if _chain_too_deep({s.session_id: s.parent_session_id for s in data.sessions}):
        return f"a session's parent chain is deeper than {MAX_PARENT_DEPTH}, or loops"
    return None


def _system_limit_broken(data: SystemData) -> str | None:
    ids = [session.session_id for session in data.sessions]
    if len(ids) != len(set(ids)):
        return SESSION_TWICE
    # The read side answers the sessions' sum in the shape of one share.
    if (
        sum(session.memory_bytes for session in data.sessions) > MAX_BYTES
        or sum(session.processes for session in data.sessions) > MAX_PROCESSES
    ):
        return SESSIONS_SUM_TOO_LARGE
    return None


HEAD_REPO_MISSING = "a pull has no head_repo: send it, null when GitHub names none"
STATE_UNKNOWN_MISSING = (
    "sessions has no state_unknown: send how many sessions the tool lists in a state it does not "
    "know, 0 when none"
)
SESSION_TWICE = "system names a session twice"
SESSIONS_SUM_TOO_LARGE = "the sessions of system add up to more than one share may say"
_NUMBER_TOO_LONG = f"a ref's number is longer than {MAX_REF_NUMBER_DIGITS} digits"


def _number_too_long(refs: Iterable[str]) -> bool:
    return any(len(ref.rsplit("#", 1)[-1]) > MAX_REF_NUMBER_DIGITS for ref in refs)


def _chain_too_deep(parents: Mapping[str, str | None]) -> bool:
    """Whether any key has more than ``MAX_PARENT_DEPTH`` ancestors, or is its own ancestor.

    ``parents`` names each item's parent; a parent that is not a key (it is outside the snapshot)
    ends a chain. Each item is walked once: its depth is kept, and a later chain stops at it.
    """
    depths: dict[str, int] = {}
    for start in parents:
        path: list[str] = []
        walking: set[str] = set()
        key: str | None = start
        while key is not None and key in parents and key not in depths:
            if key in walking:
                return True  # a loop: no depth at all
            path.append(key)
            walking.add(key)
            key = parents[key]
        depth = depths[key] if key is not None and key in depths else -1
        for item in reversed(path):
            depth += 1
            depths[item] = depth
        if depth > MAX_PARENT_DEPTH:
            return True
    return False
