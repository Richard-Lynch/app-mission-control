"""The local run's own files, outside the package: ``project.mk``, ``local/compose.yaml`` and the
end-to-end test's start (``local/e2e.py``). What they promise in the design's section 7.

``make collect`` is run for real, by the ``make`` on this machine, over a ``uv`` on its PATH that
only says what it was handed: the app's address in its environment, and its arguments.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP_URL = "APP_MISSION_CONTROL_COLLECTOR_APP_URL"
MAKE = shutil.which("make") or "make"
"""The make on PATH, as a person runs it."""
FAKE_UV = """#!{python}
import json, os, sys
print(json.dumps({{"app_url": os.environ.get("{name}"), "argv": sys.argv[1:]}}))
"""


class MakeCollect:
    """``make collect`` of ``project.mk`` in an environment of the test's making."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        tools = tmp_path / "bin"
        tools.mkdir()
        uv = tools / "uv"
        uv.write_text(FAKE_UV.format(python=sys.executable, name=APP_URL))
        uv.chmod(0o755)
        monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)
        monkeypatch.setenv("HOME", str(tmp_path))
        for name in (APP_URL, "LOCAL_PORT", "MAKEFLAGS", "MFLAGS", "MAKELEVEL", "ARGS"):
            monkeypatch.delenv(name, raising=False)
        self._monkeypatch = monkeypatch

    def __call__(
        self, environment: dict[str, str], *args: str, target: str = "collect"
    ) -> dict[str, object]:
        """Run ``make <target>`` with ``environment`` exported; what its ``uv`` was handed."""
        with self._monkeypatch.context() as exported:
            for name, value in environment.items():
                exported.setenv(name, value)
            return _make(target, *args)


@pytest.fixture
def make_collect(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> MakeCollect:
    return MakeCollect(monkeypatch, tmp_path)


def _make(target: str, *args: str) -> dict[str, object]:
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] the make on PATH, as a person runs it, fixed arguments
        [MAKE, "--file", "project.mk", "--no-print-directory", target, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    handed: object = json.loads(done.stdout)
    assert isinstance(handed, dict)
    return handed


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9000",
        'http://127.0.0.1:9000/a$b"c',
        "http://127.0.0.1:9000/$HOME/$(echo no)/`echo no`/${PATH}/$$",
        'http://127.0.0.1:9000/it\'s "quoted" and\\back # hash; echo no | cat && true',
        "http://127.0.0.1:9000/$(LOCAL_PORT)/${LOCAL_URL}/%s/~",
    ],
)
@pytest.mark.parametrize("target", ["collect", "collect-watch"])
def test_make_collect_hands_an_exported_app_url_on_unchanged(
    url: str, target: str, make_collect: MakeCollect
) -> None:
    """Neither make nor the recipe's shell reads anything into the value."""
    assert make_collect({APP_URL: url}, target=target)["app_url"] == url


@pytest.mark.parametrize(
    ("environment", "url"),
    [
        ({}, "http://127.0.0.1:8642"),
        ({"LOCAL_PORT": "9000"}, "http://127.0.0.1:9000"),
        ({APP_URL: ""}, "http://127.0.0.1:8642"),  # exported and empty names no app
    ],
)
def test_make_collect_sends_to_the_local_run_when_no_app_is_named(
    environment: dict[str, str], url: str, make_collect: MakeCollect
) -> None:
    assert make_collect(environment)["app_url"] == url


