"""The host's side of the local run's collector service (design D20): `make collector-tokens` and
the part of `make local-up` that decides whether the service runs. Standard library only.

    python3 local/collector.py tokens   # make collector-tokens
    python3 local/collector.py up       # make local-up, after the web app is built

`tokens` takes each owner's read-only GitHub token from a 1Password Environment and writes it to
the token directory, which the collector service mounts read-only. Which Environment, and which
of its variables is whose, comes from the host's own collector config (`[github.tokens]`), never
from this repo. It runs `op run --environment <id> -- python3 local/collector.py write`: the
tokens exist as environment variables of that one writer process, which puts each in its file
and prints the owners it wrote. A token is never printed, logged, put in an error or on a
command line, and nothing `op` itself writes is shown.

`up` starts the local run. With a token directory that holds a token, and a config file, the
`collector` profile is on and the collector service starts beside the app; with either missing
the app starts alone, any collector left from an earlier start is removed, and the line printed
says the collector is off and why. The `system` service (design D21) is decided the same way,
by itself: local/system.py says what it needs.

Where things are, each named by a variable so a test or a second run can use its own:

- the config: APP_MISSION_CONTROL_COLLECTOR_CONFIG, else ~/.config/app-mission-control/collector.toml
  (the collector's own rule);
- the token directory: COLLECTOR_TOKENS_DIR, else
  ${XDG_STATE_HOME:-~/.local/state}/app-mission-control/github-tokens.

The token directory is this command's own. It holds a list of the files the command wrote
(`MANIFEST`), removes a file only if that list names it, and refuses a directory that holds
anything else, or that is the config's directory.

`up` needs the Python the rest of the host tooling needs (3.10); `tokens` needs 3.11, for the
standard library's TOML reader, and says so in plain words on an older one.
"""

import json
import os
import re
import subprocess
import sys
from collections.abc import Collection
from pathlib import Path

import system

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "local" / "compose.yaml"
# Each optional part of the local run: its Compose profile, and that profile's services.
PROFILES = {
    "collector": ("collector", "egress"),
    "system": ("system", "system-egress"),
}
OWNER = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
OWNER_FILE = re.compile(r"[a-z0-9_-][a-z0-9_.-]{0,99}")
VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A 1Password Environment's id, as `op` prints it, and a name one can be given.
ENVIRONMENT_ID = re.compile(r"[A-Za-z0-9]{10,64}")
ENVIRONMENT_NAME = re.compile(r"[^\x00-\x1f\x7f]{1,200}")
# What a token may be: one line of printable ASCII with no space (the collector's own rule,
# `github_tokens.py`). What `op` hands over is held to it before it is written.
TOKEN = re.compile(r"[\x21-\x7e]{1,4096}")
# How GitHub's tokens start: a variable is never named so, and a name is printed.
TOKEN_PREFIXES = ("github_pat_", "ghp_", "gho_", "ghu_", "ghs_", "ghr_")
OP_TIMEOUT_S = 120
# `op run --environment` came with this version of the 1Password command line.
OP_MINIMUM = (2, 41, 0)
TOML_MINIMUM = (3, 11)
# The list of the owners whose files `tokens` wrote, in the token directory. Its name starts
# with a dot, so the collector never reads it as an owner's file.
MANIFEST = ".written-by-collector-tokens"
WHERE = "docs/collector.example.toml shows the table"


def config_file() -> Path:
    """The host's collector config: the same file `make collect` reads."""
    named = os.environ.get("APP_MISSION_CONTROL_COLLECTOR_CONFIG")
    if named:
        return Path(named).expanduser().absolute()
    return Path.home() / ".config" / "app-mission-control" / "collector.toml"


def tokens_dir() -> Path:
    """The token directory: outside the repo, under the user's state home."""
    named = os.environ.get("COLLECTOR_TOKENS_DIR")
    if named:
        return Path(named).expanduser().absolute()
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "app-mission-control" / "github-tokens"


def stop(why: str) -> SystemExit:
    return SystemExit(f"collector-tokens: {why}")


