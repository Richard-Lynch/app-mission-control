"""The join: the latest data of each source as the read model of design section 5.

Pure: data in, read model out. A source that never reported is ``None`` and joins as empty; what
says so to the reader is ``freshness`` and rule R1, which the caller hands in and this module
reports, never the join's emptiness alone.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app_mission_control.modules.snapshots.ports.models import (
    LIVE_STATES,
    GithubData,
    GithubIssue,
    GithubMilestone,
    GithubPull,
    SessionsData,
    Snapshot,
    SystemData,
)
from app_mission_control.modules.workstreams.domain import attention
from app_mission_control.modules.workstreams.domain.issues import (
    IssueIndex,
    index_issues,
)
from app_mission_control.modules.workstreams.domain.models import (
    AttentionItem,
    Blocker,
    Card,
    Counts,
    Freshness,
    IssueNode,
    Milestone,
    MilestoneRef,
    Progress,
    Pull,
    Session,
    SessionCounts,
    SessionNode,
    SourceFreshness,
    SystemView,
    Unattached,
)
from app_mission_control.modules.workstreams.domain.order import (
    assemble,
    ref_key,
    repo_of,
)
from app_mission_control.modules.workstreams.domain.sessions import (
    attach,
    head_branch,
    place_sessions,
    sessions_by_branch,
    teams,
    unique_sessions,
)
from app_mission_control.modules.workstreams.domain.system import (
    resources_of,
    system_view,
)


def source_freshness(snapshot: Snapshot, now: datetime, stale_after_s: int) -> SourceFreshness:
    """How current ``snapshot`` is at ``now`` (G9): age from ``collected_at``, never below 0."""
    age_s = max(0, int((now - snapshot.collected_at).total_seconds()))
    return SourceFreshness(
        collected_at=snapshot.collected_at,
        age_s=age_s,
        stale=age_s > stale_after_s,
        stale_after_s=stale_after_s,
        complete=snapshot.complete,
        errors=snapshot.errors,
    )


@dataclass(frozen=True)
class ReadModel:
    """Everything the six queries answer, joined once."""

    freshness: Freshness
    counts: Counts
    attention: Sequence[AttentionItem]
    cards: Sequence[Card]
    """By ``last_activity_at``, newest first, then ``id``."""
    unattached: Sequence[Unattached]
    trees: Mapping[str, IssueNode]
    """Per workstream id, its epic with every descendant."""
    pulls: Sequence[Pull]
    """By repo, then number."""
    sessions: Sequence[Session]
    """By ``started_at``, then ``session_id``."""
    teams: Sequence[SessionNode]
    state_unknown: int | None
    """Sessions the tool lists in its state ``unknown`` (D16); None when that is not known."""
    milestones: Sequence[Milestone]
    """By repo, then number."""
    system: SystemView | None
    """The Mac's resources (D21); None when that source never reported."""


def join(
    github: GithubData | None,
    sessions: SessionsData | None,
    freshness: Freshness,
    now: datetime,
    system: SystemData | None = None,
) -> ReadModel:
    """Join the sources' latest data into the read model.

    Returns:
        The read model every query answers from.
    """
    index = index_issues(github.issues if github is not None else ())
    records = unique_sessions(sessions.sessions if sessions is not None else ())
    pulls = _place_pulls(
        github.pulls if github is not None else (), index, sessions_by_branch(records)
    )
    listed = [repo.repo for repo in github.repos] if github is not None else []
    placed = place_sessions(
        records,
        attach(records, pulls, index.workstream_of, listed),
        resources_of(records, system, freshness.system),
    )
    closing = _closing(pulls)
    live = {session.session_id for session in placed if session.state in LIVE_STATES}
    ready = {workstream: _ready(index, workstream, closing, live) for workstream in index.below}
    orphans = [
        issue
        for issue in index.by_ref.values()
        if issue.state == "open" and issue.ref not in index.workstream_of
    ]
    items = attention.ordered(
        [
            *attention.source_items(freshness),
            *attention.pull_items(pulls),
            *attention.session_items(placed, now),
            *(
                item
                for workstream, issues in ready.items()
                for item in attention.ready_items(issues, workstream)
            ),
            *attention.orphan_items(orphans),
        ]
    )
    # Grouped once, so a card costs what is in its workstream, not everything in the snapshots.
    pulls_of, sessions_of, items_of = _grouped(pulls), _grouped(placed), _grouped(items)
    cards = [
        _card(
            index,
            workstream,
            pulls_of.get(workstream, ()),
            sessions_of.get(workstream, ()),
            len(ready[workstream]),
            items_of.get(workstream, ()),
        )
        for workstream in index.below
    ]
    titles = {
        (milestone.repo, milestone.number): milestone.title
        for milestone in (github.milestones if github is not None else ())
    }
    # Newest first, then id: two stable sorts, the last key first.
    cards.sort(key=lambda card: ref_key(card.id))
    cards.sort(key=lambda card: card.last_activity_at, reverse=True)
    totals = attention.count(items)
    return ReadModel(
        freshness=freshness,
        counts=Counts(
            workstreams=len(cards),
            open_issues=sum(issue.state == "open" for issue in index.by_ref.values()),
            open_pulls=sum(pull.state == "open" for pull in pulls),
            live_sessions=len(live),
            attention_act=totals.act,
            attention_watch=totals.watch,
        ),
        attention=items,
        cards=cards,
        unattached=_unattached(orphans, pulls, placed),
        trees={workstream: _tree(index, workstream, closing, titles) for workstream in index.below},
        pulls=pulls,
        sessions=placed,
        teams=teams(placed),
        state_unknown=sessions.state_unknown if sessions is not None else None,
        milestones=_milestones(github.milestones if github is not None else (), index),
        system=system_view(system, placed) if system is not None else None,
    )


