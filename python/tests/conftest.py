"""Shared fixtures, test doubles, hypothesis profiles and this project's pytest settings.

Seeded by template-core: yours. pytest's base config is the template's pytest.toml; add markers and
warning filters in ``pytest_configure`` below.
"""

import copy
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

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
