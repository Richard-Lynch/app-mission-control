"""``example_item`` (``tests/conftest.py``): an example's item by what names it, or an error."""

import pytest

from tests.conftest import example, example_item, item_ref, value_at


def test_an_item_is_found_by_its_ref_with_its_place_in_the_document() -> None:
    found = example_item("snapshot-github", "acme/rocket#5")
    assert found.value["title"] == "Guidance loop"
    assert found.path[:2] == ("data", "pulls")
    assert value_at(example("snapshot-github"), found.path) == found.value


@pytest.mark.parametrize(
    ("name", "ref", "field", "value"),
    [
        ("snapshot-github", "acme/launchpad", "default_branch", "main"),
        ("snapshot-github", "acme/rocket/milestone/1", "title", "First flight"),
        ("snapshot-github", "acme/rocket#2", "state", "closed"),
        ("snapshot-sessions", "22222222-2222-4222-8222-222222222222", "name", "guidance-tests"),
        ("read-overview", "acme/rocket#1", "repo", "acme/rocket"),  # a card, by its id
        ("read-overview", "source:sessions", "rule", "partial-source"),
        ("read-sessions", "22222222-2222-4222-8222-222222222222", "attach_reason", "lineage"),
    ],
)
def test_each_kind_of_item_is_named_as_the_helper_says(
    name: str, ref: str, field: str, value: object
) -> None:
    found = example_item(name, ref)
    assert (item_ref(found.value), found.value[field]) == (ref, value)


def test_an_unknown_ref_is_an_error_that_names_the_refs_the_example_holds() -> None:
    with pytest.raises(AssertionError) as raised:
        example_item("snapshot-github", "acme/rocket#404")
    said = str(raised.value)
    assert said.startswith("no item named acme/rocket#404 in snapshot-github; it holds: ")
    for held in ("acme/launchpad", "acme/rocket/milestone/1", "acme/rocket#5"):
        assert held in said


def test_a_ref_that_two_lists_hold_is_an_error_until_the_list_is_named() -> None:
    """The sessions example names ``a2`` twice: an account, and the target of an error."""
    with pytest.raises(AssertionError) as raised:
        example_item("snapshot-sessions", "a2")
    said = str(raised.value)
    assert said.startswith("2 items named a2 in snapshot-sessions, at: ")
    assert "'errors'" in said
    assert "'accounts'" in said
    account = example_item("snapshot-sessions", "a2", within="accounts")
    assert account.value == {"name": "a2"}
    assert example_item("snapshot-sessions", "a2", within="errors").value["target"] == "a2"


def test_a_ref_the_named_list_does_not_hold_is_unknown_there() -> None:
    with pytest.raises(AssertionError) as raised:
        example_item("snapshot-github", "acme/rocket#5", within="issues")
    assert str(raised.value).startswith(
        "no item named acme/rocket#5 in snapshot-github, within issues; it holds: "
    )
