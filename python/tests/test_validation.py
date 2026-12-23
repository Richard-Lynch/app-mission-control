"""The bounded 422 (``validation.py``): what is wrong and where, in the app's own words alone."""

from collections.abc import Mapping, Sequence
from typing import Annotated, Literal

import pytest
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

from app_mission_control.validation import (
    FIXED_MESSAGES,
    INVALID,
    KEPT,
    MAX_ERRORS,
    MAX_LOCATION_STEP_CHARS,
    MAX_LOCATION_STEPS,
    MAX_MESSAGE_CHARS,
    UNKNOWN_STEP,
    bounded_errors,
    known_steps,
)

MARK = "never-sent-back"
KNOWN = known_steps({"components": {"schemas": {"Thing": {"properties": {"data": {}, "ref": {}}}}}})


def test_an_error_keeps_its_type_location_and_message_alone() -> None:
    error = {
        "type": "missing",
        "loc": ("body", "data", 3, "ref"),
        "msg": "Field required",
        "input": {"sent": "back"},
        "ctx": {"error": "sent back"},
        "url": "https://example.com/missing",
    }
    assert bounded_errors([error], KNOWN) == [
        {"type": "missing", "loc": ["body", "data", 3, "ref"], "msg": "Field required"}
    ]


def test_only_the_first_errors_are_answered() -> None:
    errors = [{"type": "missing", "loc": ("body", n), "msg": "Field required"} for n in range(500)]
    bounded = bounded_errors(errors)
    assert [error["loc"] for error in bounded] == [["body", n] for n in range(MAX_ERRORS)]


def test_a_long_message_or_location_is_cut() -> None:
    name = "k" * 5000
    known = known_steps({"properties": {name: {}}})
    error = {"type": "missing", "loc": (name,) * 50, "msg": "m" * 5000}
    (bounded,) = bounded_errors([error], known)
    assert bounded == {
        "type": "missing",
        "loc": ["k" * MAX_LOCATION_STEP_CHARS + "…"] * MAX_LOCATION_STEPS,
        "msg": "m" * MAX_MESSAGE_CHARS + "…",
    }


def test_an_error_of_no_known_shape_is_answered_without_its_content() -> None:
    assert bounded_errors(["sent back", {"loc": "sent back"}, {}]) == [
        {"type": "", "loc": [], "msg": INVALID},
        {"type": "", "loc": [], "msg": INVALID},
    ]


def test_a_step_that_is_not_a_name_of_the_apps_own_is_not_answered() -> None:
    """A field outside the contract is named by the sender: where it is, is still said."""
    error = {
        "type": "extra_forbidden",
        "loc": ("body", "data", 0, MARK, ("a", "tuple"), None),
        "msg": "Extra inputs are not permitted",
    }
    assert bounded_errors([error], KNOWN) == [
        {
            "type": "extra_forbidden",
            "loc": ["body", "data", 0, UNKNOWN_STEP, UNKNOWN_STEP, UNKNOWN_STEP],
            "msg": "Extra inputs are not permitted",
        }
    ]


def test_the_names_of_an_api_document_are_its_fields_parameters_and_tags() -> None:
    document: dict[str, object] = {
        "paths": {"/things/{kind}": {"put": {"parameters": [{"name": "kind", "in": "path"}]}}},
        "components": {
            "schemas": {
                "Thing": {
                    "properties": {"ref": {"type": "string"}, "inner": {"properties": {"x": {}}}}
                },
                "Either": {"discriminator": {"propertyName": "ref", "mapping": {"one": "#/a"}}},
            }
        },
    }
    assert known_steps(document) == {
        *("body", "path", "query", "header", "cookie"),
        *("kind", "ref", "inner", "x", "one"),
    }


@pytest.mark.parametrize(
    ("kind", "message", "answered"),
    [
        (
            "union_tag_invalid",
            f"Input tag '{MARK}' found using 'source' does not match any of the expected tags",
            FIXED_MESSAGES["union_tag_invalid"],
        ),
        ("json_invalid", f"Invalid JSON: {MARK}", FIXED_MESSAGES["json_invalid"]),
        ("uuid_parsing", f"Input should be a valid UUID, found `{MARK}`", INVALID),
        ("a_type_nobody_has_heard_of", MARK, INVALID),
        ("string_pattern_mismatch", "String should match pattern '^a$'", None),
        ("literal_error", "Input should be 'open' or 'closed'", None),
        ("value_error", "Value error, closed_at must be set when the issue is closed", None),
        ("missing", "Field required", None),
        ("extra_forbidden", "Extra inputs are not permitted", None),
    ],
)
def test_a_message_that_could_quote_the_request_is_answered_in_fixed_words(
    kind: str, message: str, answered: str | None
) -> None:
    (bounded,) = bounded_errors([{"type": kind, "loc": ("body",), "msg": message}])
    assert bounded["msg"] == (message if answered is None else answered)
    assert bounded["type"] == kind


