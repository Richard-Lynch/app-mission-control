"""Sessions placed in workstreams by evidence only (design D6, G5, G12), and the forest by lineage.

First match wins, strongest evidence first:

1. ``explicit``: an ``attached_to`` set by the host's attach rules.
2. ``branch``: the session is on the head branch, in the PR's head repo, of a PR that belongs
   to a workstream (G5).
3. ``branch-ref``: its branch names an issue or PR of its own repo that is in a workstream
   (G12).
4. ``name-ref``: its name does (G12).
5. ``lineage``: the nearest ancestor attached by one of those four.

Anything else is in no workstream: a session whose repo is known is then in that repo with its
workstream unknown, and nothing guesses further. An ``attached_to`` that names an issue in a
workstream's tree attaches to that workstream; evidence that names nothing in a workstream is
none, and the next step is tried.
"""

import dataclasses
import re
from collections.abc import Mapping, Sequence
from datetime import datetime

from app_mission_control.modules.snapshots.ports.models import (
    GithubPull,
    SessionRecord,
)
from app_mission_control.modules.workstreams.domain.models import (
    AttachReason,
    Pull,
    Session,
    SessionNode,
    SessionResources,
)
from app_mission_control.modules.workstreams.domain.order import (
    Number,
    assemble,
    number_of,
    session_key,
)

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
    records: Sequence[SessionRecord],
    pulls: Sequence[Pull],
    workstream_of: Mapping[str, str],
    repos: Sequence[str] = (),
) -> dict[str, Attachment]:
    """Attach each session it can, first match wins (D6).

    ``repos`` are the repos the GitHub snapshot lists, as ``owner/name``: with those of the
    issues in a workstream, of every pull request and of the sessions, they are the repos a
    branch's prefix can be seen to name (G12).

    Returns:
        Per attached ``session_id``, its workstream and the evidence; unattached ones are absent.
    """
    direct = _attach_directly(records, pulls, workstream_of, repos)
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
    records: Sequence[SessionRecord],
    pulls: Sequence[Pull],
    workstream_of: Mapping[str, str],
    repos: Sequence[str],
) -> dict[str, Attachment]:
    """The sessions attached by their own evidence: explicitly, else by their branch."""
    by_branch: dict[Branch, str] = {}
    for pull in sorted(pulls, key=_branch_preference):
        branch = head_branch(pull)
        if pull.workstream is not None and branch is not None:
            by_branch.setdefault(branch, pull.workstream)

    # What a number in a repo is in: an issue's workstream, else that of the PR with the number.
    placed_refs = {pull.ref: pull.workstream for pull in pulls if pull.workstream is not None}
    placed_refs.update(workstream_of)
    known = [
        *repos,
        *(ref.partition("#")[0] for ref in placed_refs),
        *(pull.ref.partition("#")[0] for pull in pulls),
        *(record.repo for record in records if record.repo is not None),
    ]
    places = _Places(placed_refs, frozenset(_parts(known)))

    direct: dict[str, Attachment] = {}
    for record in records:
        found = _own_evidence(record, by_branch, workstream_of, places)
        if found is not None:
            direct[record.session_id] = found
    return direct


def _own_evidence(
    record: SessionRecord,
    by_branch: Mapping[Branch, str],
    workstream_of: Mapping[str, str],
    places: _Places,
) -> Attachment | None:
    """The strongest evidence the session itself carries, in D6's order; None when it has none."""
    placed_refs = places.refs
    if record.attached_to is not None and record.attached_to in workstream_of:
        return workstream_of[record.attached_to], "explicit"
    if record.repo is None:
        return None  # a number names nothing without the repo it is in
    if record.branch is not None:
        on_head = by_branch.get((record.repo, record.branch))
        if on_head is not None:
            return on_head, "branch"
        numbers = branch_numbers(record.branch, record.repo, places.repo_words)
        named = _one_workstream(record.repo, numbers, placed_refs)
        if named is not None:
            return named, "branch-ref"
    if record.name is not None:
        named = _one_workstream(record.repo, name_numbers(record.name, record.repo), placed_refs)
        if named is not None:
            return named, "name-ref"
    return None


