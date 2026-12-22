"""The module on a fixed clock, alone and as the app serves it."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app_mission_control.main import create_app
from app_mission_control.module import Module
from app_mission_control.modules.hello.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.hello.adapters.mcp import (
    build_mcp_server,
)
from app_mission_control.modules.hello.adapters.rest import (
    build_router,
)
from app_mission_control.modules.hello.application.service import (
    HelloService,
)
from app_mission_control.modules.hello.module import (
    DESCRIPTION,
    NAME,
)
from app_mission_control.settings import Settings
from tests.conftest import FixedClock


@pytest.fixture
def service() -> HelloService:
    return HelloService(clock=FixedClock())


@pytest.fixture
def module(service: HelloService) -> Module:
    """This module with the fixed-clock service, wired as ``module.py`` wires the real one."""
    return Module(
        name=NAME,
        description=DESCRIPTION,
        router=build_router(service),
        mcp=build_mcp_server(service),
        cli=build_cli(service),
    )


@pytest.fixture
def client(module: Module) -> Iterator[TestClient]:
    """HTTP client against the app serving only this module, with its lifespan running."""
    with TestClient(create_app(Settings(cors_origins=()), modules=(module,))) as test_client:
        yield test_client
