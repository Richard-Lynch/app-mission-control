"""The end-to-end test's pull of its browser image is bounded (local/browser.py, `pull`).

The image comes from a registry the test does not control, and the test is part of a required
check: one try may not hang it, a failure is tried once more, and what it says names the registry.
The module is the local run's, outside the package, so it is loaded from its file.
"""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

BROWSER = Path(__file__).resolve().parents[2] / "local" / "browser.py"
COMMAND = ["docker", "compose", "pull", "--quiet", "browser"]
REGISTRY = "Example Hub (registry.example)"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("e2e_browser", BROWSER)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


browser = load()


class Runs:
    """A stand-in for `subprocess.run`: each call takes the next outcome and is noted."""

    def __init__(self, *outcomes: int | None) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, object]] = []

    def __call__(self, command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        self.calls.append({"command": command, **options})
        outcome = self.outcomes.pop(0)
        if outcome is None:
            raise subprocess.TimeoutExpired(command, browser.PULL_S)
        return subprocess.CompletedProcess(command, outcome, "", "toomanyrequests\n")


def test_a_pull_that_works_is_made_once_within_its_bound() -> None:
    run = Runs(0)
    browser.pull(COMMAND, {"A": "b"}, REGISTRY, run=run)
    assert len(run.calls) == 1
    assert run.calls[0]["command"] == COMMAND
    assert run.calls[0]["env"] == {"A": "b"}
    assert run.calls[0]["timeout"] == browser.PULL_S
    assert 0 < browser.PULL_S <= 300


@pytest.mark.parametrize("first", [1, None])
def test_a_pull_that_fails_or_hangs_is_tried_once_more(first: int | None) -> None:
    run = Runs(first, 0)
    browser.pull(COMMAND, {}, REGISTRY, run=run)
    assert len(run.calls) == 2


def test_two_failures_end_it_and_name_the_registry() -> None:
    run = Runs(1, 1)
    with pytest.raises(browser.BrowserError) as raised:
        browser.pull(COMMAND, {}, REGISTRY, run=run)
    assert len(run.calls) == browser.PULL_TRIES == 2
    said = str(raised.value)
    assert REGISTRY in said
    assert "exit 1: toomanyrequests" in said
    assert "not the app" in said


def test_two_hangs_end_it_and_say_how_long_was_waited() -> None:
    run = Runs(None, None)
    with pytest.raises(browser.BrowserError) as raised:
        browser.pull(COMMAND, {}, REGISTRY, run=run)
    assert len(run.calls) == 2
    assert REGISTRY in str(raised.value)
    assert "no answer in 180 s" in str(raised.value)