@pytest.mark.parametrize(
    "port",
    [
        '1}"; touch {mark}; echo "',
        "$(shell touch {mark})",
        "`touch {mark}`",
        "$$(touch {mark})",
        "9000; touch {mark}",
        "9000 9001",
        "9000\t9001",
        "9000\n9001",
        "90a0",
        "-1",
        "",
    ],
)
@pytest.mark.parametrize("target", ["collect", "collect-watch", "local-up", "local-down"])
@pytest.mark.parametrize("given", ["exported", "on the command line"])
def test_a_local_port_that_is_not_digits_stops_make_before_any_recipe(
    port: str, target: str, given: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The port goes into recipes: a value that could say more than a number runs nothing."""
    mark = tmp_path / "mark"
    port = port.replace("{mark}", str(mark))
    MakeCollect(monkeypatch, tmp_path)  # a `uv` that would answer, were the recipe reached
    arguments = [MAKE, "--file", "project.mk", "--no-print-directory", "--dry-run", target]
    if given == "exported":
        monkeypatch.setenv("LOCAL_PORT", port)
    else:
        arguments.append(f"LOCAL_PORT={port}")
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] the make on PATH, fixed arguments
        arguments, cwd=ROOT, capture_output=True, text=True, check=False, timeout=60
    )
    assert done.returncode != 0, done.stdout
    assert "LOCAL_PORT must be a port number: digits and nothing else" in done.stderr
    assert done.stdout == ""  # not one line of a recipe, even to show it
    assert not mark.exists()
    assert str(mark) not in done.stderr  # the value is not repeated either


@pytest.mark.parametrize("given", ["exported", "on the command line"])
def test_a_local_port_of_digits_reaches_every_recipe_that_uses_it(
    given: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    MakeCollect(monkeypatch, tmp_path)
    arguments = [MAKE, "--file", "project.mk", "--no-print-directory", "--dry-run", "local-down"]
    if given == "exported":
        monkeypatch.setenv("LOCAL_PORT", "9000")
    else:
        arguments.append("LOCAL_PORT=9000")
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] the make on PATH, fixed arguments
        arguments, cwd=ROOT, capture_output=True, text=True, check=True, timeout=60
    )
    assert done.stdout == 'LOCAL_PORT="9000" docker compose --file local/compose.yaml down\n'


def test_make_collect_passes_its_arguments_to_the_collector(make_collect: MakeCollect) -> None:
    handed = make_collect({}, "ARGS=--source github")
    argv = handed["argv"]
    assert isinstance(argv, list)
    assert argv[-5:] == ["app-mission-control", "collector", "run", "--source", "github"]
    watched = make_collect({}, target="collect-watch")["argv"]
    assert isinstance(watched, list)
    assert watched[-4:] == ["app-mission-control", "collector", "run", "--watch"]


def test_the_local_runs_restart_policy_is_not_read_from_the_environment() -> None:
    """Written out in ``compose.yaml``; the end-to-end test's own is a file laid over it."""
    local_run = (ROOT / "local" / "compose.yaml").read_text(encoding="utf-8")
    assert "    restart: unless-stopped\n" in local_run
    assert "LOCAL_RESTART" not in local_run
    assert "LOCAL_RESTART" not in (ROOT / "project.mk").read_text(encoding="utf-8")
    overlay = (ROOT / "local" / "compose.e2e.yaml").read_text(encoding="utf-8")
    assert 'services:\n  app:\n    restart: "no"\n' in overlay


def e2e() -> ModuleType:
    """``local/e2e.py``, loaded as a module: nothing in it runs until ``main`` is called."""
    spec = importlib.util.spec_from_file_location("local_e2e", ROOT / "local" / "e2e.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclass looks its own module up
    # Run as a script, it finds the module beside it (browser.py) in its own directory.
    beside = str(ROOT / "local")
    sys.path.insert(0, beside)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(beside)
    return module


def test_the_end_to_end_tests_timer_is_set_before_the_wait_for_healthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = e2e()
    calls: list[tuple[str, ...]] = []

    def compose(*args: str, stdin: str | None = None) -> str:
        del stdin
        calls.append(args)
        return ""

    monkeypatch.setattr(module, "compose", compose)
    module.start("--build")
    started, timer, waited = calls
    assert started == ("up", "--build", "--detach")  # it answers once the container runs
    assert timer[:3] == ("exec", "--detach", "app")
    assert timer[-2:] == (module.REAPER, module.LIFETIME_S)
    assert waited == ("up", "--detach", "--wait")


def test_the_end_to_end_test_runs_the_local_runs_file_under_its_own_overlay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LOCAL_RESTART", raising=False)
    module = e2e()
    files = [Path(part).name for part in module.COMPOSE if part.endswith(".yaml")]
    assert files == ["compose.yaml", "compose.e2e.yaml"]
    assert [Path(part).name for part in module.LOCAL_RUN if part.endswith(".yaml")] == [
        "compose.yaml"
    ]
    assert "LOCAL_RESTART" not in module.ENVIRONMENT  # the test sets none: the overlay does it