class Inner(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["inner"]


class Other(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: Literal["other"]


class Probe(BaseModel):
    """One field per kind of value the app's requests hold."""

    model_config = ConfigDict(extra="forbid")

    required: str
    nothing: None
    text: str
    whole: int
    flag: bool
    items: list[str]
    table: dict[str, int]
    inner: Inner
    other: Other
    moment: AwareDatetime
    shaped: Annotated[str, Field(pattern="^[a-z]$", min_length=1, max_length=1)]
    choice: Literal["open", "closed"]
    above: Annotated[int, Field(gt=0)]
    at_least: Annotated[int, Field(ge=0)]
    below: Annotated[int, Field(lt=0)]
    at_most: Annotated[int, Field(le=0)]
    either: Annotated[Inner | Other, Field(discriminator="kind")]
    checked: str

    @field_validator("checked")
    @classmethod
    def _never(cls, _value: str) -> str:
        msg = "checked is never right"
        raise ValueError(msg)


VALID: dict[str, object] = {
    "required": "x",
    "nothing": None,
    "text": "x",
    "whole": 1,
    "flag": True,
    "items": [],
    "table": {},
    "inner": {"kind": "inner"},
    "other": {"kind": "other"},
    "moment": "2026-01-01T12:00:00Z",
    "shaped": "a",
    "choice": "open",
    "above": 1,
    "at_least": 0,
    "below": -1,
    "at_most": 0,
    "either": {"kind": "other"},
    "checked": "x",
}
REFUSED: list[tuple[str, object, str]] = [
    ("nothing", MARK, "none_required"),
    ("text", [MARK], "string_type"),
    ("whole", [MARK], "int_type"),
    ("whole", MARK, "int_parsing"),
    ("whole", 1.5, "int_from_float"),
    ("flag", [MARK], "bool_type"),
    ("flag", MARK, "bool_parsing"),
    ("items", MARK, "list_type"),
    ("table", MARK, "dict_type"),
    ("inner", MARK, "model_type"),
    ("other", MARK, "model_attributes_type"),
    ("inner", {"kind": "inner", MARK: MARK}, "extra_forbidden"),
    ("moment", [MARK], "datetime_type"),
    ("moment", "2026-01-01T12:00:00", "timezone_aware"),
    ("moment", MARK, "datetime_from_date_parsing"),
    ("shaped", "M", "string_pattern_mismatch"),
    ("shaped", "", "string_too_short"),
    ("shaped", MARK, "string_too_long"),
    ("choice", MARK, "literal_error"),
    ("above", 0, "greater_than"),
    ("at_least", -1, "greater_than_equal"),
    ("below", 0, "less_than"),
    ("at_most", 1, "less_than_equal"),
    ("either", {MARK: MARK}, "union_tag_not_found"),
    ("either", {"kind": MARK}, "union_tag_invalid"),
    ("checked", MARK, "value_error"),
]


def raised(document: dict[str, object]) -> Sequence[Mapping[str, object]]:
    with pytest.raises(ValidationError) as refusal:
        Probe.model_validate(document)
    return refusal.value.errors()


def test_no_message_the_validator_really_writes_brings_the_request_back() -> None:
    """Every type whose message is kept, met for real with a marker as the refused value."""
    known = known_steps(Probe.model_json_schema())
    met: dict[str, str] = {}
    for field, value, kind in REFUSED:
        errors = [error for error in raised({**VALID, field: value}) if error["type"] == kind]
        assert errors, (field, kind)
        for bounded, error in zip(bounded_errors(errors, known), errors, strict=True):
            assert MARK not in str(bounded), (field, kind)
            met[kind] = str(bounded["msg"])
            if kind in KEPT:
                assert bounded["msg"] == error["msg"]
    without = {key: value for key, value in VALID.items() if key != "required"}
    (missing,) = (error for error in raised(without) if error["type"] == "missing")
    (bounded,) = bounded_errors([missing], known)
    assert bounded == {"type": "missing", "loc": ["required"], "msg": "Field required"}
    assert set(met) | {"missing"} >= KEPT  # each kept type was met, and brought nothing back
    assert met["union_tag_invalid"] == FIXED_MESSAGES["union_tag_invalid"]
    assert met["datetime_from_date_parsing"] == INVALID
