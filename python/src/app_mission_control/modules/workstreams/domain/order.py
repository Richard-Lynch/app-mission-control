"""Ordering keys and tree assembly the join shares (design section 5, G4).

Every ordering ends in a unique key, strings compare by code point (Python's own ``str`` order: no
locale, no case folding) and a number in a ref compares as a number.
"""

from collections.abc import Callable, Hashable, Sequence
from datetime import datetime

from app_mission_control.modules.snapshots.ports.models import (
    SessionFields,
)

MAX_DEPTH = 100
"""How deep a tree in a response nests: an issue tree below its epic, a team below its root."""


def repo_of(ref: str) -> str:
    """The ``owner/name`` of an issue or PR ref."""
    return ref.rsplit("#", 1)[0]


type Number = tuple[int, str]
"""A ref's number as an ordering key: how many digits, then the digits."""

NO_NUMBER: Number = (0, "")
"""The key of a ref that has no number (a session, a source): before every number."""


def number_of(ref: str) -> Number:
    """The number of an issue or PR ref, as a key that orders as the number does.

    Never an ``int``: the contract does not bound a number's digits, and Python refuses to parse
    more than a few thousand. The contract does hold a number to ASCII digits with no leading
    zero, so the longer number is the greater, and of two as long the digits decide.
    """
    digits = ref.rsplit("#", 1)[1]
    return len(digits), digits


def ref_key(ref: str) -> tuple[str, Number]:
    """Repo, then number as a number: ``o/r#9`` sorts before ``o/r#10``."""
    return repo_of(ref), number_of(ref)


def child_key(ref: str) -> tuple[Number, str]:
    """Issue-number order, then repo: a tree's children may come from several repos."""
    return number_of(ref), repo_of(ref)


def session_key(session: SessionFields) -> tuple[datetime, str]:
    """``started_at``, then ``session_id``."""
    return session.started_at, session.session_id


def assemble[K: Hashable, N](
    root: K,
    children_of: Callable[[K], Sequence[K]],
    make: Callable[[K, list[N]], N],
    seen: set[K],
) -> N:
    """Build the tree under ``root`` bottom-up, without recursion.

    A key already in ``seen`` is never visited again, so a cycle or a key listed twice cannot hang
    the walk or put a node in two places; ``seen`` is updated with every key visited.

    Returns:
        The node ``make`` built for ``root``, holding every node below it.
    """
    seen.add(root)
    order: list[tuple[K, list[K]]] = []
    queue = [root]
    position = 0
    while position < len(queue):
        key = queue[position]
        position += 1
        children: list[K] = []
        for child in children_of(key):
            if child not in seen:
                seen.add(child)
                children.append(child)
        order.append((key, children))
        queue.extend(children)
    built: dict[K, N] = {}
    for key, children in reversed(order):
        built[key] = make(key, [built[child] for child in children])
    return built[root]
