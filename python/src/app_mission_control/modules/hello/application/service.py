"""Implements the use cases (``ports/inbound.py``). Framework-free: its collaborators are ports."""

import structlog

from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.hello.domain.models import (
    Echo,
    EchoRequest,
)
from app_mission_control.modules.hello.ports.inbound import (
    HelloUseCases,
)


class HelloService(HelloUseCases):
    """Implements the module's use-case port (subclassed, so the type checker holds it to it)."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def echo(self, request: EchoRequest) -> Echo:
        """Echo ``request.text``, stamped with the clock's time."""
        echo = Echo(text=request.text, received_at=self._clock.now())
        # A logger per call: cached loggers would ignore later configuration (tests' capture_logs).
        structlog.get_logger(__name__).info("echoed", text=request.text)
        return echo
