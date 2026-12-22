"""Which issues are workstreams, and each workstream's tree (design D5, G1, G2).

A workstream is an open issue with sub-issues and no parent; its tree is every descendant, in any
repo. An issue "has sub-issues" when its snapshot says so (``sub_issues_total``) or when an issue in
the snapshot names it as its parent, so a partial snapshot never turns an epic into an orphan.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from app_mission_control.modules.snapshots.ports.models import (
    GithubIssue,
)
from app_mission_control.modules.workstreams.domain.order import (
    child_key,
)


@dataclass(frozen=True)
class IssueIndex:
    """The snapshot's issues, placed in their workstreams."""

    by_ref: Mapping[str, GithubIssue]
    children: Mapping[str, Sequence[str]]
    """Each parent's direct children in the snapshot, in issue-number order."""
    workstream_of: Mapping[str, str]
    """The workstream id of every issue that is in one: its epic and its whole tree."""
    below: Mapping[str, Sequence[str]]
    """Per workstream id, every issue below its epic (the epic is not one of them)."""

    def children_of(self, ref: str) -> Sequence[str]:
        """The direct children of ``ref`` that the snapshot holds."""
        return self.children.get(ref, ())

    def is_open_blocker(self, ref: str) -> bool:
        """G2: a blocker is open when it is an open issue here, or is not here at all."""
        issue = self.by_ref.get(ref)
        return issue is None or issue.state == "open"

    def is_blocked(self, issue: GithubIssue) -> bool:
        """Whether ``issue`` has at least one open blocker."""
        return any(self.is_open_blocker(ref) for ref in issue.blocked_by)

    def open_below(self, workstream: str) -> Iterator[GithubIssue]:
        """Every open issue in the tree below the epic of ``workstream``."""
        for ref in self.below.get(workstream, ()):
            issue = self.by_ref[ref]
            if issue.state == "open":
                yield issue

    def has_open_child(self, ref: str) -> bool:
        """Whether a direct child of ``ref`` is open."""
        return any(self.by_ref[child].state == "open" for child in self.children_of(ref))


def index_issues(issues: Iterable[GithubIssue]) -> IssueIndex:
    """Find the workstreams among ``issues`` and walk each one's tree.

    A parent that is not in the snapshot, a closed root, an issue that is its own parent and a
    cycle of parents are all simply not reached from any epic: their issues are in no workstream.

    Returns:
        The issues by ref, with their children, their workstream and each workstream's tree.
    """
    by_ref = {issue.ref: issue for issue in issues}
    children: dict[str, list[str]] = {}
    for issue in by_ref.values():
        if issue.parent is not None and issue.parent != issue.ref:
            children.setdefault(issue.parent, []).append(issue.ref)
    for refs in children.values():
        refs.sort(key=child_key)

    workstream_of: dict[str, str] = {}
    below: dict[str, list[str]] = {}
    for issue in by_ref.values():
        if issue.state != "open" or issue.parent is not None:
            continue
        if issue.sub_issues_total == 0 and issue.ref not in children:
            continue
        workstream_of[issue.ref] = issue.ref
        tree: list[str] = []
        queue = [issue.ref]
        while queue:
            for child in children.get(queue.pop(), ()):
                if child not in workstream_of:
                    workstream_of[child] = issue.ref
                    tree.append(child)
                    queue.append(child)
        below[issue.ref] = tree
    return IssueIndex(by_ref=by_ref, children=children, workstream_of=workstream_of, below=below)
