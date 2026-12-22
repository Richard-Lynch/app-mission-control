"""Shared fixtures, test doubles, hypothesis profiles and this project's pytest settings.

Seeded by template-core: yours. pytest's base config is the template's pytest.toml; add markers and
warning filters in ``pytest_configure`` below.
"""

from collections.abc import Iterator
from datetime import UTC, datetime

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
    with TestClient(create_app(Settings(cors_origins=()))) as test_client:
        yield test_client
