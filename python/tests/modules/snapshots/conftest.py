"""The module on a fixed clock over a store in ``tmp_path``, alone and as the app serves it."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app_mission_control.main import create_app
from app_mission_control.module import Module
from app_mission_control.modules.snapshots.adapters.json_store import (
    JsonFileSnapshotStore,
)
from app_mission_control.modules.snapshots.application.service import (
    SnapshotsService,
)
from app_mission_control.modules.snapshots.module import (
    build_module,
)
from app_mission_control.settings import Settings
from tests.conftest import FixedClock

MAX_BODY_BYTES = 64 * 1024
"""The size cap these tests' app runs with: small, so a test can go over it cheaply."""


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    """Where the store keeps its files: not created until the first write."""
    return tmp_path / "store"


@pytest.fixture
def store(directory: Path) -> JsonFileSnapshotStore:
    return JsonFileSnapshotStore(directory)


@pytest.fixture
def service(store: JsonFileSnapshotStore) -> SnapshotsService:
    return SnapshotsService(store=store, clock=FixedClock())


@pytest.fixture
def module(service: SnapshotsService) -> Module:
    """This module with the fixed-clock service, wired as ``module.py`` wires the real one."""
    return build_module(service)


@pytest.fixture
def client(module: Module) -> Iterator[TestClient]:
    """HTTP client against the app serving only this module, with its lifespan running."""
    settings = Settings(max_body_bytes=MAX_BODY_BYTES)
    with TestClient(create_app(settings, modules=(module,))) as test_client:
        yield test_client
