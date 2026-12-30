"""The local run's own files, outside the package: ``project.mk``, ``local/compose.yaml`` and the
end-to-end test's start (``local/e2e.py``). What they promise in the design's section 7.

``make collect`` is run for real, by the ``make`` on this machine, over a ``uv`` on its PATH that
only says what it was handed: the app's address in its environment, and its arguments.
"""

import base64
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from tests.local_scripts import local_script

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
    assert done.stdout == (
        'LOCAL_PORT="9000" docker compose --file local/compose.yaml '
        "--profile collector --profile system down\n"
    )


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


# --- the collector service's host side: `make collector-tokens` and `make local-up` (D20)

COLLECTOR_PY = ROOT / "local" / "collector.py"
ACME_TOKEN = "github_pat_" + "Ac" * 30
INITECH_TOKEN = "github_pat_" + "In" * 30
"""Invented tokens, in a fine-grained one's shape; the Environment below is invented too."""
ENVIRONMENT_ID = "exampleenvironmentid000001"
ENVIRONMENT_NAME = "example-mission-control"
# A 1Password command line of the test's making. It holds Environments (a name, an id, and
# variables) in a file, and does what `collector.py` asks of the real one: `--version`,
# `environment list --format=json` and `run --environment <id> -- <command>`, which runs the
# command with the Environment's variables added to its own. Like the real one, it writes
# things of its own around the command's output: here, on purpose, every secret it holds.
FAKE_OP = """#!{python}
import json, os, pathlib, subprocess, sys
state = json.loads(pathlib.Path({state!r}).read_text())
argv = sys.argv[1:]
if argv == ["--version"]:
    print(state["version"])
elif argv == ["environment", "list", "--format=json"]:
    if not state["signed_in"]:
        sys.exit("[ERROR] 2026/01/01 authorization timeout for vault Example-Vault")
    print(json.dumps([{{"id": e["id"], "name": e["name"]}} for e in state["environments"]]))
elif argv[:2] == ["run", "--environment"] and argv[3] == "--":
    found = [e for e in state["environments"] if e["id"] == argv[2]]
    if not state["signed_in"] or not found:
        sys.exit("[ERROR] 2026/01/01 no access to Environment in vault Example-Vault")
    secrets = found[0]["variables"]
    print("op: loaded", json.dumps(secrets), flush=True)
    print("op: loaded", json.dumps(secrets), file=sys.stderr, flush=True)
    sys.exit(subprocess.run(argv[4:], env={{**os.environ, **secrets}}, check=False).returncode)
else:
    sys.exit("[ERROR] unknown command " + " ".join(argv))
"""
FAKE_DOCKER = """#!{python}
import json, os, pathlib, sys
ours = ("COLLECTOR_", "LOCAL_", "SYSTEM_")
handed = {{n: v for n, v in os.environ.items() if n.startswith(ours)}}
with pathlib.Path({calls!r}).open("a") as calls:
    calls.write(json.dumps({{"argv": sys.argv[1:], "env": handed}}) + "\\n")
"""
MANIFEST = ".written-by-collector-tokens"


