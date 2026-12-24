"""The host's side of the local run's collector service (design D20): `make collector-tokens` and
the part of `make local-up` that decides whether the service runs. Standard library only.

    python3 local/collector.py tokens   # make collector-tokens
    python3 local/collector.py up       # make local-up, after the web app is built

`tokens` reads each owner's read-only GitHub token from the password manager and writes it to
the token directory, which the collector service mounts read-only. Which token is whose, and
where each is kept, comes from the host's own collector config (`[github.tokens]`: an owner and
the reference `op read` takes), never from this repo. A token goes from `op`'s output into its
file and nowhere else: it is not printed, logged or put in an error, and neither is anything
`op` wrote.

`up` starts the local run. With a token directory that holds a token, and a config file, the
`collector` profile is on and the collector service starts beside the app; with either missing
the app starts alone, any collector left from an earlier start is removed, and the line printed
says the collector is off and why.

Where things are, each named by a variable so a test or a second run can use its own:

- the config: APP_MISSION_CONTROL_COLLECTOR_CONFIG, else ~/.config/app-mission-control/collector.toml
  (the collector's own rule);
- the token directory: COLLECTOR_TOKENS_DIR, else
  ${XDG_STATE_HOME:-~/.local/state}/app-mission-control/github-tokens.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "local" / "compose.yaml"
SERVICES = ("collector", "egress")
OWNER = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
OWNER_FILE = re.compile(r"[a-z0-9_-][a-z0-9_.-]{0,99}")
REFERENCE = re.compile(r"op://[^\s\x00-\x1f\x7f]{1,500}")
# What a token may be: one line of printable ASCII with no space (the collector's own rule,
# `github_tokens.py`). What `op` hands back is held to it before it is written.
TOKEN = re.compile(r"[\x21-\x7e]{1,4096}")
OP_TIMEOUT_S = 120


def config_file() -> Path:
    """The host's collector config: the same file `make collect` reads."""
    named = os.environ.get("APP_MISSION_CONTROL_COLLECTOR_CONFIG")
    if named:
        return Path(named).expanduser()
    return Path.home() / ".config" / "app-mission-control" / "collector.toml"


def tokens_dir() -> Path:
    """The token directory: outside the repo, under the user's state home."""
    named = os.environ.get("COLLECTOR_TOKENS_DIR")
    if named:
        return Path(named).expanduser()
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "app-mission-control" / "github-tokens"


def references(file: Path) -> dict[str, str]:
    """Each owner's reference from the config's `[github.tokens]`, by owner in lower case.

    Ends the command, in words that name the file and never a value, when the file cannot be
    read or the table is not owners and `op://` references.
    """
    try:
        document = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"collector-tokens: no config file at {file}") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise SystemExit(f"collector-tokens: {file} cannot be read as TOML") from None
    github = document.get("github")
    table = github.get("tokens") if isinstance(github, dict) else None
    if not isinstance(table, dict) or not table:
        raise SystemExit(
            f"collector-tokens: {file} names no token: add a [github.tokens] table, one "
            'line per owner, as in docs/collector.example.toml (owner = "op://<vault>/<item>/password")'
        )
    found: dict[str, str] = {}
    for owner, reference in table.items():
        if not OWNER.fullmatch(owner) or not isinstance(reference, str):
            raise SystemExit(
                f"collector-tokens: [github.tokens] of {file}: every key is an owner and "
                "every value a reference in quotes"
            )
        if not REFERENCE.fullmatch(reference):
            raise SystemExit(
                f"collector-tokens: [github.tokens] of {file}: the value for {owner} is "
                "not an op:// reference (a token itself never goes in this file)"
            )
        if reference.removeprefix("op://").count("/") not in (2, 3):
            raise SystemExit(
                f"collector-tokens: [github.tokens] of {file}: the reference for {owner} "
                "is not one `op read` takes: after op:// it is vault/item/field, or "
                "vault/item/section/field. A vault or item whose name holds a `/` is named "
                "by its id (`op item get <name> --format json` shows it)"
            )
        found[owner.lower()] = reference
    return found


