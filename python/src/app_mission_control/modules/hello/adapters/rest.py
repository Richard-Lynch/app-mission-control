"""REST interface: ``main.py`` serves these routes under ``/api/<module name>``.

Each route shares its function name with an MCP tool (``tests/test_app.py`` checks the pairing).
"""

from typing import Annotated

from fastapi import APIRouter, Query

from app_mission_control.modules.hello.domain.models import (
    Echo,
    EchoRequest,
)
from app_mission_control.modules.hello.ports.inbound import (
    HelloUseCases,
)


def build_router(use_cases: HelloUseCases) -> APIRouter:
    """Create the routes, delegating every call to ``use_cases``."""
    router = APIRouter()

    @router.get("/echo")
    async def echo(request: Annotated[EchoRequest, Query()]) -> Echo:
        """Echo the text back, stamped with when it was received."""
        return await use_cases.echo(request)

    return router
