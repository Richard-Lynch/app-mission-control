"""The token directory: one token per owner, read from its file each time it is asked."""

from pathlib import Path

import pytest

from app_mission_control.modules.collector.adapters.github_gh import (
    MISSING_FILE,
    UNREADABLE_FILE,
)
from app_mission_control.modules.collector.adapters.github_tokens import (
    MAX_TOKEN_BYTES,
    TokenDirectory,
    TokenError,
)

TOKEN = "github_pat_" + "Ab1_" * 20
"""An invented token in a fine-grained one's shape."""


def test_an_owners_token_is_its_file_without_the_white_space_around_it(tmp_path: Path) -> None:
    (tmp_path / "acme").write_text(f"{TOKEN}\n")
    assert TokenDirectory(tmp_path).read("acme") == TOKEN


def test_the_file_is_named_after_the_owner_in_lower_case(tmp_path: Path) -> None:
    (tmp_path / "acme-corp").write_text(TOKEN)
    assert TokenDirectory(tmp_path).read("Acme-Corp") == TOKEN


def test_a_file_replaced_by_a_rename_is_read_as_it_is_now(tmp_path: Path) -> None:
    tokens = TokenDirectory(tmp_path)
    (tmp_path / "acme").write_text(TOKEN)
    assert tokens.read("acme") == TOKEN
    (tmp_path / ".acme.partial").write_text(TOKEN + "2")
    (tmp_path / ".acme.partial").replace(tmp_path / "acme")
    assert tokens.read("acme") == TOKEN + "2"


@pytest.mark.parametrize("owner", ["initech", "..", ".", "a/b", "", ".hidden", "a" * 101])
def test_an_owner_with_no_file_is_said_in_fixed_words(owner: str, tmp_path: Path) -> None:
    (tmp_path / "acme").write_text(TOKEN)
    (tmp_path / ".hidden").write_text(TOKEN)
    with pytest.raises(TokenError) as raised:
        TokenDirectory(tmp_path).read(owner)
    assert str(raised.value) == MISSING_FILE


def test_a_directory_that_is_not_there_holds_no_token(tmp_path: Path) -> None:
    tokens = TokenDirectory(tmp_path / "absent")
    assert tokens.owners() == []
    with pytest.raises(TokenError, match="no token for this owner"):
        tokens.read("acme")


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\n",
        b"two words",
        b"line one\nline two",
        b"\xc3\xa9t\xc3\xa9",
        b"\xff\xfe",
        b"tab\there",
        b"x" * (MAX_TOKEN_BYTES + 1),
        b"x" * 5000,
    ],
)
def test_a_file_that_holds_no_token_is_said_in_fixed_words_and_never_repeated(
    content: bytes, tmp_path: Path
) -> None:
    (tmp_path / "acme").write_bytes(content)
    with pytest.raises(TokenError) as raised:
        TokenDirectory(tmp_path).read("acme")
    assert str(raised.value) == UNREADABLE_FILE
    assert raised.value.__cause__ is None  # nothing of the file, or its path, travels with it


def test_a_file_that_cannot_be_read_is_said_without_its_path(tmp_path: Path) -> None:
    (tmp_path / "acme").mkdir()  # opening a directory fails as an unreadable file does
    with pytest.raises(TokenError) as raised:
        TokenDirectory(tmp_path).read("acme")
    assert str(raised.value) == UNREADABLE_FILE
    assert str(tmp_path) not in str(raised.value)


def test_the_owners_are_the_files_named_as_one_and_nothing_else(tmp_path: Path) -> None:
    for name in ("initech", "acme", ".acme.partial", "..data", "Upper", "with space"):
        (tmp_path / name).write_text(TOKEN)
    assert TokenDirectory(tmp_path).owners() == ["acme", "initech"]