def plan(file: Path) -> tuple[dict[str, str], dict[str, str]]:
    """The config's `[github.tokens]`: which Environment, and each owner's variable in it.

    Returns the Environment as `{"id": ...}` or `{"name": ...}`, and the variable names by
    owner in lower case. Ends the command, in words that name the file, when the file cannot
    be read or the table is not what `docs/collector.example.toml` shows.
    """
    if sys.version_info < TOML_MINIMUM:
        raise stop(
            f"this needs Python {TOML_MINIMUM[0]}.{TOML_MINIMUM[1]} or later to read the "
            f"config, and `python3` here is {sys.version_info[0]}.{sys.version_info[1]}"
        )
    import tomllib  # here, not at the top: `up` runs on the older Python the host tools allow

    try:
        document = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise stop(f"no config file at {file}") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise stop(f"{file} cannot be read as TOML") from None
    github = document.get("github")
    table = github.get("tokens") if isinstance(github, dict) else None
    if not isinstance(table, dict) or not table:
        raise stop(f"{file} names no token: add a [github.tokens] table ({WHERE})")
    here = f"[github.tokens] of {file}"
    if set(table) - {"environment_id", "environment_name", "variables"}:
        raise stop(
            f"{here}: its keys are environment_id or environment_name, and variables ({WHERE})"
        )
    by_id, by_name = table.get("environment_id"), table.get("environment_name")
    if (by_id is None) == (by_name is None):
        raise stop(
            f"{here}: name the Environment once, by environment_id or by environment_name"
        )
    if by_id is not None:
        if not isinstance(by_id, str) or not ENVIRONMENT_ID.fullmatch(by_id):
            raise stop(f"{here}: environment_id is not an Environment's id")
        environment = {"id": by_id}
    else:
        if not isinstance(by_name, str) or not ENVIRONMENT_NAME.fullmatch(by_name):
            raise stop(f"{here}: environment_name is not a name")
        environment = {"name": by_name}
    variables = table.get("variables")
    if not isinstance(variables, dict) or not variables:
        raise stop(f"{here}: [github.tokens.variables] names no owner ({WHERE})")
    found: dict[str, str] = {}
    for owner, variable in variables.items():
        if not OWNER.fullmatch(owner):
            raise stop(f"{here}: every key of variables is an owner")
        if not isinstance(variable, str) or not VARIABLE.fullmatch(variable):
            raise stop(
                f"{here}: the value for {owner} is not a variable's name (letters, digits "
                "and _, not starting with a digit; a token itself never goes in this file)"
            )
        if variable.lower().startswith(TOKEN_PREFIXES):
            raise stop(
                f"{here}: the value for {owner} looks like a token itself, not the name of "
                "a variable: a token never goes in this file. If that one is real, revoke it"
            )
        if owner.lower() in found:
            raise stop(f"{here}: {owner.lower()} is named twice, in two cases")
        found[owner.lower()] = variable
    return environment, found


