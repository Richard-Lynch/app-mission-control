"""The module on a fixed clock over fake snapshots, alone and as the app serves it."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app_mission_control.main import create_app
from app_mission_control.module import Module
from app_mission_control.modules.workstreams.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.workstreams.adapters.mcp import (
    build_mcp_server,
)
from app_mission_control.modules.workstreams.adapters.rest import (
    build_router,
)
from app_mission_control.modules.workstreams.application.service import (
    WorkstreamsService,
)
from app_mission_control.modules.workstreams.module import (
    DESCRIPTION,
    NAME,
)
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamsUseCases,
)
from app_mission_control.modules.workstreams.settings import (
    WorkstreamsSettings,
)
from app_mission_control.settings import Settings
from tests.conftest import FixedClock
from tests.modules.workstreams.fakes import ExampleUseCases, FakeSnapshots, stored

EXAMPLE_NOW = datetime(2026, 1, 1, 12, 1, tzinfo=UTC)
"""The time the committed ``read-*`` examples were answered at (``contract/PURPOSE.md``)."""


def module_over(use_cases: WorkstreamsUseCases) -> Module:
    """The module's interfaces over ``use_cases``, wired as ``module.py`` wires the real one."""
    return Module(
        name=NAME,
        description=DESCRIPTION,
        router=build_router(use_cases),
        mcp=build_mcp_server(use_cases),
        cli=build_cli(use_cases),
    )


@pytest.fixture
def snapshots() -> FakeSnapshots:
    """The stored snapshots: none, until a test puts some in."""
    return FakeSnapshots()


@pytest.fixture
def stocked(snapshots: FakeSnapshots) -> FakeSnapshots:
    """Every committed snapshot example stored: the service then answers the read examples."""
    snapshots.stored = {
        "github": stored("snapshot-github"),
        "sessions": stored("snapshot-sessions"),
        "system": stored("snapshot-system"),
    }
    return snapshots


@pytest.fixture
def service(snapshots: FakeSnapshots) -> WorkstreamsService:
    """The service as ``module.py`` builds it: each source judged by its default limit."""
    settings = WorkstreamsSettings()
    return WorkstreamsService(
        snapshots=snapshots,
        clock=FixedClock(EXAMPLE_NOW),
        stale_after_s=settings.stale_after_s,
        github_stale_after_s=settings.github_stale_after_s,
        system_stale_after_s=settings.system_stale_after_s,
    )


@pytest.fixture
def client(service: WorkstreamsService) -> Iterator[TestClient]:
    """HTTP client against the app serving only this module, with its lifespan running."""
    with TestClient(create_app(Settings(), modules=(module_over(service),))) as test_client:
        yield test_client


@pytest.fixture
def examples() -> ExampleUseCases:
    return ExampleUseCases()


@pytest.fixture
def example_client(examples: ExampleUseCases) -> Iterator[TestClient]:
    """HTTP client against the app serving this module's interfaces over the examples."""
    with TestClient(create_app(Settings(), modules=(module_over(examples),))) as test_client:
        yield test_client
