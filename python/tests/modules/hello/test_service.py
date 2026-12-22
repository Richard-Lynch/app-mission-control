"""Service and schemas: examples, properties (hypothesis) and log events (structlog)."""

from datetime import UTC, datetime

import anyio
import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError
from structlog.testing import capture_logs

from app_mission_control.modules.hello.application.service import (
    HelloService,
)
from app_mission_control.modules.hello.domain.models import (
    Echo,
    EchoRequest,
)
from tests.conftest import NOW, FixedClock

texts = st.text(min_size=1, max_size=100)
aware_datetimes = st.datetimes(timezones=st.just(UTC))


@pytest.mark.anyio
async def test_echoes_hello_by_default(service: HelloService) -> None:
    assert await service.echo(EchoRequest()) == Echo(text="hello", received_at=NOW)


@given(text=texts, at=aware_datetimes)
def test_echoes_any_valid_text_at_the_clocks_time(text: str, at: datetime) -> None:
    service = HelloService(clock=FixedClock(at))
    echo = anyio.run(service.echo, EchoRequest(text=text))
    assert echo == Echo(text=text, received_at=at)


@given(text=st.text(max_size=0) | st.text(min_size=101))
def test_text_outside_1_to_100_characters_is_rejected(text: str) -> None:
    with pytest.raises(ValidationError):
        EchoRequest(text=text)


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        EchoRequest.model_validate({"nope": 1})


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        Echo(text="hi", received_at=datetime(2026, 1, 1))  # ruff: ignore[call-datetime-without-tzinfo] naive on purpose


@given(st.builds(EchoRequest, text=texts))
def test_requests_round_trip_through_json(request: EchoRequest) -> None:
    assert EchoRequest.model_validate_json(request.model_dump_json()) == request


@given(st.builds(Echo, received_at=aware_datetimes))
def test_echoes_round_trip_through_json(echo: Echo) -> None:
    assert Echo.model_validate_json(echo.model_dump_json()) == echo


@pytest.mark.anyio
async def test_each_echo_is_logged(service: HelloService) -> None:
    with capture_logs() as logs:
        await service.echo(EchoRequest(text="Ada"))
    assert logs == [{"event": "echoed", "text": "Ada", "log_level": "info"}]