def _place_pulls(
    pulls: Sequence[GithubPull], index: IssueIndex, on_branch: Mapping[tuple[str, str], list[str]]
) -> list[Pull]:
    """Each PR in the workstream of the first issue it closes that is in one, by repo, number."""
    unique = {pull.ref: pull for pull in pulls}
    return [
        Pull.model_validate(
            {
                **pull.model_dump(),
                "workstream": next(
                    (index.workstream_of[ref] for ref in pull.closes if ref in index.workstream_of),
                    None,
                ),
                "sessions": _on_head_branch(pull, on_branch),
            }
        )
        for pull in sorted(unique.values(), key=lambda pull: ref_key(pull.ref))
    ]


def _on_head_branch(pull: GithubPull, on_branch: Mapping[tuple[str, str], list[str]]) -> list[str]:
    """The sessions on the PR's head branch in its head repo (G5); none when that is not known."""
    branch = head_branch(pull)
    return [] if branch is None else on_branch.get(branch, [])


def _closing(pulls: Sequence[Pull]) -> dict[str, list[Pull]]:
    """Per issue ref, the PRs that close it, whatever their state, by repo then number."""
    closing: dict[str, list[Pull]] = {}
    for pull in pulls:
        for ref in dict.fromkeys(pull.closes):
            closing.setdefault(ref, []).append(pull)
    return closing


def _issue_sessions(pulls: Sequence[Pull]) -> list[str]:
    """The sessions on the head branch of any of an issue's closing ``pulls``, each once."""
    return list(dict.fromkeys(session for pull in pulls for session in pull.sessions))


def _ready(
    index: IssueIndex, workstream: str, closing: Mapping[str, list[Pull]], live: set[str]
) -> list[GithubIssue]:
    """G1: the open issues below the epic with no open child, blocker or PR and no live session."""
    ready: list[GithubIssue] = []
    for issue in index.open_below(workstream):
        pulls = closing.get(issue.ref, [])
        if (
            not index.has_open_child(issue.ref)
            and not index.is_blocked(issue)
            and all(pull.state != "open" for pull in pulls)
            and live.isdisjoint(_issue_sessions(pulls))
        ):
            ready.append(issue)
    return ready


class _Placed(Protocol):
    """Anything the join places in a workstream, or in none."""

    @property
    def workstream(self) -> str | None: ...


def _grouped[T: _Placed](placed: Iterable[T]) -> dict[str, list[T]]:
    """Per workstream id, what is placed in it, in the order given."""
    groups: dict[str, list[T]] = {}
    for item in placed:
        if item.workstream is not None:
            groups.setdefault(item.workstream, []).append(item)
    return groups


