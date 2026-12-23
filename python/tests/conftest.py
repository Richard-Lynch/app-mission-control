"""Shared fixtures, test doubles, hypothesis profiles and this project's pytest settings.

Seeded by template-core: yours. pytest's base config is the template's pytest.toml; add markers and
warning filters in ``pytest_configure`` below.
"""

import copy
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

import pytest
import structlog
from fastapi.testclient import TestClient
from hypothesis import settings

from app_mission_control.main import create_app
from app_mission_control.settings import Settings

# Profiles: `standard` by default. Pick another on the command line: `make test
# ARGS="--hypothesis-profile=thorough"` (more examples, before a release, say) or `quick` (a fast
# local loop).
# No deadline in any: CI runners are slow and noisy. Tests can't read os.environ (banned), so the
# profile is chosen on the command line, never from an environment variable.
settings.register_profile("standard", max_examples=100, deadline=None)
settings.register_profile("quick", max_examples=10, deadline=None)
settings.register_profile("thorough", max_examples=1000, deadline=None)
settings.load_profile("standard")


def pytest_configure(config: pytest.Config) -> None:
    """This project's markers and warning filters, added to the template's pytest.toml.

    pytest.toml registers `slow` and `integration`. Add a marker with
    ``config.addinivalue_line("markers", "name: what it means")``, and a dependency's warning you
    accept as a "filterwarnings" line naming its module.
    """


NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


class FixedClock:
    """A ``Clock`` port double (``common.ports.outbound``) that always says ``at``."""

    def __init__(self, at: datetime = NOW) -> None:
        self.at = at

    def now(self) -> datetime:
        return self.at


EXAMPLES = Path(__file__).resolve().parents[2] / "contract" / "examples"
"""The invented example documents both stacks' tests read (``contract/PURPOSE.md``)."""

type Json = dict[str, object]


def example(name: str) -> Json:
    """One committed example, by its file name without ``.json``."""
    document: object = json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


GITHUB_COUNTS = {"repos": 2, "milestones": 2, "issues": 6, "pulls": 4}
SESSIONS_COUNTS = {"accounts": 2, "sessions": 4}
"""How many items each list of the two example snapshots holds: said here once, so that an item
added to an example changes these lines and no test's own (``test_counts_are_per_list_of_the_data``
holds them to the examples)."""

type ItemPath = tuple[str | int, ...]


class ExampleItem(NamedTuple):
    """One item of an example: where it is in its document, and what it holds."""

    path: ItemPath
    """Its place, for ``changed`` and for an error's ``loc``: never written out in a test."""
    value: Json


def item_ref(item: Json) -> str | None:
    """What names an example item: the first of these that it has.

    ``ref`` (an issue, a PR, an attention row, a tree node, a blocker), ``session_id`` (a
    session), ``id`` (a workstream card), ``repo`` and ``number`` together (a milestone, named as
    its URL ends: ``acme/rocket/milestone/1``), ``repo`` (a repo, an unattached row), ``name``
    (an account), ``target`` (a source's error).
    """
    for key in ("ref", "session_id", "id"):
        named = item.get(key)
        if isinstance(named, str):
            return named
    repo, number = item.get("repo"), item.get("number")
    if isinstance(repo, str):
        return f"{repo}/milestone/{number}" if isinstance(number, int) else repo
    for key in ("name", "target"):
        named = item.get(key)
        if isinstance(named, str):
            return named
    return None


def _items(node: object, path: ItemPath, within: str | None) -> Iterator[ExampleItem]:
    """Every object that is in a list under ``node``, however deep, each with its path."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _items(value, (*path, key), within)
    elif isinstance(node, list):
        for position, value in enumerate(node):
            here = (*path, position)
            if isinstance(value, dict) and (within is None or within in path):
                yield ExampleItem(here, value)
            yield from _items(value, here, within)


def example_item(name: str, ref: str, within: str | None = None) -> ExampleItem:
    """The item of the example ``name`` that ``ref`` names (``item_ref``), with its place in the
    document: how a test reaches an item of an example's JSON, so that adding an item to an
    example moves no test off its own. (A test that holds an example as parsed models picks an
    item by its ref from those.)

    ``within`` is a list's key (``"accounts"``, ``"attention"``), for a ref that more than one
    list of the document holds. Exactly one item must answer: none fails naming the refs the
    document does hold, and several fails naming where each is.
    """
    items = list(_items(example(name), (), within))
    found = [item for item in items if item_ref(item.value) == ref]
    where = name if within is None else f"{name}, within {within}"
    if not found:
        held = sorted({held for item in items if (held := item_ref(item.value)) is not None})
        unknown = f"no item named {ref} in {where}; it holds: {', '.join(held)}"
        raise AssertionError(unknown)
    if len(found) > 1:
        places = ", ".join(str(item.path) for item in found)
        several = f"{len(found)} items named {ref} in {where}, at: {places}"
        raise AssertionError(several)
    (only,) = found
    return only


def value_at(document: object, path: ItemPath) -> object:
    """What ``document`` holds at ``path``."""
    target = document
    for key in path:
        target = _child(target, key)
    return target


def changed(document: Json, path: tuple[str | int, ...], value: object) -> Json:
    """A deep copy of ``document`` with the value at ``path`` replaced (or added)."""
    copied = copy.deepcopy(document)
    target: object = copied
    for key in path[:-1]:
        target = _child(target, key)
    last = path[-1]
    if isinstance(target, dict):
        target[last] = value
    else:
        assert isinstance(target, list)
        assert isinstance(last, int)
        target[last] = value
    return copied


def _child(parent: object, key: str | int) -> object:
    if isinstance(parent, dict):
        return parent[key]
    assert isinstance(parent, list)
    assert isinstance(key, int)
    return parent[key]


@pytest.fixture(autouse=True)
def test_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Every test's app answers to TestClient's host and keeps its files under ``tmp_path``.

    Starlette's TestClient sends ``Host: testserver``, which the request guard (design D7) refuses
    by default, and the fixtures the template scaffolds (``Settings(...)`` handed to
    ``create_app``) cannot name another host:
    https://github.com/Richard-Lynch/template-core/issues/231. So the tests' environment allows
    exactly that host; ``tests/test_guard.py`` tests the real defaults with it removed.
    """
    monkeypatch.setenv("APP_MISSION_CONTROL_ALLOWED_HOSTS", '["testserver"]')
    monkeypatch.setenv("APP_MISSION_CONTROL_SNAPSHOTS_DIR", str(tmp_path / "snapshots"))
    monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_CONFIG", str(tmp_path / "collector.toml"))


@pytest.fixture(autouse=True)
def fresh_structlog() -> Iterator[None]:
    """Each test starts from structlog's defaults: configure() in one test (a level filter, say)
    would otherwise leak into whichever tests the same xdist worker runs next."""
    yield
    structlog.reset_defaults()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def client() -> Iterator[TestClient]:
    """HTTP client against the fully wired app (every registered module), lifespan running."""
    with TestClient(create_app(Settings())) as test_client:
        yield test_client
