"""The module's service over fakes, on a fixed clock."""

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
