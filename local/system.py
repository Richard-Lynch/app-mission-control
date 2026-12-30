"""The host's side of the local run's `system` service (design D21), which measures this Mac over
SSH: `make system-authorized-key`, and what `make local-up` asks before it starts the service.
Standard library only. It reads files and prints; it writes nothing.

    PUBLIC_KEY="ssh-ed25519 AAAA... name" python3 local/system.py authorize

`authorize` prints the line for the Mac's ~/.ssh/authorized_keys that lets that key run the
collector's probe and nothing else: `restrict` (no terminal, no forwarding, no agent), and a
forced command that reads the probe from SSH's input and runs it only if its sha256 is the one of
the probe in this checkout. So the line is good for this version of the probe alone: when the
probe changes, `make system-authorized-key` prints the line that replaces it.

The service's SSH directory is SYSTEM_SSH_DIR, else
${XDG_STATE_HOME:-~/.local/state}/app-mission-control/system-ssh. It holds two files and is
mounted read-only into that one service: `id_ed25519`, the private key, and `known_hosts`, the
Mac's own host key under the name the container knows it by, host.docker.internal.
"""

import base64
import binascii
import hashlib
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROBE = (
    ROOT
    / "python/src/app_mission_control/modules/collector/adapters/mac_probe.py"
)
KEY_FILE = "id_ed25519"
KNOWN_HOSTS = "known_hosts"
# The forced command reads this much and no more: longer than the probe, so nothing longer can
# have its hash.
MAX_PROBE_BYTES = 262144
KEY_TYPE = "ssh-ed25519"
# The key itself as OpenSSH encodes it: the type's length and name, then 32 bytes and their length.
KEY_HEAD = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
COMMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,99}")
SECTION = re.compile(r"^\s*\[\s*system\s*\]\s*(#.*)?$", re.MULTILINE)


def gate(probe: bytes) -> str:
    """The forced command: run what arrives on stdin if it is `probe`, else say so and exit 1."""
    digest = hashlib.sha256(probe).hexdigest()
    return (
        '/usr/bin/python3 -I -c "import sys,hashlib;'
        f"b=sys.stdin.buffer.read({MAX_PROBE_BYTES});"
        f"sys.exit('refused') if hashlib.sha256(b).hexdigest()!='{digest}' "
        "else exec(compile(b,'probe','exec'))\""
    )


def public_key(text: str) -> str:
    """The one ed25519 public key in `text`, checked, as `type key [comment]`.

    It goes into a line that grants access, so nothing that is not a key gets there: a quote, a
    second line or an option of its own ends the command.
    """
    lines = text.strip().splitlines()
    words = lines[0].split() if len(lines) == 1 else []
    if len(words) < 2 or words[0] != KEY_TYPE:
        raise SystemExit(
            "system-authorized-key: PUBLIC_KEY is not one ssh-ed25519 public key: give the "
            'whole line, as in PUBLIC_KEY="ssh-ed25519 AAAA... name" (never the private key)'
        )
    try:
        decoded = base64.b64decode(words[1], validate=True)
    except (binascii.Error, ValueError):
        decoded = b""
    if len(decoded) != len(KEY_HEAD) + 32 or not decoded.startswith(KEY_HEAD):
        raise SystemExit(
            "system-authorized-key: the key in PUBLIC_KEY is not an ed25519 public key"
        )
    comment = [word for word in words[2:3] if COMMENT.fullmatch(word)]
    return " ".join([KEY_TYPE, words[1], *comment])


def authorized_line(key: str, probe: bytes) -> str:
    """The authorized_keys line: sshd takes a quote inside the command as backslash-quote."""
    command = gate(probe).replace('"', '\\"')
    return f'restrict,command="{command}" {public_key(key)}'


def ssh_dir() -> Path:
    """The service's SSH directory: outside the repo, under the user's state home."""
    named = os.environ.get("SYSTEM_SSH_DIR")
    if named:
        return Path(named).expanduser().absolute()
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "app-mission-control" / "system-ssh"


def off(config: Path, tokens: Path) -> str | None:
    """Why the `system` service does not start, or None when it does.

    `config` is the collector's config file and `tokens` the GitHub token directory: the one is
    mounted beside the key, the other must never be.
    """
    directory = ssh_dir()
    if not directory.is_dir():
        return f"no SSH directory at {directory}"
    for name in (KEY_FILE, KNOWN_HOSTS):
        if not (directory / name).is_file():
            return f"no {name} in {directory}"
        if (directory / name).is_symlink():
            return f"{directory / name} is a link, which the service could not follow"
    if (directory / KEY_FILE).stat().st_mode & 0o077:
        return f"{directory / KEY_FILE} can be read by others: chmod 600 it"
    if directory.resolve() in {config.resolve().parent, tokens.resolve()}:
        return f"the SSH directory {directory} holds other things too: give it one of its own"
    if not config.is_file():
        return f"no config file at {config}"
    if config.resolve().parent != config.parent.resolve():
        return (
            f"the config file {config} is a link into another directory, which the service "
            "would mount whole"
        )
    try:
        text = config.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return f"{config} cannot be read ({type(error).__name__})"
    if SECTION.search(text) is None:
        return f"no [system] section in {config}"
    return None


def main(argv: list[str]) -> int:
    if argv != ["authorize"]:
        print("usage: PUBLIC_KEY=... system.py authorize", file=sys.stderr)
        return 2
    print(authorized_line(os.environ.get("PUBLIC_KEY", ""), PROBE.read_bytes()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
