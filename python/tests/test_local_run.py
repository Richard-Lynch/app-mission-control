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
    assert done.stdout == (
        'LOCAL_PORT="9000" docker compose --file local/compose.yaml --profile collector down\n'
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
"""Invented tokens, in a fine-grained one's shape; the references below are invented too."""
ACME_REF = "op://Example-Vault/acme-read-only/password"
INITECH_REF = "op://Example-Vault/initech-read-only/password"
FAKE_OP = """#!{python}
import json, pathlib, sys
held = json.loads(pathlib.Path({held!r}).read_text())
if sys.argv[1:3] != ["read", "--no-newline"] or sys.argv[3] not in held:
    sys.exit("[ERROR] 2026/01/01 could not read secret " + sys.argv[-1] + " in vault Example-Vault")
sys.stdout.write(held[sys.argv[3]])
"""
FAKE_DOCKER = """#!{python}
import json, os, pathlib, sys
handed = {{n: v for n, v in os.environ.items() if n.startswith(("COLLECTOR_", "LOCAL_"))}}
with pathlib.Path({calls!r}).open("a") as calls:
    calls.write(json.dumps({{"argv": sys.argv[1:], "env": handed}}) + "\\n")
"""


class Host:
    """A host of the test's making: a config, a fake `op` and a fake `docker` on its PATH."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.config = tmp_path / "config" / "collector.toml"
        self.tokens = tmp_path / "state" / "app-mission-control" / "github-tokens"
        self.held = tmp_path / "op.json"
        self.calls = tmp_path / "docker.jsonl"
        tools = tmp_path / "bin"
        tools.mkdir()
        self.config.parent.mkdir()
        for name, text in (
            ("op", FAKE_OP.format(python=sys.executable, held=str(self.held))),
            ("docker", FAKE_DOCKER.format(python=sys.executable, calls=str(self.calls))),
        ):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
        monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_CONFIG", str(self.config))
        monkeypatch.setenv("LOCAL_PORT", "9000")
        for name in ("COLLECTOR_TOKENS_DIR", "LOCAL_PROJECT"):
            monkeypatch.delenv(name, raising=False)
        self.configure({"acme": ACME_REF, "Initech": INITECH_REF})
        self.hold({ACME_REF: ACME_TOKEN, INITECH_REF: INITECH_TOKEN})

    def configure(self, tokens: dict[str, str]) -> None:
        lines = [f'{json.dumps(owner)} = "{reference}"' for owner, reference in tokens.items()]
        self.config.write_text("[github]\n[github.tokens]\n" + "\n".join(lines) + "\n")

    def hold(self, held: dict[str, str]) -> None:
        self.held.write_text(json.dumps(held))

    def run(self, command: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] this interpreter and the repo's own script, fixed arguments
            [sys.executable, str(COLLECTOR_PY), command],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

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
    assert sorted(entry.name for entry in host.tokens.iterdir()) == ["acme", "initech"]
    assert host.tokens.stat().st_mode & 0o777 == 0o700
    assert {entry.stat().st_mode & 0o777 for entry in host.tokens.iterdir()} == {0o600}
    assert "2 of 2 written" in done.stdout
    said = done.stdout + done.stderr
    assert ACME_TOKEN not in said
    assert INITECH_TOKEN not in said
    assert "Example-Vault" not in said  # nor where a token is kept


def test_collector_tokens_replaces_a_token_by_a_rename_and_drops_an_owner_no_longer_named(
    host: Host,
) -> None:
    assert host.run("tokens").returncode == 0
    before = (host.tokens / "acme").stat().st_ino
    host.hold({ACME_REF: ACME_TOKEN + "2"})
    host.configure({"acme": ACME_REF})
    done = host.run("tokens")
    assert done.returncode == 0, done.stderr
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}2\n"
    assert (host.tokens / "acme").stat().st_ino != before  # a new file renamed over the old
    assert [entry.name for entry in host.tokens.iterdir()] == ["acme"]
    assert "removed the token for initech" in done.stdout


def test_a_token_op_cannot_read_fails_in_fixed_words_and_leaves_the_file_as_it_was(
    host: Host,
) -> None:
    assert host.run("tokens").returncode == 0
    host.hold({ACME_REF: ACME_TOKEN + "2"})  # initech's is no longer readable
    done = host.run("tokens")
    assert done.returncode == 1
    assert "FAILED for initech: `op read` gave no token" in done.stderr
    assert "could not read secret" not in done.stdout + done.stderr  # nothing `op` wrote
    assert "Example-Vault" not in done.stdout + done.stderr
    assert (host.tokens / "initech").read_text() == f"{INITECH_TOKEN}\n"
    assert (host.tokens / "acme").read_text() == f"{ACME_TOKEN}2\n"
    assert "1 of 2 written" in done.stdout


@pytest.mark.parametrize("answer", ["", "two words", "line one\nline two", "\u00e9t\u00e9"])
def test_what_op_answers_is_written_only_if_it_is_a_token(answer: str, host: Host) -> None:
    host.hold({ACME_REF: answer, INITECH_REF: INITECH_TOKEN})
    done = host.run("tokens")
    assert done.returncode == 1
    assert not (host.tokens / "acme").exists()
    assert not list(host.tokens.glob(".*"))  # and nothing half-written is left
    if answer:
        assert answer not in done.stdout + done.stderr


def test_collector_tokens_without_op_fails_for_every_owner(
    host: Host, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "bin" / "op").unlink()
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    done = host.run("tokens")
    assert done.returncode == 1
    assert "0 of 2 written" in done.stdout


@pytest.mark.parametrize(
    ("config", "said"),
    [
        (None, "no config file at"),
        ("not toml [", "cannot be read as TOML"),
        ("[github]\n", "names no token: add a [github.tokens] table"),
        ("[github.tokens]\n", "names no token: add a [github.tokens] table"),
        (f'[github.tokens]\nacme = "{ACME_TOKEN}"\n', "is not an op:// reference"),
        ("[github.tokens]\nacme = 5\n", "every value a reference in quotes"),
        (
            '[github.tokens]\nacme = "op://Example-Vault/folder/of/acme-read-only/password"\n',
            "is not one `op read` takes: after op:// it is vault/item/field",
        ),
        ('[github.tokens]\nacme = "op://Example-Vault/acme-read-only"\n', "is not one `op read`"),
        (f'[github.tokens]\n"a/b" = "{ACME_REF}"\n', "every key is an owner"),
    ],
)
def test_a_config_that_names_no_usable_reference_stops_before_op_is_run(
    config: str | None, said: str, host: Host
) -> None:
    if config is None:
        host.config.unlink()
    else:
        host.config.write_text(config)
    done = host.run("tokens")
    assert done.returncode == 1
    assert said in done.stderr
    assert ACME_TOKEN not in done.stderr  # a token pasted into the config is not repeated
    assert not host.tokens.exists()


def test_local_up_without_a_token_directory_starts_the_app_alone_and_says_the_collector_is_off(
    host: Host,
) -> None:
    done = host.run("up")
    assert done.returncode == 0, done.stderr
    assert f"collector: off (no token directory at {host.tokens})" in done.stdout
    assert "make collector-tokens" in done.stdout
    compose = ["compose", "--file", str(ROOT / "local" / "compose.yaml")]
    started, removed = host.docker_calls()
    assert started["argv"] == [*compose, "up", "--build", "--detach", "--wait"]
    assert started["env"] == {"LOCAL_PORT": "9000"}  # nothing of a collector is handed over
    assert removed["argv"] == [
        *compose, "--profile", "collector", "rm", "--stop", "--force", "collector", "egress",
    ]  # fmt: skip


@pytest.mark.parametrize("missing", ["tokens", "config"])
def test_local_up_with_an_empty_token_directory_or_no_config_says_which(
    missing: str, host: Host
) -> None:
    assert host.run("tokens").returncode == 0
    if missing == "tokens":
        for entry in host.tokens.iterdir():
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


def test_local_up_with_tokens_starts_the_collector_over_the_hosts_own_directories(
    host: Host,
) -> None:
    assert host.run("tokens").returncode == 0
    done = host.run("up")
    assert done.returncode == 0, done.stderr
    assert "collector: on" in done.stdout
    (started,) = host.docker_calls()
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


def test_the_compose_file_gives_the_tokens_to_the_collector_alone() -> None:
    """Read as text: what the end-to-end test checks on the running containers (D20)."""
    local_run = (ROOT / "local" / "compose.yaml").read_text(encoding="utf-8")
    app, rest = local_run.split("\n  collector:\n", maxsplit=1)
    collector, rest = rest.split("\n  egress:\n", maxsplit=1)
    egress, _ = rest.split("\n  api:\n", maxsplit=1)
    assert "github-tokens" not in app.split("services:", maxsplit=1)[1]
    assert "type: bind" not in app
    assert "type: bind" not in egress
    assert collector.count("read_only: true") == 3  # both mounts, and the root file system
    assert collector.count("create_host_path: false") == 2
    assert "ports:" not in collector
    assert "ports:" not in egress
    assert "      - collect\n    depends_on" in collector  # the internal network, and no other
    assert "  collect:\n    internal: true\n" in local_run
    assert "      - api.github.com:443\n" in egress
    assert local_run.count("api.github.com") == 1  # the allowlist's one entry