# G12: how a branch or a name names an issue or PR of the session's own repo. A number is a
# reference only in a form that is unambiguous: every form below is matched against a whole
# branch, or a whole word of a name, never found inside one. A number alone ("v2", "review-12"),
# a version ("2-0-stable", "release/2"), a date ("2026-12-24-notes"), a count ("attempt #2") and
# another repo's item ("launchpad#2", "initech/api#2") are none of them.
_NUMBER = r"([1-9][0-9]{0,9})"
"""An issue or PR number: no leading zero, 10 digits at most (the contract's own bound)."""
_PREFIX = r"(?:[^/]+/)?"
"""At most one segment before the form in a branch (``feat/``); a deeper branch is none."""
_WORDS = r"(?:[-_][A-Za-z][^/]*)?"
"""What may follow a form in a branch: nothing, or ``-`` or ``_`` and text that starts with a
letter. So ``#2-0`` and ``issue-2.1`` are versions, not references."""
_TAG = r"(?:issue|gh)"
"""The two words taken before a number, in any case: ``issue-12``, ``GH-12``."""
_BRANCH_FORMS = (
    # As GitHub names a branch made from an issue: the number, then ``-`` or ``_`` and a word of
    # two letters at least (``2-x`` and ``2-0`` are versions).
    re.compile(rf"{_PREFIX}{_NUMBER}[-_][A-Za-z]{{2}}[^/]*"),
    re.compile(rf"{_PREFIX}{_TAG}[-_]{_NUMBER}{_WORDS}", re.IGNORECASE),
    re.compile(rf"{_PREFIX}#{_NUMBER}{_WORDS}"),
)
_NAME_TAGGED = re.compile(rf"{_TAG}[-_]{_NUMBER}", re.IGNORECASE)
_NAME_HASH = re.compile(rf"#{_NUMBER}")


def _own_repo_form(repo: str, *, owner: bool) -> re.Pattern[str]:
    """``rocket-12``, ``rocket_12`` or ``rocket#12`` for ``acme/rocket``, in any case.

    With ``owner`` also ``acme/rocket#12``: a branch can hold the slash, a name cannot.
    """
    owner_name, _, name = repo.rpartition("/")
    lead = rf"(?:{re.escape(owner_name)}/)?" if owner else ""
    return re.compile(rf"{lead}{re.escape(name)}[-_#]{_NUMBER}", re.IGNORECASE)


@dataclasses.dataclass(frozen=True)
class _Places:
    """What a number can name, and the words that name a repo."""

    refs: Mapping[str, str]
    """The workstream of each issue or PR that is in one, by its ``owner/name#n``."""
    repo_words: frozenset[str]
    """The owner and the name of every repo the snapshots hold, in lower case."""


def _parts(repos: Sequence[str]) -> set[str]:
    """The owners and the names of ``repos``, in lower case."""
    return {part for repo in repos for part in repo.lower().split("/")}


def branch_numbers(branch: str, repo: str, repo_words: frozenset[str] = frozenset()) -> list[str]:
    """The numbers ``branch`` names as issues or PRs of ``repo`` (G12), each once, as digits.

    The whole branch must be one of the forms: a form found inside a longer branch is none.
    Nor is a form after a prefix that is the owner or the name of another repo, one of
    ``repo_words`` and not of ``repo`` itself (``launchpad/#2`` in ``acme/rocket``): that names
    the other repo's item, if any. A prefix no snapshot holds as a repo cannot be told from
    ``feat/``, and is read as one; and ``fix/`` itself is refused where a repo or an owner
    named ``fix`` is held: the session is then left unattached, never attached wrongly.
    """
    prefix, slash, _ = branch.partition("/")
    foreign = repo_words - _parts([repo])
    if slash and prefix.lower() in foreign:
        return []
    forms = (*_BRANCH_FORMS, _own_repo_form(repo, owner=True))
    found = (form.fullmatch(branch) for form in forms)
    return list(dict.fromkeys(match.group(1) for match in found if match is not None))


def name_numbers(name: str, repo: str) -> list[str]:
    """The numbers a session's ``name`` names as issues or PRs of ``repo`` (G12), as digits.

    A name is a label a person or a tool gave, and can be prose. A whole word of it (words are
    split at spaces) counts when it is ``issue-12`` or ``gh-12``, or the repo's own name and the
    number. ``#12`` counts only when it is the whole name: in "attempt #2" it is a count. A
    leading number does not count, as it does in a branch: nothing makes a name from an issue.
    """
    words = name.split(" ")
    forms = (_NAME_TAGGED, _own_repo_form(repo, owner=False))
    found = [form.fullmatch(word) for word in words for form in forms]
    if len(words) == 1:
        found.append(_NAME_HASH.fullmatch(name))
    return list(dict.fromkeys(match.group(1) for match in found if match is not None))


def _one_workstream(
    repo: str, numbers: Sequence[str], placed_refs: Mapping[str, str]
) -> str | None:
    """The one workstream the numbers name in ``repo``; None when they name none, or several.

    A number that is no issue or PR of the repo in a workstream names nothing. Numbers that name
    two workstreams do not say which the session works on: that is no evidence, never a pick.
    """
    named = {placed_refs[ref] for number in numbers if (ref := f"{repo}#{number}") in placed_refs}
    return next(iter(named)) if len(named) == 1 else None


def place_sessions(
    records: Sequence[SessionRecord],
    attached: Mapping[str, Attachment],
    resources: Mapping[str, SessionResources],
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
                    "resources": resources.get(record.session_id),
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
