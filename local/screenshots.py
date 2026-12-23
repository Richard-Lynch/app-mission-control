"""Bring docs/screenshots/ in step with what the end-to-end test wrote: `make screenshots`.

The end-to-end test (local/e2e.py) writes the examples' pages as screenshots to logs/e2e/, which
git ignores; docs/screenshots/ is the committed copy. `make screenshots` runs the test and then
this, so the copy is of a run that passed, on this checkout as it is now.

Afterwards docs/screenshots/ holds exactly the run's screenshots: one whose bytes differ is
replaced, one the run no longer makes is removed, and each is named in what this prints. Nothing
compares the two in `make check`: a page says how long ago its data was collected, by the clock
of the app under test, so two runs of the same code do not always write the same bytes
(design section 7). Standard library only.
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WRITTEN = ROOT / "logs" / "e2e"
COMMITTED = ROOT / "docs" / "screenshots"


def refresh(written: Path, committed: Path) -> dict[str, str]:
    """Make `committed` hold exactly the screenshots in `written`; say what became of each name."""
    fresh = {shot.name: shot for shot in sorted(written.glob("*.png"))}
    if not fresh:
        raise FileNotFoundError(
            f"no screenshot in {written}: the end-to-end test writes them (`make e2e`)"
        )
    committed.mkdir(parents=True, exist_ok=True)
    outcome: dict[str, str] = {}
    for name, shot in fresh.items():
        copy = committed / name
        if not copy.exists():
            outcome[name] = "added"
        elif copy.read_bytes() != shot.read_bytes():
            outcome[name] = "updated"
        else:
            outcome[name] = "unchanged"
            continue
        shutil.copyfile(shot, copy)
    for copy in sorted(committed.glob("*.png")):
        if copy.name not in fresh:
            copy.unlink()
            outcome[copy.name] = "removed"
    return outcome


def main() -> None:
    try:
        outcome = refresh(WRITTEN, COMMITTED)
    except FileNotFoundError as error:
        raise SystemExit(f"screenshots: {error}") from error
    where = COMMITTED.relative_to(ROOT)
    for name, became in sorted(outcome.items()):
        print(f"  {became:<9} {where}/{name}")
    changed = sum(became != "unchanged" for became in outcome.values())
    print(
        f"screenshots: {changed} of {len(outcome)} changed in {where}/"
        + (": commit them" if changed else "")
    )


if __name__ == "__main__":
    sys.exit(main())