def op(
    *args: str, without: Collection[str] = ()
) -> subprocess.CompletedProcess[bytes] | None:
    """Run `op` with no terminal to ask on; None when it cannot be run or does not end.

    `without` names variables of this process's own environment that `op` is not given.

    Its output is captured, never shown as it is: it can name a vault, and under `op run` it
    carries whatever the command inside wrote.
    """
    try:
        return subprocess.run(
            ["op", *args],
            env={
                name: value for name, value in os.environ.items() if name not in without
            },
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=OP_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def check_op() -> None:
    """End the command, in plain words, unless `op` is there and new enough."""
    wanted = ".".join(str(part) for part in OP_MINIMUM)
    done = op("--version")
    if done is None or done.returncode != 0:
        raise stop(
            "the 1Password command line (`op`) is not on PATH or did not answer; "
            f"it is needed at {wanted} or later"
        )
    said = re.fullmatch(rb"\s*(\d+)\.(\d+)\.(\d+)\S*\s*", done.stdout)
    if said is None or tuple(int(part) for part in said.groups()) < OP_MINIMUM:
        raise stop(
            f"`op` here is older than {wanted}, the first with `op run --environment`: update it"
        )


def environment_id(environment: dict[str, str]) -> str:
    """The Environment's id: as the config gives it, or the one id its name resolves to."""
    if "id" in environment:
        return environment["id"]
    done = op("environment", "list", "--format=json")
    try:
        listed = (
            json.loads(done.stdout)
            if done is not None and done.returncode == 0
            else None
        )
    except ValueError:
        listed = None
    if not isinstance(listed, list):
        raise stop(
            "`op environment list` gave no list (is `op` signed in? It gets no terminal to "
            "ask on here, so unlock 1Password first)"
        )
    ids = [
        entry.get("id")
        for entry in listed
        if isinstance(entry, dict) and entry.get("name") == environment["name"]
    ]
    if not ids:
        raise stop(
            f"no 1Password Environment is named as environment_name says ({len(listed)} "
            "listed); name one that `op environment list` shows, or use environment_id"
        )
    if len(ids) > 1:
        raise stop(
            f"{len(ids)} 1Password Environments have the name environment_name gives: "
            "use environment_id to say which"
        )
    if not isinstance(ids[0], str) or not ENVIRONMENT_ID.fullmatch(ids[0]):
        raise stop(
            "`op environment list` gave that Environment no id this command can use"
        )
    return ids[0]


def manifest(directory: Path) -> list[str] | None:
    """The owners whose files `tokens` wrote there; None when the directory is not its own."""
    try:
        listed = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(listed, list):
        return None
    return [
        name for name in listed if isinstance(name, str) and OWNER_FILE.fullmatch(name)
    ]


def write_file(directory: Path, name: str, text: str) -> None:
    """Put `text` in `directory/name`, 0600, by a rename: a reader sees the old or the new, whole."""
    partial = directory / f".{name.lstrip('.')}.partial"
    partial.unlink(missing_ok=True)
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(partial, directory / name)
    finally:
        partial.unlink(missing_ok=True)


def prepare(directory: Path, wanted: dict[str, str]) -> list[str]:
    """Make the token directory this command's own, or end the command; what it wrote before.

    A directory that is not there is made, 0700. One that is there is used only if the
    command made it (it holds the manifest) or it is empty, and then it is said that its mode
    is set. It is refused when it is the config's directory, or holds anything the command
    did not write: nothing in such a directory is touched.
    """
    file = config_file()
    if directory.resolve() in {file.parent.resolve(), file.resolve().parent}:
        raise stop(
            f"{directory} is the config's directory, which the collector service mounts "
            "whole: the tokens go in a directory of their own"
        )
    if not directory.exists():
        directory.mkdir(mode=0o700, parents=True)
        directory.chmod(0o700)
        write_file(directory, MANIFEST, "[]\n")
        return []
    if not directory.is_dir():
        raise stop(f"{directory} is not a directory")
    written = manifest(directory)
    entries = sorted(entry.name for entry in directory.iterdir())
    if written is None:
        if entries:
            raise stop(
                f"{directory} holds {len(entries)} thing(s) this command did not write "
                "and is not a directory it made: nothing there was touched. Name an empty "
                "or a new directory in COLLECTOR_TOKENS_DIR"
            )
        print(
            f"collector-tokens: using the empty directory {directory}; its mode is set to 0700"
        )
        directory.chmod(0o700)
        write_file(directory, MANIFEST, "[]\n")
        return []
    own = {MANIFEST, *written, *wanted}
    own |= {f".{name.lstrip('.')}.partial" for name in own}
    foreign = [name for name in entries if name not in own]
    if foreign:
        raise stop(
            f"{directory} holds {len(foreign)} thing(s) this command did not write: "
            "nothing there was touched. Move them out, or name another directory in "
            "COLLECTOR_TOKENS_DIR"
        )
    directory.chmod(0o700)
    return written


def write() -> int:
    """Inside `op run`: each owner's token, from its environment variable to its file.

    Prints a line per owner and a last line that counts them, each starting
    `collector-tokens:`; `tokens` shows those lines and no other.
    """
    _, wanted = plan(config_file())
    directory = tokens_dir()
    written = prepare(directory, wanted)
    done: list[str] = []
    for owner, variable in sorted(wanted.items()):
        token = os.environ.get(variable, "").strip()
        if not TOKEN.fullmatch(token):
            print(
                f"collector-tokens: FAILED for {owner}: the Environment has no variable "
                f"{variable} that holds a token; its file is left as it was"
            )
            continue
        try:
            write_file(directory, owner, token + "\n")
        except OSError as error:
            print(
                f"collector-tokens: FAILED for {owner}: its file could not be written "
                f"({type(error).__name__}); it is left as it was"
            )
            continue
        done.append(owner)
        print(f"collector-tokens: wrote the token for {owner}")
    kept = set(done) | (set(written) & set(wanted))
    stuck = 0
    for owner in sorted(set(written) - set(wanted)):
        try:
            (directory / owner).unlink(missing_ok=True)
        except OSError as error:
            kept.add(owner)
            stuck += 1
            print(
                f"collector-tokens: FAILED to remove the token for {owner} "
                f"({type(error).__name__})"
            )
            continue
        print(
            f"collector-tokens: removed the token for {owner}: the config no longer names it"
        )
    write_file(directory, MANIFEST, json.dumps(sorted(kept)) + "\n")
    print(
        f"collector-tokens: {len(done)} of {len(wanted)} written to {directory}; "
        "a running collector reads them at its next cycle, and `make local-up` starts one"
    )
    return 0 if len(done) == len(wanted) and not stuck else 1


def tokens() -> int:
    """`make collector-tokens`: every owner's token, from the 1Password Environment to its file."""
    file = config_file()
    environment, wanted = plan(file)
    check_op()
    identity = environment_id(environment)
    prepare(tokens_dir(), wanted)  # refused here, before `op` hands anything over
    # `op run` lays the Environment's variables over the ones it is given. One the Environment
    # lacks would then be the shell's own, perhaps a token that can write: so none is given.
    done = op(
        "run",
        "--environment",
        identity,
        "--",
        sys.executable,
        str(Path(__file__).resolve()),
        "write",
        without=set(wanted.values()),
    )
    said = done.stdout.decode(errors="replace").splitlines() if done is not None else []
    ours = [line for line in said if line.startswith("collector-tokens: ")]
    for line in ours:
        print(line, file=sys.stderr if "FAILED" in line else sys.stdout)
    if done is None or not any(" written to " in line for line in ours):
        code = "no answer" if done is None else f"exit code {done.returncode}"
        print(
            f"collector-tokens: FAILED: `op run --environment` did not run the writer ({code}). "
            "Is 1Password unlocked, and may `op` read that Environment? `op` gets no terminal "
            "to ask on here. No token file was changed",
            file=sys.stderr,
        )
        return 1
    return 0 if done.returncode == 0 else 1


def collector_off() -> str | None:
    """Why the collector service does not start, or None when it does."""
    directory = tokens_dir()
    if not directory.is_dir():
        return f"no token directory at {directory}"
    if not any(OWNER_FILE.fullmatch(entry.name) for entry in directory.iterdir()):
        return f"no token in {directory}"
    file = config_file()
    if not file.is_file():
        return f"no config file at {file}"
    if file.resolve().parent != file.parent.resolve():
        # The service mounts the directory the file is really in: a link would hand it
        # whatever else is beside the link's target.
        return (
            f"the config file {file} is a link into another directory, which the service "
            "would mount whole: put the file itself in a directory of its own"
        )
    if directory.resolve() == file.resolve().parent:
        return f"the token directory {directory} is the config's directory"
    return None


def compose(*args: str, environment: dict[str, str]) -> int:
    return subprocess.run(
        ["docker", "compose", "--file", str(COMPOSE_FILE), *args],
        env=environment,
        check=False,
    ).returncode


def up() -> int:
    """`make local-up`: the app, and each optional service the host has what it needs for."""
    file = config_file()
    off = {
        "collector": collector_off(),
        "system": system.off(file, tokens_dir()),
    }
    on = [profile for profile, why in off.items() if why is None]
    environment = dict(os.environ)
    if on:
        environment |= {
            "COLLECTOR_CONFIG_DIR": str(file.resolve().parent),
            "COLLECTOR_CONFIG_NAME": file.resolve().name,
        }
    if "collector" in on:
        environment |= {
            "COLLECTOR_TOKENS_DIR": str(tokens_dir().resolve()),
            "COLLECTOR_UID": str(os.getuid()),
            "COLLECTOR_GID": str(os.getgid()),
        }
    if "system" in on:
        environment["SYSTEM_SSH_DIR"] = str(system.ssh_dir().resolve())
    profiles = [part for profile in on for part in ("--profile", profile)]
    code = compose(
        *profiles, "up", "--build", "--detach", "--wait", environment=environment
    )
    for profile, services in PROFILES.items():
        if code == 0 and off[profile] is not None:
            # One left by an earlier start, when it had what it needs: it goes.
            code = compose(
                "--profile",
                profile,
                "rm",
                "--stop",
                "--force",
                *services,
                environment=environment,
            )
    project = environment.get("LOCAL_PROJECT") or "app-mission-control-local"
    logs = f"docker compose --project-name {project} logs"
    if on and code != 0:
        print(f"collector: the local run did not start whole; see {logs}")
        return code
    if off["collector"] is None:
        print(
            f"collector: on, reading GitHub on the interval of {file.resolve()}; "
            f"its log: {logs} collector"
        )
    else:
        print(
            f"collector: off ({off['collector']}). `make collector-tokens` writes the tokens, "
            "then `make local-up` again starts it; until then send data with `make collect`"
        )
    if off["system"] is None:
        print(f"system: on, measuring this Mac over SSH; its log: {logs} system")
    else:
        print(
            f"system: off ({off['system']}). README.md, \"This Mac's resources\", has the steps"
        )
    return code


def main(argv: list[str]) -> int:
    if argv == ["tokens"]:
        return tokens()
    if argv == ["write"]:  # run by `tokens`, inside `op run`: not a command of its own
        return write()
    if argv == ["up"]:
        return up()
    print("usage: collector.py tokens | up", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
