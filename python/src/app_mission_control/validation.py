"""What the app answers a request that fails validation: a 422 that never echoes the request.

FastAPI's own answer carries, for every error, the value that was refused (``input``): a large
invalid body comes back whole, several times over. This one keeps FastAPI's shape
(``{"detail": [{"type", "loc", "msg"}]}``) and bounds it: no ``input``, no ``ctx``, the first
``MAX_ERRORS`` errors only (``error_count`` says how many there were), and each message and each
step of a location cut to a fixed length, since a field's name or a union's tag is the sender's
text too.
"""

from collections.abc import Sequence
from http import HTTPStatus

from fastapi.exceptions import RequestValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

MAX_ERRORS = 20
MAX_MESSAGE_CHARS = 200
MAX_LOCATION_STEPS = 12
MAX_LOCATION_STEP_CHARS = 64

type Step = str | int


def _cut(text: str, length: int) -> str:
    return text if len(text) <= length else f"{text[:length]}…"


def _location(steps: object) -> list[Step]:
    """Where in the request an error is: field names and list indexes, each bounded."""
    if not isinstance(steps, (list, tuple)):
        return []
    return [
        step if isinstance(step, int) else _cut(str(step), MAX_LOCATION_STEP_CHARS)
        for step in steps[:MAX_LOCATION_STEPS]
    ]


def bounded_errors(errors: Sequence[object]) -> list[dict[str, object]]:
    """The first ``MAX_ERRORS`` of ``errors`` as type, location and message alone."""
    bounded: list[dict[str, object]] = []
    for error in errors[:MAX_ERRORS]:
        if not isinstance(error, dict):
            continue
        bounded.append(
            {
                "type": _cut(str(error.get("type", "")), MAX_MESSAGE_CHARS),
                "loc": _location(error.get("loc")),
                "msg": _cut(str(error.get("msg", "")), MAX_MESSAGE_CHARS),
            }
        )
    return bounded


async def validation_refusal(_request: Request, error: Exception) -> JSONResponse:
    """Answer 422 with the bounded errors; the handler of ``RequestValidationError``."""
    errors: Sequence[object] = error.errors() if isinstance(error, RequestValidationError) else ()
    return JSONResponse(
        {"detail": bounded_errors(errors), "error_count": len(errors)},
        status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
    )