class Host:
    """A host of the test's making: a config, a fake `op` and a fake `docker` on its PATH."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.config = tmp_path / "config" / "collector.toml"
        self.tokens = tmp_path / "state" / "app-mission-control" / "github-tokens"
        self.state = tmp_path / "op.json"
        self.calls = tmp_path / "docker.jsonl"
        tools = tmp_path / "bin"
        tools.mkdir()
        self.config.parent.mkdir()
        for name, text in (
            ("op", FAKE_OP.format(python=sys.executable, state=str(self.state))),
            ("docker", FAKE_DOCKER.format(python=sys.executable, calls=str(self.calls))),
        ):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
        monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_CONFIG", str(self.config))
        monkeypatch.setenv("LOCAL_PORT", "9000")
        for name in ("COLLECTOR_TOKENS_DIR", "SYSTEM_SSH_DIR", "LOCAL_PROJECT"):
            monkeypatch.delenv(name, raising=False)
        self.configure({"acme": "GITHUB_TOKEN_ACME", "Initech": "GITHUB_TOKEN_INITECH"})
        self.hold({"GITHUB_TOKEN_ACME": ACME_TOKEN, "GITHUB_TOKEN_INITECH": INITECH_TOKEN})

    def configure(
        self, variables: dict[str, str], environment: str = f'environment_id = "{ENVIRONMENT_ID}"'
    ) -> None:
        lines = [f'{json.dumps(owner)} = "{name}"' for owner, name in variables.items()]
        self.config.write_text(
            f"[github]\n[github.tokens]\n{environment}\n[github.tokens.variables]\n"
            + "\n".join(lines)
            + "\n"
        )

    def hold(
        self,
        variables: dict[str, str],
        *,
        version: str = "2.41.0",
        signed_in: bool = True,
        others: tuple[tuple[str, str], ...] = (),
    ) -> None:
        """What the fake `op` holds: the Environment, and any others as (id, name)."""
        environments = [
            {"id": ENVIRONMENT_ID, "name": ENVIRONMENT_NAME, "variables": variables},
            *({"id": identity, "name": name, "variables": {}} for identity, name in others),
        ]
        self.state.write_text(
            json.dumps({"version": version, "signed_in": signed_in, "environments": environments})
        )

    def run(self, command: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] this interpreter and the repo's own script, fixed arguments
            [sys.executable, str(COLLECTOR_PY), command],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def files(self) -> list[str]:
        return sorted(entry.name for entry in self.tokens.iterdir())

    def docker_calls(self) -> list[dict[str, object]]:
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    return Host(tmp_path, monkeypatch)


def test_collector_tokens_writes_each_owners_token_to_a_file_of_its_own(host: Host) -> None:
    done = host.run("tokens")
    assert done.returncode == 0, done.stderr
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}\n"
    assert (host.tokens / "initech").read_text() == f"{INITECH_TOKEN}\n"  # lower case
    assert host.files() == [MANIFEST, "acme", "initech"]
    assert json.loads((host.tokens / MANIFEST).read_text()) == ["acme", "initech"]
    assert host.tokens.stat().st_mode & 0o777 == 0o700
    assert {entry.stat().st_mode & 0o777 for entry in host.tokens.iterdir()} == {0o600}
    assert "2 of 2 written" in done.stdout
    said = done.stdout + done.stderr
    assert ACME_TOKEN not in said  # though `op` itself wrote both, around the writer's lines
    assert INITECH_TOKEN not in said
    assert "op: loaded" not in said
    assert all(line.startswith("collector-tokens: ") for line in said.splitlines())


def test_the_environment_can_be_named_and_its_one_id_is_looked_up(host: Host) -> None:
    host.configure(
        {"acme": "GITHUB_TOKEN_ACME"}, environment=f'environment_name = "{ENVIRONMENT_NAME}"'
    )
    host.hold(
        {"GITHUB_TOKEN_ACME": ACME_TOKEN}, others=(("exampleenvironmentid000002", "another"),)
    )
    done = host.run("tokens")
    assert done.returncode == 0, done.stderr
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}\n"


@pytest.mark.parametrize(
    ("others", "signed_in", "said"),
    [
        ((), True, "no 1Password Environment is named as environment_name says (1 listed)"),
        (
            (("exampleenvironmentid000002", "wanted"), ("exampleenvironmentid000003", "wanted")),
            True,
            "2 1Password Environments have the name environment_name gives: use environment_id",
        ),
        ((("short", "wanted"),), True, "gave that Environment no id this command can use"),
        ((("exampleenvironmentid000002", "wanted"),), False, "gave no list (is `op` signed in?"),
    ],
)
def test_a_name_that_is_not_exactly_one_environment_stops_in_plain_words(
    others: tuple[tuple[str, str], ...], signed_in: bool, said: str, host: Host
) -> None:
    host.configure({"acme": "GITHUB_TOKEN_ACME"}, environment='environment_name = "wanted"')
    host.hold({"GITHUB_TOKEN_ACME": ACME_TOKEN}, others=others, signed_in=signed_in)
    done = host.run("tokens")
    assert done.returncode == 1
    assert said in done.stderr
    assert "Example-Vault" not in done.stdout + done.stderr  # nothing `op` wrote
    assert not host.tokens.exists()


@pytest.mark.parametrize("version", ["2.40.9", "1.12.0", "not a version"])
def test_an_op_older_than_the_first_with_environments_is_said_so(version: str, host: Host) -> None:
    host.hold({"GITHUB_TOKEN_ACME": ACME_TOKEN}, version=version)
    done = host.run("tokens")
    assert done.returncode == 1
    assert "`op` here is older than 2.41.0, the first with `op run --environment`" in done.stderr
    assert not host.tokens.exists()


def test_a_newer_op_with_a_suffix_in_its_version_is_new_enough(host: Host) -> None:
    host.hold(
        {"GITHUB_TOKEN_ACME": ACME_TOKEN, "GITHUB_TOKEN_INITECH": INITECH_TOKEN},
        version="2.43.0-beta.01",
    )
    assert host.run("tokens").returncode == 0


def test_collector_tokens_without_op_says_it_is_needed_and_which_version(
    host: Host, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "bin" / "op").unlink()
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    done = host.run("tokens")
    assert done.returncode == 1
    assert "(`op`) is not on PATH or did not answer; it is needed at 2.41.0 or later" in done.stderr
    assert not host.tokens.exists()


def test_an_op_that_will_not_hand_the_environment_over_fails_and_changes_no_file(
    host: Host,
) -> None:
    assert host.run("tokens").returncode == 0
    host.hold({"GITHUB_TOKEN_ACME": ACME_TOKEN + "2"}, signed_in=False)
    done = host.run("tokens")
    assert done.returncode == 1
    assert "`op run --environment` did not run the writer (exit code 1)" in done.stderr
    assert "No token file was changed" in done.stderr
    assert "Example-Vault" not in done.stdout + done.stderr
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}\n"


def test_collector_tokens_replaces_a_token_by_a_rename_and_drops_an_owner_no_longer_named(
    host: Host,
) -> None:
    assert host.run("tokens").returncode == 0
    before = (host.tokens / "acme").stat().st_ino
    host.hold({"GITHUB_TOKEN_ACME": ACME_TOKEN + "2"})
    host.configure({"acme": "GITHUB_TOKEN_ACME"})
    done = host.run("tokens")
    assert done.returncode == 0, done.stderr
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}2\n"
    assert (host.tokens / "acme").stat().st_ino != before  # a new file renamed over the old
    assert host.files() == [MANIFEST, "acme"]
    assert "removed the token for initech: the config no longer names it" in done.stdout
    assert json.loads((host.tokens / MANIFEST).read_text()) == ["acme"]


def test_a_variable_the_environment_lacks_fails_for_its_owner_and_leaves_the_file_as_it_was(
    host: Host,
) -> None:
    assert host.run("tokens").returncode == 0
    host.hold({"GITHUB_TOKEN_ACME": ACME_TOKEN + "2"})  # initech's is no longer there
    done = host.run("tokens")
    assert done.returncode == 1
    assert (
        "FAILED for initech: the Environment has no variable GITHUB_TOKEN_INITECH that holds "
        "a token" in done.stderr
    )
    assert (host.tokens / "initech").read_text() == f"{INITECH_TOKEN}\n"
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}2\n"
    assert "1 of 2 written" in done.stdout
    assert json.loads((host.tokens / MANIFEST).read_text()) == ["acme", "initech"]


def test_a_variable_of_the_hosts_own_environment_is_overridden_by_the_environments(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN_ACME", "github_pat_" + "Sh" * 30)  # the shell's own
    assert host.run("tokens").returncode == 0
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}\n"


def test_a_variable_the_environment_lacks_is_never_read_from_the_hosts_own_environment(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell_token = "ghp_" + "Sh" * 18  # one that can write, say
    monkeypatch.setenv("GITHUB_TOKEN_ACME", shell_token)
    host.hold({"GITHUB_TOKEN_INITECH": INITECH_TOKEN})
    done = host.run("tokens")
    assert done.returncode == 1
    assert "FAILED for acme: the Environment has no variable GITHUB_TOKEN_ACME" in done.stderr
    assert host.files() == [MANIFEST, "initech"]
    assert shell_token not in done.stdout + done.stderr


@pytest.mark.parametrize("answer", ["", "two words", "line one\nline two", "\u00e9t\u00e9"])
def test_what_a_variable_holds_is_written_only_if_it_is_a_token(answer: str, host: Host) -> None:
    host.hold({"GITHUB_TOKEN_ACME": answer, "GITHUB_TOKEN_INITECH": INITECH_TOKEN})
    done = host.run("tokens")
    assert done.returncode == 1
    assert not (host.tokens / "acme").exists()
    assert host.files() == [MANIFEST, "initech"]  # and nothing half-written is left
    if answer:
        assert answer not in done.stdout + done.stderr


OWNERS = '[github.tokens.variables]\nacme = "GITHUB_TOKEN_ACME"\n'
BY_ID = f'[github.tokens]\nenvironment_id = "{ENVIRONMENT_ID}"\n'


@pytest.mark.parametrize(
    ("config", "said"),
    [
        (None, "no config file at"),
        ("not toml [", "cannot be read as TOML"),
        ("[github]\n", "names no token: add a [github.tokens] table"),
        ("[github.tokens]\n", "names no token: add a [github.tokens] table"),
        (OWNERS, "name the Environment once, by environment_id or by environment_name"),
        (
            BY_ID + 'environment_name = "example"\n' + OWNERS,
            "name the Environment once, by environment_id or by environment_name",
        ),
        ('[github.tokens]\nenvironment_id = "not an id"\n' + OWNERS, "is not an Environment's id"),
        ("[github.tokens]\nenvironment_name = 5\n" + OWNERS, "environment_name is not a name"),
        (BY_ID, "[github.tokens.variables] names no owner"),
        (
            BY_ID + f'[github.tokens.variables]\nacme = "{ACME_TOKEN.replace("_", "-")}"\n',
            "the value for acme is not a variable's name",
        ),
        (BY_ID + "[github.tokens.variables]\nacme = 5\n", "is not a variable's name"),
        (
            BY_ID + f'[github.tokens.variables]\nacme = "{ACME_TOKEN}"\n',
            "the value for acme looks like a token itself",
        ),
        (BY_ID + '[github.tokens.variables]\nacme = "1ST"\n', "is not a variable's name"),
        (BY_ID + '[github.tokens.variables]\n"a/b" = "A"\n', "every key of variables is an owner"),
        (
            BY_ID + '[github.tokens.variables]\nAcme = "A"\nacme = "B"\n',
            "acme is named twice, in two cases",
        ),
        (
            '[github.tokens]\nacme = "op://Example-Vault/acme-read-only/password"\n',
            "its keys are environment_id or environment_name, and variables",
        ),
    ],
)
def test_a_config_that_names_no_usable_environment_stops_before_op_is_run(
    config: str | None, said: str, host: Host
) -> None:
    if config is None:
        host.config.unlink()
    else:
        host.config.write_text(config)
    host.state.unlink()  # an `op` that is run at all fails here, in other words
    done = host.run("tokens")
    assert done.returncode == 1
    assert said in done.stderr
    assert ACME_TOKEN not in done.stderr  # a token pasted in is not repeated
    assert ACME_TOKEN.replace("_", "-") not in done.stderr
    assert not host.tokens.exists()


def test_a_directory_that_holds_anything_else_is_refused_and_nothing_in_it_is_touched(
    host: Host, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A directory named by mistake: the command removes only what it wrote itself."""
    other = tmp_path / "documents"
    other.mkdir(mode=0o755)
    (other / "notes").write_text("mine")  # a name an owner could have
    (other / "folder").mkdir()
    monkeypatch.setenv("COLLECTOR_TOKENS_DIR", str(other))
    done = host.run("tokens")
    assert done.returncode == 1
    assert "holds 2 thing(s) this command did not write" in done.stderr
    assert "nothing there was touched" in done.stderr
    assert sorted(entry.name for entry in other.iterdir()) == ["folder", "notes"]
    assert (other / "notes").read_text() == "mine"
    assert other.stat().st_mode & 0o777 == 0o755  # nor its mode


