"""Bring docs/screenshots/ in step with what the end-to-end test wrote: `make screenshots`.

The end-to-end test (local/e2e.py) writes the examples' pages as screenshots to logs/e2e/, which
git ignores; docs/screenshots/ is the committed copy. `make screenshots` runs the test and then
this, so the copy is of a run that passed, on this checkout as it is now.

Afterwards docs/screenshots/ holds exactly the run's screenshots: one whose bytes differ is
replaced, one the run no longer makes is removed, and each is named in what this prints. The
test holds each page still for its shot (`steady` in local/e2e.py), so a file that is named as
changed shows something else than it did, and a tree that has not changed gives `0 of 8
changed`. Every other run of the test (`make e2e`, `make smoke`) fails when the two differ
(`compare` here, `check_committed_screenshots` there). Both print, for each screenshot, a short
hash of the bytes written and of the bytes committed (`report`), so that two machines' runs can
be compared from their logs. Standard library only.
"""

import hashlib
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WRITTEN = ROOT / "logs" / "e2e"
COMMITTED = ROOT / "docs" / "screenshots"


def compare(written: Path, committed: Path) -> dict[str, str]:
    """What a refresh would do with each screenshot's name, and nothing done: `added` (the run
    wrote it and it is not committed), `updated` (its bytes differ), `removed` (committed, and
    the run does not write it) or `unchanged`."""
    fresh = {shot.name: shot for shot in sorted(written.glob("*.png"))}
    if not fresh:
        raise FileNotFoundError(
            f"no screenshot in {written}: the end-to-end test writes them (`make e2e`)"
        )
    outcome: dict[str, str] = {}
    for name, shot in fresh.items():
        copy = committed / name
        if not copy.exists():
            outcome[name] = "added"
        elif copy.read_bytes() != shot.read_bytes():
            outcome[name] = "updated"
        else:
            outcome[name] = "unchanged"
    for copy in sorted(committed.glob("*.png")):
        if copy.name not in fresh:
            outcome[copy.name] = "removed"
    return outcome


def short_hash(shot: Path) -> str:
    """The first 12 hex digits of the SHA-256 of a screenshot's bytes, or `none` if it is not
    there: short enough for a log line, and enough to tell one machine's bytes from another's."""
    return hashlib.sha256(shot.read_bytes()).hexdigest()[:12] if shot.exists() else "none"


def report(written: Path, committed: Path, outcome: dict[str, str]) -> list[str]:
    """A line per screenshot of `outcome` (`compare`), in the names' order: what became of it,
    and the short hash of the bytes written and of the bytes committed. The end-to-end test and
    `make screenshots` both print these, so that two runs' logs (CI's and a local one, say) show
    whether they wrote the same bytes."""
    return [
        f"{became:<9} {name}  written {short_hash(written / name)}"
        f"  committed {short_hash(committed / name)}"
        for name, became in sorted(outcome.items())
    ]


def refresh(written: Path, committed: Path) -> dict[str, str]:
    """Make `committed` hold exactly the screenshots in `written`; say what became of each name."""
    outcome = compare(written, committed)
    committed.mkdir(parents=True, exist_ok=True)
    for name, became in outcome.items():
        if became == "removed":
            (committed / name).unlink()
        elif became != "unchanged":
            shutil.copyfile(written / name, committed / name)
    return outcome


def main() -> None:
    try:
        # Before the copy: `committed` is then what was committed until now.
        lines = report(WRITTEN, COMMITTED, compare(WRITTEN, COMMITTED))
        outcome = refresh(WRITTEN, COMMITTED)
    except FileNotFoundError as error:
        raise SystemExit(f"screenshots: {error}") from error
    where = COMMITTED.relative_to(ROOT)
    for line in lines:
        print(f"  {line}")
    changed = sum(became != "unchanged" for became in outcome.values())
    print(
        f"screenshots: {changed} of {len(outcome)} changed in {where}/"
        + (": commit them" if changed else "")
    )


if __name__ == "__main__":
    sys.exit(main())
