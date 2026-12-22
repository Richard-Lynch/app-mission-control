"""The module's service over fakes, on a fixed clock."""

from pathlib import Path

import pytest

from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
)
from app_mission_control.modules.snapshots.ports.models import (
    CollectorInfo,
)
from tests.conftest import FixedClock
from tests.modules.collector.fakes import (
    FakeSource,
    RecordingSender,
    StaticLoader,
    github_data,
    sessions_data,
)

COLLECTOR = CollectorInfo(host="example-mac", version="0.1.0")
EXAMPLE_CONFIG = Path(__file__).resolve().parents[4] / "docs" / "collector.example.toml"
"""The invented config the repo ships: each source's test file checks its own section of it."""
LOCAL_RUN = "http://127.0.0.1:8642"
"""The app's address as `make collect` hands it over (APP_MISSION_CONTROL_COLLECTOR_APP_URL): the
example names none, as a copy of it should not."""
MINIMAL_CONFIG = 'app_url = "http://127.0.0.1:8000"\n'
"""The least a config file holds: a source's test file appends its own section."""


@pytest.fixture
def sender() -> RecordingSender:
    return RecordingSender()


@pytest.fixture
def github() -> FakeSource:
    return FakeSource("github", Collection(data=github_data(), complete=True))


@pytest.fixture
def sessions() -> FakeSource:
    return FakeSource("sessions", Collection(data=sessions_data(), complete=True))


@pytest.fixture
def loader() -> StaticLoader:
    return StaticLoader()


@pytest.fixture
def service(
    loader: StaticLoader, github: FakeSource, sessions: FakeSource, sender: RecordingSender
) -> CollectorService:
    return CollectorService(
        loader=loader,
        sources=(github, sessions),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