def _card(
    index: IssueIndex,
    workstream: str,
    pulls: Sequence[Pull],
    sessions: Sequence[Session],
    ready: int,
    items: Sequence[AttentionItem],
) -> Card:
    """The card of ``workstream``, from its own pulls, sessions and attention items."""
    epic = index.by_ref[workstream]
    below = [index.by_ref[ref] for ref in index.below[workstream]]
    open_pulls = [pull for pull in pulls if pull.state == "open"]
    states = [session.state for session in sessions]
    busy, idle = states.count("busy"), states.count("idle")
    return Card(
        id=workstream,
        title=epic.title,
        url=epic.url,
        repo=repo_of(workstream),
        progress=Progress(
            total=len(below),
            completed=sum(issue.state == "closed" for issue in below),
            # G10: what GitHub counts under the epic or an issue below it and the snapshot lacks.
            missing=sum(
                max(0, issue.sub_issues_total - len(index.children_of(issue.ref)))
                for issue in (epic, *below)
            ),
        ),
        open_pulls=len(open_pulls),
        failing_pulls=sum(pull.checks.state == "failing" for pull in open_pulls),
        sessions=SessionCounts(busy=busy, idle=idle, ended=len(states) - busy - idle),
        ready=ready,
        blocked=sum(index.is_blocked(issue) for issue in index.open_below(workstream)),
        last_activity_at=max(
            [
                epic.updated_at,
                *(issue.updated_at for issue in below),
                *(pull.updated_at for pull in pulls),
                *(session.last_activity_at for session in sessions),
            ]
        ),
        attention=attention.count(items),
    )


def _tree(
    index: IssueIndex,
    workstream: str,
    closing: Mapping[str, list[Pull]],
    titles: Mapping[tuple[str, int], str],
) -> IssueNode:
    """The epic of ``workstream`` with every descendant, children in issue-number order.

    ``titles`` are the snapshot's milestone titles, by repo and number.
    """

    def make(ref: str, children: list[IssueNode]) -> IssueNode:
        issue = index.by_ref[ref]
        pulls = closing.get(ref, [])
        # A milestone the snapshot does not hold has no title to show: it is answered as null.
        title = None if issue.milestone is None else titles.get((repo_of(ref), issue.milestone))
        return IssueNode(
            ref=ref,
            title=issue.title,
            state=issue.state,
            state_reason=issue.state_reason,
            url=issue.url,
            labels=issue.labels,
            milestone=(
                MilestoneRef(repo=repo_of(ref), number=issue.milestone, title=title)
                if issue.milestone is not None and title is not None
                else None
            ),
            blocked_by=[
                Blocker(ref=blocker, open=index.is_open_blocker(blocker))
                for blocker in issue.blocked_by
            ],
            pulls=[pull.ref for pull in pulls],
            sessions=_issue_sessions(pulls),
            children=children,
        )

    return assemble(workstream, index.children_of, make, set())


def _milestones(milestones: Sequence[GithubMilestone], index: IssueIndex) -> list[Milestone]:
    """Each milestone with the workstreams that have an issue in it, by repo then number."""
    holding: dict[tuple[str, int], set[str]] = {}
    for ref, workstream in index.workstream_of.items():
        number = index.by_ref[ref].milestone
        if number is not None:
            holding.setdefault((repo_of(ref), number), set()).add(workstream)
    unique = {(milestone.repo, milestone.number): milestone for milestone in milestones}
    return [
        Milestone.model_validate(
            {
                **milestone.model_dump(),
                "workstreams": sorted(holding.get(key, ()), key=ref_key),
            }
        )
        for key, milestone in sorted(unique.items())
    ]


def _unattached(
    orphans: Sequence[GithubIssue], pulls: Sequence[Pull], sessions: Sequence[Session]
) -> list[Unattached]:
    """What each repo has in no workstream; the row for sessions with no repo comes last (G8)."""
    issues: dict[str | None, int] = {}
    open_pulls: dict[str | None, int] = {}
    live: dict[str | None, int] = {}
    for issue in orphans:
        issues[repo_of(issue.ref)] = issues.get(repo_of(issue.ref), 0) + 1
    for pull in pulls:
        if pull.state == "open" and pull.workstream is None:
            open_pulls[repo_of(pull.ref)] = open_pulls.get(repo_of(pull.ref), 0) + 1
    for session in sessions:
        if session.state in LIVE_STATES and session.workstream is None:
            live[session.repo] = live.get(session.repo, 0) + 1
    repos = {*issues, *open_pulls, *live}
    return [
        Unattached(
            repo=repo,
            open_issues=issues.get(repo, 0),
            open_pulls=open_pulls.get(repo, 0),
            live_sessions=live.get(repo, 0),
        )
        for repo in sorted(repos, key=lambda repo: (repo is None, repo or ""))
    ]
