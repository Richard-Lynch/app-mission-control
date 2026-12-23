"""What the app answers a request that fails validation: a 422 with nothing the sender wrote.

FastAPI's own answer carries, for every error, the value that was refused (``input``): a large
invalid body comes back whole, several times over. This one keeps FastAPI's shape
(``{"detail": [{"type", "loc", "msg"}]}``), bounds it and builds it from the app's own words alone:

- no ``input`` and no ``ctx``, and the first ``MAX_ERRORS`` errors only (``error_count`` says how
  many there were);
- ``type`` is the validator's own name for the error, never the sender's;
- ``msg`` is the validator's message only for an error type whose message cannot quote the request
  (``_QUOTES_NOTHING`` and ``_QUOTES_THE_SCHEMA``, a closed list); any other, pydantic's "Input tag
  '…' found" for a wrong ``source`` among them, is answered in fixed words;
- a step of ``loc`` is a list index, or a name the app's own API document has (a field, a
  parameter, a union's tag); any other step is a name the sender wrote (a field that is not in the
  contract), and is answered as ``UNKNOWN_STEP``.

So a marker sent anywhere in a request, as a value, a field's name or a tag, is in no 422.
"""

from collections.abc import Iterator, Mapping, Sequence
from http import HTTPStatus

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

MAX_ERRORS = 20
MAX_MESSAGE_CHARS = 200
MAX_LOCATION_STEPS = 12
MAX_LOCATION_STEP_CHARS = 64
UNKNOWN_STEP = "(not in the contract)"
"""What a step of a location is answered as when it is not a name of the app's own."""
INVALID = "Input is not valid"
"""The message of an error whose own message could quote the request."""
FIXED_MESSAGES: Mapping[str, str] = {
    "union_tag_invalid": "Input tag does not match any of the expected tags",
    "json_invalid": "The body is not valid JSON",
}
"""Fixed words for the error types worth more than ``INVALID``."""

_QUOTES_NOTHING = frozenset(
    {
        "missing",
        "extra_forbidden",
        "none_required",
        "string_type",
        "int_type",
        "int_parsing",
        "int_from_float",
        "bool_type",
        "bool_parsing",
        "list_type",
        "dict_type",
        "model_attributes_type",
        "datetime_type",
        "timezone_aware",
    }
)
"""The error types whose message has no placeholder at all: the validator's own fixed words.
The ones the app's requests can meet; a test meets each with a marker and finds none of it."""
_QUOTES_THE_SCHEMA = frozenset(
    {
        "string_pattern_mismatch",  # the pattern
        "string_too_short",  # the minimum length
        "string_too_long",  # the maximum length
        "literal_error",  # the values the contract allows
        "model_type",  # the model's name
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
        "union_tag_not_found",  # the discriminator's name
        # A validator of the app's own: each raises fixed words, never the value it refused.
        "value_error",
    }
)
"""The error types whose message has a placeholder that only the app's own schema fills."""
KEPT = _QUOTES_NOTHING | _QUOTES_THE_SCHEMA
"""Every error type answered with the validator's own message; any other gets fixed words."""
_REQUEST_PARTS = frozenset({"body", "path", "query", "header", "cookie"})

type Step = str | int


def _cut(text: str, length: int) -> str:
    return text if len(text) <= length else f"{text[:length]}…"


def _names(node: object) -> Iterator[str]:
    """Every name an API document gives a field, a parameter or a union's tag."""
    if isinstance(node, list):
        for item in node:
            yield from _names(item)
        return
    if not isinstance(node, dict):
        return
    properties = node.get("properties")
    if isinstance(properties, dict):
        yield from (name for name in properties if isinstance(name, str))
    mapping = node.get("mapping")
    if isinstance(mapping, dict):
        yield from (tag for tag in mapping if isinstance(tag, str))
    parameters = node.get("parameters")
    if isinstance(parameters, list):
        for parameter in parameters:
            name = parameter.get("name") if isinstance(parameter, dict) else None
            if isinstance(name, str):
                yield name
    for value in node.values():
        yield from _names(value)


def known_steps(document: Mapping[str, object]) -> frozenset[str]:
    """The names a location may hold: the request's parts, and those of the API ``document``."""
    return _REQUEST_PARTS | frozenset(_names(dict(document)))


def _location(steps: object, known: frozenset[str]) -> list[Step]:
    """Where in the request an error is: list indexes and the app's own names, bounded."""
    if not isinstance(steps, (list, tuple)):
        return []
    return [
        step if isinstance(step, int) else _step(step, known) for step in steps[:MAX_LOCATION_STEPS]
    ]


def _step(step: object, known: frozenset[str]) -> str:
    if isinstance(step, str) and step in known:
        return _cut(step, MAX_LOCATION_STEP_CHARS)
    return UNKNOWN_STEP


def _message(kind: str, message: object) -> str:
    """The validator's message when it cannot quote the request, else fixed words."""
    if kind in KEPT:
        return _cut(str(message), MAX_MESSAGE_CHARS)
    return FIXED_MESSAGES.get(kind, INVALID)


def bounded_errors(
    errors: Sequence[object], known: frozenset[str] = _REQUEST_PARTS
) -> list[dict[str, object]]:
    """The first ``MAX_ERRORS`` of ``errors`` as type, location and message alone.

    ``known`` is the names a location may hold (``known_steps``); every other is ``UNKNOWN_STEP``.
    """
    bounded: list[dict[str, object]] = []
    for error in errors[:MAX_ERRORS]:
        if not isinstance(error, dict):
            continue
        kind = _cut(str(error.get("type", "")), MAX_MESSAGE_CHARS)
        bounded.append(
            {
                "type": kind,
                "loc": _location(error.get("loc"), known),
                "msg": _message(kind, error.get("msg", "")),
            }
        )
    return bounded


def _known_steps_of(app: object) -> frozenset[str]:
    """The names of ``app``'s API document, which FastAPI builds once and keeps."""
    if not isinstance(app, FastAPI):
        return _REQUEST_PARTS
    return known_steps(app.openapi())


async def validation_refusal(request: Request, error: Exception) -> JSONResponse:
    """Answer 422 with the bounded errors; the handler of ``RequestValidationError``."""
    errors: Sequence[object] = error.errors() if isinstance(error, RequestValidationError) else ()
    return JSONResponse(
        {
            "detail": bounded_errors(errors, _known_steps_of(request.app)),
            "error_count": len(errors),
        },
        status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
    )
