"""docs/screenshots/ against the end-to-end run's screenshots (local/screenshots.py): compared
by the run itself, and brought in step by `make screenshots`.

The module is the local run's, outside the package, so it is loaded from its file.
"""

import hashlib
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCREENSHOTS = Path(__file__).resolve().parents[2] / "local" / "screenshots.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("e2e_screenshots", SCREENSHOTS)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


screenshots = load()


def test_the_copy_ends_up_holding_exactly_what_the_run_wrote(tmp_path: Path) -> None:
    written, committed = tmp_path / "logs", tmp_path / "docs"
    written.mkdir()
    committed.mkdir()
    (written / "overview-360-light.png").write_bytes(b"new")
    (written / "overview-360-dark.png").write_bytes(b"same")
    (written / "workstream-360-light.png").write_bytes(b"first")
    (written / "notes.txt").write_bytes(b"not a screenshot")
    (committed / "overview-360-light.png").write_bytes(b"old")
    (committed / "overview-360-dark.png").write_bytes(b"same")
    (committed / "sessions-360-light.png").write_bytes(b"of a view the run no longer shoots")
    (committed / "README.md").write_bytes(b"kept")

    expected = {
        "overview-360-light.png": "updated",
        "overview-360-dark.png": "unchanged",
        "workstream-360-light.png": "added",
        "sessions-360-light.png": "removed",
    }
    # What the end-to-end test asks: the same answer, and nothing done.
    before = {path.name: path.read_bytes() for path in committed.iterdir()}
    assert screenshots.compare(written, committed) == expected
    assert {path.name: path.read_bytes() for path in committed.iterdir()} == before
    assert screenshots.refresh(written, committed) == expected
    assert {path.name: path.read_bytes() for path in committed.iterdir()} == {
        "overview-360-light.png": b"new",
        "overview-360-dark.png": b"same",
        "workstream-360-light.png": b"first",
        "README.md": b"kept",
    }
    # In step now: a second copy changes nothing.
    assert set(screenshots.compare(written, committed).values()) == {"unchanged"}
    assert set(screenshots.refresh(written, committed).values()) == {"unchanged"}


def test_with_no_screenshot_written_nothing_is_removed_and_the_error_names_the_run(
    tmp_path: Path,
) -> None:
    committed = tmp_path / "docs"
    committed.mkdir()
    (committed / "overview-360-light.png").write_bytes(b"kept")
    for written in (tmp_path / "never-made", tmp_path):
        with pytest.raises(FileNotFoundError, match="make e2e"):
            screenshots.refresh(written, committed)
    assert (committed / "overview-360-light.png").read_bytes() == b"kept"


def test_the_report_gives_each_screenshot_a_short_hash_of_what_was_written_and_committed(
    tmp_path: Path,
) -> None:
    """So that two machines' logs show whether they wrote the same bytes."""
    written, committed = tmp_path / "logs", tmp_path / "docs"
    written.mkdir()
    committed.mkdir()
    (written / "b.png").write_bytes(b"same")
    (written / "a.png").write_bytes(b"new")
    (written / "c.png").write_bytes(b"first")
    (committed / "b.png").write_bytes(b"same")
    (committed / "a.png").write_bytes(b"old")
    (committed / "d.png").write_bytes(b"gone")
    hashes = {
        text: hashlib.sha256(text).hexdigest()[:12]
        for text in (b"same", b"new", b"old", b"first", b"gone")
    }
    assert screenshots.short_hash(written / "a.png") == hashes[b"new"]
    assert len(hashes[b"new"]) == 12
    assert screenshots.short_hash(written / "d.png") == "none"
    outcome = screenshots.compare(written, committed)
    assert screenshots.report(written, committed, outcome) == [
        f"updated   a.png  written {hashes[b'new']}  committed {hashes[b'old']}",
        f"unchanged b.png  written {hashes[b'same']}  committed {hashes[b'same']}",
        f"added     c.png  written {hashes[b'first']}  committed none",
        f"removed   d.png  written none  committed {hashes[b'gone']}",
    ]
