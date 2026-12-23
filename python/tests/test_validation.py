"""The bounded 422 (``validation.py``): what is wrong and where, never the values sent."""

from app_mission_control.validation import (
    MAX_ERRORS,
    MAX_LOCATION_STEP_CHARS,
    MAX_LOCATION_STEPS,
    MAX_MESSAGE_CHARS,
    bounded_errors,
)


def test_an_error_keeps_its_type_location_and_message_alone() -> None:
    error = {
        "type": "missing",
        "loc": ("body", "data", 3, "ref"),
        "msg": "Field required",
        "input": {"sent": "back"},
        "ctx": {"error": "sent back"},
        "url": "https://example.com/missing",
    }
    assert bounded_errors([error]) == [
        {"type": "missing", "loc": ["body", "data", 3, "ref"], "msg": "Field required"}
    ]


def test_only_the_first_errors_are_answered() -> None:
    errors = [{"type": "missing", "loc": ("body", n), "msg": "Field required"} for n in range(500)]
    bounded = bounded_errors(errors)
    assert [error["loc"] for error in bounded] == [["body", n] for n in range(MAX_ERRORS)]


def test_a_long_message_field_name_or_location_is_cut() -> None:
    error = {"type": "t" * 5000, "loc": ("k" * 5000,) * 50, "msg": "m" * 5000}
    (bounded,) = bounded_errors([error])
    assert bounded == {
        "type": "t" * MAX_MESSAGE_CHARS + "…",
        "loc": ["k" * MAX_LOCATION_STEP_CHARS + "…"] * MAX_LOCATION_STEPS,
        "msg": "m" * MAX_MESSAGE_CHARS + "…",
    }


def test_an_error_of_no_known_shape_is_answered_without_its_content() -> None:
    assert bounded_errors(["sent back", {"loc": "sent back"}, {}]) == [
        {"type": "", "loc": [], "msg": ""},
        {"type": "", "loc": [], "msg": ""},
    ]