def read_token(reference: str) -> str | None:
    """What `op read` answers for `reference`, if it is a token; None otherwise.

    Nothing `op` writes is shown: its output is the secret, and its errors can name the vault.
    It gets no terminal to ask on, so it either answers (the desktop app may ask for a
    fingerprint in a window of its own) or fails.
    """
    try:
        done = subprocess.run(
            ["op", "read", "--no-newline", reference],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=OP_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    try:
        token = done.stdout.decode("ascii").strip()
    except UnicodeDecodeError:
        return None
    return token if TOKEN.fullmatch(token) else None


def write_token(directory: Path, owner: str, token: str) -> None:
    """Put `token` in `owner`'s file, 0600, by a rename: a reader sees the old or the new, whole."""
    partial = directory / f".{owner}.partial"
    partial.unlink(missing_ok=True)
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as file:
            file.write(token + "\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(partial, directory / owner)
    finally:
        partial.unlink(missing_ok=True)


def tokens() -> int:
    """`make collector-tokens`: every owner's token, from the password manager to its file."""
    file = config_file()
    wanted = references(file)
    directory = tokens_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    failed = 0
    for owner, reference in sorted(wanted.items()):
        token = read_token(reference)
        if token is None:
            failed += 1
            print(
                f"collector-tokens: FAILED for {owner}: `op read` gave no token (is `op` "
                "installed and signed in, and is the reference in the config one `op read` "
                "takes? A vault or item whose name holds a `/` is named by its id); "
                "its file is left as it was",
                file=sys.stderr,
            )
            continue
        write_token(directory, owner, token)
        print(f"collector-tokens: wrote the token for {owner}")
    for entry in sorted(directory.iterdir()):
        if OWNER_FILE.fullmatch(entry.name) and entry.name not in wanted:
            entry.unlink()
            print(
                f"collector-tokens: removed the token for {entry.name}: the config no longer names it"
            )
    print(
        f"collector-tokens: {len(wanted) - failed} of {len(wanted)} written to {directory}; "
        "a running collector reads them at its next cycle, and `make local-up` starts one"
    )
    return 1 if failed else 0


def collector_off() -> str | None:
    """Why the collector service does not start, or None when it does."""
    directory = tokens_dir()
    if not directory.is_dir():
        return f"no token directory at {directory}"
    if not any(OWNER_FILE.fullmatch(entry.name) for entry in directory.iterdir()):
        return f"no token in {directory}"
    if not config_file().is_file():
        return f"no config file at {config_file()}"
    return None


def compose(*args: str, environment: dict[str, str]) -> int:
    return subprocess.run(
        ["docker", "compose", "--file", str(COMPOSE_FILE), *args],
        env=environment,
        check=False,
    ).returncode


def up() -> int:
    """`make local-up`: the app, and the collector service when the host has what it needs."""
    off = collector_off()
    environment = dict(os.environ)
    if off is not None:
        code = compose("up", "--build", "--detach", "--wait", environment=environment)
        if code == 0:
            # One left by an earlier start, when there was a token directory: it goes.
            code = compose(
                "--profile",
                "collector",
                "rm",
                "--stop",
                "--force",
                *SERVICES,
                environment=environment,
            )
        print(
            f"collector: off ({off}). `make collector-tokens` writes the tokens, then "
            "`make local-up` again starts it; until then send data with `make collect`"
        )
        return code
    file = config_file().resolve()
    environment |= {
        "COLLECTOR_CONFIG_DIR": str(file.parent),
        "COLLECTOR_CONFIG_NAME": file.name,
        "COLLECTOR_TOKENS_DIR": str(tokens_dir().resolve()),
        "COLLECTOR_UID": str(os.getuid()),
        "COLLECTOR_GID": str(os.getgid()),
    }
    code = compose(
        "--profile",
        "collector",
        "up",
        "--build",
        "--detach",
        "--wait",
        environment=environment,
    )
    project = environment.get("LOCAL_PROJECT") or "app-mission-control-local"
    if code == 0:
        print(
            f"collector: on, reading GitHub on the interval of {file}; "
            f"its log: docker compose --project-name {project} logs collector"
        )
    else:
        print(
            "collector: the local run did not start whole; see "
            f"docker compose --project-name {project} logs"
        )
    return code


def main(argv: list[str]) -> int:
    if argv == ["tokens"]:
        return tokens()
    if argv == ["up"]:
        return up()
    print("usage: collector.py tokens | up", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