def test_the_configs_own_directory_is_refused_as_the_token_directory(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLLECTOR_TOKENS_DIR", str(host.config.parent))
    done = host.run("tokens")
    assert done.returncode == 1
    assert "is the config's directory" in done.stderr
    assert sorted(entry.name for entry in host.config.parent.iterdir()) == ["collector.toml"]


def test_an_empty_directory_of_the_users_is_taken_over_and_it_is_said_that_its_mode_is_set(
    host: Host, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir(mode=0o755)
    monkeypatch.setenv("COLLECTOR_TOKENS_DIR", str(empty))
    done = host.run("tokens")
    assert done.returncode == 0, done.stderr
    assert f"using the empty directory {empty}; its mode is set to 0700" in done.stdout
    assert empty.stat().st_mode & 0o777 == 0o700
    assert (empty / "acme").read_text() == f"{ACME_TOKEN}\n"


def test_something_put_in_the_token_directory_later_is_refused_too(host: Host) -> None:
    assert host.run("tokens").returncode == 0
    (host.tokens / "widgets").write_text("not this command's")
    host.configure({"acme": "GITHUB_TOKEN_ACME"})
    done = host.run("tokens")
    assert done.returncode == 1
    assert "holds 1 thing(s) this command did not write" in done.stderr
    assert host.files() == [MANIFEST, "acme", "initech", "widgets"]  # initech's not removed


def test_an_owners_entry_that_is_a_directory_fails_for_that_owner_alone(host: Host) -> None:
    assert host.run("tokens").returncode == 0
    (host.tokens / "initech").unlink()
    (host.tokens / "initech").mkdir()
    host.hold({"GITHUB_TOKEN_ACME": ACME_TOKEN + "2", "GITHUB_TOKEN_INITECH": INITECH_TOKEN})
    done = host.run("tokens")
    assert done.returncode == 1
    assert "FAILED for initech: its file could not be written (" in done.stderr
    assert "Traceback" not in done.stderr
    assert "1 of 2 written" in done.stdout  # the summary line is still said
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}2\n"
    host.configure({"acme": "GITHUB_TOKEN_ACME"})  # and one no longer named cannot be removed
    done = host.run("tokens")
    assert done.returncode == 1
    assert "1 of 1 written" in done.stdout
    assert "FAILED to remove the token for initech (" in done.stderr
    assert "Traceback" not in done.stderr
    assert json.loads((host.tokens / MANIFEST).read_text()) == ["acme", "initech"]


def test_the_scripts_start_and_local_up_need_no_newer_python_than_the_host_tools() -> None:
    """`tomllib` (Python 3.11) is read where the config is, not when the script starts."""
    text = COLLECTOR_PY.read_text(encoding="utf-8")
    head, _, body = text.partition("\ndef ")
    assert "tomllib" not in head.split('"""', 2)[2]  # after the docstring: the imports
    assert "    import tomllib" in body
    assert "TOML_MINIMUM = (3, 11)" in head


def test_local_up_without_a_token_directory_starts_the_app_alone_and_says_the_collector_is_off(
    host: Host,
) -> None:
    done = host.run("up")
    assert done.returncode == 0, done.stderr
    assert f"collector: off (no token directory at {host.tokens})" in done.stdout
    assert "make collector-tokens" in done.stdout
    compose = ["compose", "--file", str(ROOT / "local" / "compose.yaml")]
    started, removed, removed_too = host.docker_calls()
    assert started["argv"] == [*compose, "up", "--build", "--detach", "--wait"]
    assert started["env"] == {"LOCAL_PORT": "9000"}  # nothing of a collector is handed over
    assert removed["argv"] == [
        *compose, "--profile", "collector", "rm", "--stop", "--force", "collector", "egress",
    ]  # fmt: skip
    assert removed_too["argv"] == [
        *compose, "--profile", "system", "rm", "--stop", "--force", "system", "system-egress",
    ]  # fmt: skip


@pytest.mark.parametrize("missing", ["tokens", "config"])
def test_local_up_with_an_empty_token_directory_or_no_config_says_which(
    missing: str, host: Host
) -> None:
    assert host.run("tokens").returncode == 0
    if missing == "tokens":
        for entry in host.tokens.iterdir():
            if entry.name != MANIFEST:
                entry.unlink()
        (host.tokens / ".acme.partial").write_text("left by a write that was cut short")
        said = f"collector: off (no token in {host.tokens})"
    else:
        host.config.unlink()
        said = f"collector: off (no config file at {host.config})"
    done = host.run("up")
    assert done.returncode == 0
    assert said in done.stdout
    argv = host.docker_calls()[0]["argv"]
    assert isinstance(argv, list)
    assert "--profile" not in argv


def test_local_up_refuses_a_config_that_is_a_link_into_another_directory(
    host: Host, tmp_path: Path
) -> None:
    """The service mounts the config's directory whole: a link would mount its target's."""
    assert host.run("tokens").returncode == 0
    elsewhere = tmp_path / "checkout"
    elsewhere.mkdir()
    (elsewhere / "private-notes").write_text("not the collector's to read")
    host.config.rename(elsewhere / "collector.toml")
    host.config.symlink_to(elsewhere / "collector.toml")
    done = host.run("up")
    assert done.returncode == 0
    assert f"collector: off (the config file {host.config} is a link into another directory" in (
        done.stdout
    )
    argv = host.docker_calls()[0]["argv"]
    assert isinstance(argv, list)
    assert "--profile" not in argv
    assert str(elsewhere) not in json.dumps(host.docker_calls())


def test_local_up_with_tokens_starts_the_collector_over_the_hosts_own_directories(
    host: Host,
) -> None:
    assert host.run("tokens").returncode == 0
    done = host.run("up")
    assert done.returncode == 0, done.stderr
    assert "collector: on" in done.stdout
    started = host.docker_calls()[0]
    assert started["argv"] == [
        "compose", "--file", str(ROOT / "local" / "compose.yaml"),
        "--profile", "collector", "up", "--build", "--detach", "--wait",
    ]  # fmt: skip
    assert started["env"] == {
        "COLLECTOR_CONFIG_DIR": str(host.config.parent.resolve()),
        "COLLECTOR_CONFIG_NAME": "collector.toml",
        "COLLECTOR_TOKENS_DIR": str(host.tokens.resolve()),
        "COLLECTOR_UID": str(os.getuid()),
        "COLLECTOR_GID": str(os.getgid()),
        "LOCAL_PORT": "9000",
    }
    said = done.stdout + done.stderr + json.dumps(host.docker_calls())
    assert ACME_TOKEN not in said  # paths are handed to Compose, never a token


def test_the_collector_script_takes_two_commands_and_no_other(host: Host) -> None:
    done = host.run("down")
    assert done.returncode == 2
    assert "usage: collector.py tokens | up" in done.stderr


def compose_file(name: str) -> dict[str, object]:
    document: object = yaml.safe_load((ROOT / "local" / name).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def service(document: dict[str, object], name: str) -> dict[str, object]:
    services = document["services"]
    assert isinstance(services, dict)
    found: object = services[name]
    assert isinstance(found, dict)
    return found


COLLECTOR_ENVIRONMENT = {
    "APP_MISSION_CONTROL_COLLECTOR_CONFIG",
    "APP_MISSION_CONTROL_COLLECTOR_APP_URL",
    "APP_MISSION_CONTROL_COLLECTOR_APP_VIA",
    "APP_MISSION_CONTROL_COLLECTOR_GITHUB_TOKENS_DIR",
    "APP_MISSION_CONTROL_COLLECTOR_GITHUB_PROXY",
}
"""Every variable the collector service is given: paths and addresses, never a credential."""


def test_the_compose_file_gives_the_tokens_to_the_collector_alone() -> None:
    """The file, parsed: what the end-to-end test checks on the running containers (D20)."""
    local_run = compose_file("compose.yaml")
    app = service(local_run, "app")
    assert app["volumes"] == ["snapshots:/data/snapshots"]  # its one mount, whatever the syntax
    assert app["environment"] == {
        "APP_MISSION_CONTROL_ALLOWED_HOSTS": (
            '["127.0.0.1:${LOCAL_PORT:?set by make local-up}", "localhost:${LOCAL_PORT}"]'
        )
    }
    assert app["networks"] == ["default", "collect", "system"]
    assert app["ports"] == ["127.0.0.1:${LOCAL_PORT}:8000"]
    assert "env_file" not in app
    assert "secrets" not in app

    collector = service(local_run, "collector")
    environment = collector["environment"]
    assert isinstance(environment, dict)
    assert set(environment) == COLLECTOR_ENVIRONMENT
    assert environment["APP_MISSION_CONTROL_COLLECTOR_GITHUB_TOKENS_DIR"] == "/run/github-tokens"
    assert collector["volumes"] == [
        {
            "type": "bind",
            "source": "${COLLECTOR_CONFIG_DIR:-/nonexistent/collector-config}",
            "target": "/config",
            "read_only": True,
            "bind": {"create_host_path": False},
        },
        {
            "type": "bind",
            "source": "${COLLECTOR_TOKENS_DIR:-/nonexistent/collector-tokens}",
            "target": "/run/github-tokens",
            "read_only": True,
            "bind": {"create_host_path": False},
        },
    ]
    assert collector["networks"] == ["collect"]  # the internal network, and no other
    assert collector["read_only"] is True
    assert collector["profiles"] == ["collector"]

    egress = service(local_run, "egress")
    assert egress["networks"] == ["default", "collect"]
    command = egress["command"]
    assert isinstance(command, list)
    assert command[-2:] == ["--allow", "api.github.com:443"]  # the one target
    for name, given in (("collector", collector), ("egress", egress)):
        assert "ports" not in given, name
        assert "env_file" not in given, name
        assert "secrets" not in given, name
    assert "environment" not in egress
    assert "volumes" not in egress
    assert local_run["networks"] == {
        "collect": {"internal": True},
        "system": {"internal": True},
        "system-out": {"internal": True},
        "system-host": None,
    }
    assert (ROOT / "local" / "compose.yaml").read_text(encoding="utf-8").count(
        "api.github.com"
    ) == 1


def test_the_compose_file_gives_the_ssh_key_and_the_way_to_the_mac_to_one_service_each() -> None:
    """D21: the key is the system service's alone, the route its egress service's alone, and the
    two meet on a network that neither the app nor the GitHub collector is on."""
    local_run = compose_file("compose.yaml")
    services = local_run["services"]
    assert isinstance(services, dict)
    system, egress = service(local_run, "system"), service(local_run, "system-egress")
    assert [name for name, given in services.items() if "SYSTEM_SSH_DIR" in json.dumps(given)] == [
        "system"
    ]
    on: dict[str, list[str]] = {}
    for name, given in services.items():
        for network in given.get("networks", []):
            on.setdefault(network, []).append(name)
    assert on["system-out"] == ["system", "system-egress"]
    assert on["system-host"] == ["system-egress"]
    assert on["system"] == ["app", "system"]
    assert system["networks"] == ["system", "system-out"]  # both internal: no route of its own
    allowed, collects, mounts = egress["command"], system["command"], system["volumes"]
    assert isinstance(allowed, list)
    assert isinstance(collects, list)
    assert isinstance(mounts, list)
    assert allowed[-2:] == ["--allow", "host.docker.internal:22"]  # the one target
    assert collects[-3:] == ["--watch", "--source", "system"]
    for mount in mounts:
        assert (mount["read_only"], mount["bind"]) == (True, {"create_host_path": False})
    assert [mount["target"] for mount in mounts] == ["/config", "/run/system-ssh"]
    assert "volumes" not in egress
    assert "environment" not in egress
    for given in (system, egress):
        assert given["profiles"] == ["system"]
        assert given["read_only"] is True
        assert given["cap_drop"] == ["ALL"]
        assert given["security_opt"] == ["no-new-privileges:true"]
        assert not {"ports", "env_file", "secrets", "privileged"} & set(given)


@pytest.fixture
def ssh_dir(host: Host) -> Path:
    """A host set up for the system service: its SSH directory, and a [system] section."""
    directory = host.tokens.parent / "system-ssh"
    directory.mkdir(mode=0o700, parents=True)
    (directory / "id_ed25519").write_text("an invented key")
    (directory / "id_ed25519").chmod(0o600)
    (directory / "known_hosts").write_text("host.docker.internal ssh-ed25519 AAAA")
    host.config.write_text('[system]\nuser = "example"\n')
    return directory


def test_local_up_with_an_ssh_directory_starts_the_system_service_and_not_the_collector(
    host: Host, ssh_dir: Path
) -> None:
    done = host.run("up")
    assert done.returncode == 0, done.stderr
    assert "system: on, measuring this Mac over SSH" in done.stdout
    assert "collector: off (no token directory" in done.stdout
    started, removed = host.docker_calls()
    assert started["argv"] == [
        "compose", "--file", str(ROOT / "local" / "compose.yaml"),
        "--profile", "system", "up", "--build", "--detach", "--wait",
    ]  # fmt: skip
    assert started["env"] == {
        "COLLECTOR_CONFIG_DIR": str(host.config.parent.resolve()),
        "COLLECTOR_CONFIG_NAME": "collector.toml",
        "SYSTEM_SSH_DIR": str(ssh_dir.resolve()),
        "LOCAL_PORT": "9000",
    }
    assert isinstance(removed["argv"], list)
    assert removed["argv"][-2:] == ["collector", "egress"]
    assert "an invented key" not in done.stdout + done.stderr + json.dumps(host.docker_calls())


@pytest.mark.parametrize(
    ("lacks", "said"),
    [
        ("directory", "no SSH directory at"),
        ("key", "no id_ed25519 in"),
        ("known_hosts", "no known_hosts in"),
        ("mode", "can be read by others: chmod 600 it"),
        ("section", "no [system] section in"),
        ("config", "no config file at"),
    ],
)
def test_local_up_says_why_the_system_service_is_off(
    lacks: str, said: str, host: Host, ssh_dir: Path
) -> None:
    if lacks == "directory":
        shutil.rmtree(ssh_dir)
    elif lacks == "key":
        (ssh_dir / "id_ed25519").unlink()
    elif lacks == "known_hosts":
        (ssh_dir / "known_hosts").unlink()
    elif lacks == "mode":
        (ssh_dir / "id_ed25519").chmod(0o644)
    elif lacks == "section":
        host.config.write_text("# [system]\n[sessions]\n")
    else:
        host.config.unlink()
    done = host.run("up")
    assert done.returncode == 0, done.stderr
    assert "system: off (" in done.stdout
    assert said in done.stdout
    assert "--profile" not in json.dumps(host.docker_calls()[0]["argv"])


KEY = "ssh-ed25519 " + base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + b"k" * 32).decode()


type Authorize = Callable[[str], subprocess.CompletedProcess[str]]


@pytest.fixture
def authorize(monkeypatch: pytest.MonkeyPatch) -> Authorize:
    """`make system-authorized-key`, with a public key exported."""

    def run(key: str) -> subprocess.CompletedProcess[str]:
        monkeypatch.setenv("PUBLIC_KEY", key)
        return _authorize()

    return run


def _authorize() -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] the make on PATH, fixed arguments
        [MAKE, "--file", "project.mk", "--no-print-directory", "system-authorized-key"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_the_authorized_key_line_is_the_forced_command_for_the_shipped_probe(
    authorize: Authorize,
) -> None:
    done = authorize(f"{KEY} mission-control@example")
    assert done.returncode == 0, done.stderr
    digest = hashlib.sha256(local_script("system").PROBE.read_bytes()).hexdigest()
    assert done.stdout == (
        'restrict,command="/usr/bin/python3 -I -c \\"import sys,hashlib;'
        "b=sys.stdin.buffer.read(262144);"
        f"sys.exit('refused') if hashlib.sha256(b).hexdigest()!='{digest}' "
        f"else exec(compile(b,'probe','exec'))\\\"\" {KEY} mission-control@example\n"
    )


@pytest.mark.parametrize(
    "key",
    [
        "",
        "b3BlbnNzaC1rZXktdjEAAAAA an invented private half",
        "ssh-rsa AAAA name",
        "ssh-ed25519 AAAA name",
        "ssh-ed25519 $(echo no) name",
        f"{KEY} name\n{KEY} another",
        f'command="sh" {KEY}',
    ],
)
def test_what_is_not_one_ed25519_public_key_is_refused_and_not_repeated(
    key: str, authorize: Authorize
) -> None:
    done = authorize(key)
    assert done.returncode != 0
    assert done.stdout == ""
    assert "PUBLIC_KEY" in done.stderr
    assert "b3BlbnNz" not in done.stderr


def test_a_comment_that_could_say_more_than_a_name_is_left_out(authorize: Authorize) -> None:
    assert authorize(f'{KEY} a"b').stdout.endswith(f" {KEY}\n")


def test_the_end_to_end_overlay_changes_only_where_the_collectors_github_is() -> None:
    """The overlay's own text (its `!reset` tag is Compose's, not YAML's): what it sets."""
    overlay = (ROOT / "local" / "compose.e2e.yaml").read_text(encoding="utf-8")
    collector = overlay.split("\n  collector:\n", maxsplit=1)[1].split("\n  egress:\n")[0]
    assert collector == (
        '    restart: "no"\n'
        "    environment:\n"
        "      APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_URL: http://github-fake:8080\n"
        '      APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_PLAIN_HTTP_FOR_TESTS: "true"\n'
        "      APP_MISSION_CONTROL_COLLECTOR_GITHUB_PROXY: !reset null"
    )
    in_the_test = (COLLECTOR_ENVIRONMENT - {"APP_MISSION_CONTROL_COLLECTOR_GITHUB_PROXY"}) | {
        "APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_URL",
        "APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_PLAIN_HTTP_FOR_TESTS",
    }
    assert in_the_test == e2e().COLLECTOR_ENVIRONMENT
