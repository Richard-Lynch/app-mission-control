"""Test doubles for the module's ports."""

from app_mission_control.modules.hello.domain.models import (
    Echo,
    EchoRequest,
)
from tests.conftest import NOW


class RecordingUseCases:
    """A use-case port double that records what an interface asked for."""

    def __init__(self) -> None:
        self.requests: list[EchoRequest] = []

    async def echo(self, request: EchoRequest) -> Echo:
        self.requests.append(request)
        return Echo(text="recorded", received_at=NOW)
