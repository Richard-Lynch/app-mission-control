"""Driving port: the use cases the interfaces call. Async, so an implementation can await I/O."""

from typing import Protocol

from app_mission_control.modules.hello.domain.models import (
    Echo,
    EchoRequest,
)


class HelloUseCases(Protocol):
    """What the outside world can ask of this module."""

    async def echo(self, request: EchoRequest) -> Echo:
        """Echo ``request.text``."""
        ...
