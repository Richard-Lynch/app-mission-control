"""End-to-end test of the local run: `make e2e` (project.mk), and `make smoke` in CI.

It builds and starts local/compose.yaml as `make local-up` does, under a project name and a port of
its own, sends the invented example snapshots of contract/examples/, and checks what a person
and the collector rely on: every read route answers, the web app is served from the same origin,
the request guard (design D7) refuses a foreign Host or Origin, the port is published on loopback
only, the container holds no credential, and the snapshots survive a restart.

It runs in the devcontainer, where the published port is the Docker host's and out of reach, so
each request is made inside the app's container (`docker compose exec`), with the `Host` a
browser on the host would send. Standard library only.

A run that is stopped leaves no container running, however it is stopped:
- an interrupt or a termination signal removes what the run made, as its end does;
- a run killed outright cannot: its container has no restart policy (compose.e2e.yaml) and
  stops itself `E2E_LIFETIME_S` seconds after it started, which frees the port, and the next run
  of this checkout removes it. The timer is set as soon as the container has started, before the
  wait for it to be healthy, so a run killed during that wait leaves a container that still ends.
"""

import json
import os
import re
import signal
import subprocess
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "contract" / "examples"
# One per checkout, so a run that was killed is cleaned up by the next one.
PROJECT = "e2e-" + re.sub(
    r"[^a-z0-9_-]", "-", os.environ.get("CHECKOUT_ID", "local").lower()
)
# A port worked out from the checkout's name (18000 to 18999), so two checkouts' runs, or one
# checkout's run and what another's killed run left, rarely want the same one: two names in a
# thousand can. Then the second to start fails on a port in use, and nothing is shared. E2E_PORT
# names another, where the run can see it: the make bridge passes no such variable into the
# devcontainer.
PORT = os.environ.get("E2E_PORT") or str(18000 + zlib.crc32(PROJECT.encode()) % 1000)
ORIGIN = f"127.0.0.1:{PORT}"
LOCAL_RUN = ("docker", "compose", "--file", str(ROOT / "local" / "compose.yaml"))
# The local run comes back after a restart; a test's container must not: compose.e2e.yaml.
COMPOSE = (*LOCAL_RUN, "--file", str(ROOT / "local" / "compose.e2e.yaml"))
ENVIRONMENT = {**os.environ, "LOCAL_PROJECT": PROJECT, "LOCAL_PORT": PORT}
# How long a container of the test lives. A run takes a fraction of it, so only one whose run
# was killed ever gets there.
LIFETIME_S = os.environ.get("E2E_LIFETIME_S") or "600"
# Runs inside the app's container, detached: it ends the app (process 1, the same user) when the
# container's time is up. With no restart policy the container then stays stopped.
REAPER = """
import os, signal, sys, time
time.sleep(float(sys.argv[1]))
os.kill(1, signal.SIGTERM)
"""
# Runs inside the app's container: how many other processes there are the timer above.
TIMERS = """
import os, pathlib, sys
found = 0
for entry in pathlib.Path("/proc").iterdir():
    if entry.name.isdigit() and int(entry.name) != os.getpid():
        try:
            words = (entry / "cmdline").read_bytes().split(b"\\0")
        except OSError:
            continue
        found += sys.argv[1].encode() in words
print(found)
"""
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
CREDENTIAL = re.compile(
    r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|API_?KEY|PRIVATE|AUTH", re.I
)
READ_ROUTES = {
    "/api/workstreams/overview": ("counts", "attention", "workstreams", "unattached"),
    "/api/workstreams/items/acme/rocket/1": ("workstream", "tree", "pulls", "sessions"),
    "/api/workstreams/sessions": ("teams", "state_unknown"),
    "/api/workstreams/milestones": ("milestones",),
    "/api/workstreams/pulls": ("pulls",),
}

# Runs inside the app's container: one request to the app, described on stdin, answered on stdout.
CLIENT = """
import json, sys, urllib.error, urllib.request
spec = json.load(sys.stdin)
body = spec["body"].encode() if spec["body"] is not None else None
request = urllib.request.Request(
    "http://127.0.0.1:8000" + spec["path"], data=body, method=spec["method"], headers=spec["headers"]
)
try:
    reply = urllib.request.urlopen(request, timeout=10)
except urllib.error.HTTPError as error:
    reply = error
headers = {name.lower(): value for name, value in reply.headers.items()}
print(json.dumps({"status": reply.status, "headers": headers, "text": reply.read().decode()}))
"""


@dataclass(frozen=True)
class Reply:
    """What the app answered."""

    status: int
    headers: dict[str, str]
    text: str

    def json(self) -> dict[str, object]:
        """The body, which must be a JSON object."""
        document = json.loads(self.text)
        if not isinstance(document, dict):
            raise AssertionError(f"not a JSON object: {self.text[:200]}")
        return document


def compose(*args: str, stdin: str | None = None) -> str:
    """Run `docker compose` on the test's project; its stdout. A failure shows what it wrote."""
    done = subprocess.run(
        [*COMPOSE, *args],
        input=stdin,
        env=ENVIRONMENT,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        sys.stderr.write(done.stdout + done.stderr)
        raise SystemExit(
            f"e2e: docker compose {' '.join(args)} failed ({done.returncode})"
        )
    return done.stdout


def start(*args: str) -> None:
    """Start the app, bound its lifetime, and only then wait until it is healthy.

    The timer goes in as soon as the container runs: the wait for healthy is the long part of a
    start, and a run killed during it must not leave a container that never stops.
    """
    compose("up", *args, "--detach")
    compose("exec", "--detach", "app", "python", "-c", REAPER, LIFETIME_S)
    compose("up", "--detach", "--wait")


def check_timer() -> None:
    """The timer is in the container that is now healthy: the wait did not make another one."""
    found = compose("exec", "--no-TTY", "app", "python", "-c", TIMERS, REAPER).strip()
    check(
        f"the container holds its one timer, set for {LIFETIME_S} s (found {found})",
        found == "1",
    )


def stopped(signum: int, _frame: object) -> None:
    """A signal that would end the run ends it through `main`'s clean-up, which nothing interrupts."""
    for stop in STOP_SIGNALS:
        signal.signal(stop, signal.SIG_IGN)
    raise SystemExit(f"e2e: stopped by {signal.Signals(signum).name}")


def request(
    method: str,
    path: str,
    *,
    host: str = ORIGIN,
    origin: str | None = None,
    body: str | None = None,
) -> Reply:
    """One request to the app as a client on the host would send it: `Host` is the origin's."""
    headers = {"Host": host}
    if origin is not None:
        headers["Origin"] = origin
    if body is not None:
        headers["Content-Type"] = "application/json"
    spec = json.dumps(
        {"method": method, "path": path, "headers": headers, "body": body}
    )
    answer = json.loads(
        compose("exec", "--no-TTY", "app", "python", "-c", CLIENT, stdin=spec)
    )
    return Reply(
        status=answer["status"], headers=answer["headers"], text=answer["text"]
    )


def check(what: str, ok: object) -> None:
    """Report one check; the first that fails ends the test."""
    print(f"  {'ok' if ok else 'FAILED'}: {what}", flush=True)
    if not ok:
        raise SystemExit(f"e2e: failed: {what}")


def reported() -> list[object]:
    """The state of each source, as `GET /api/snapshots` lists them."""
    sources = request("GET", "/api/snapshots").json()["sources"]
    assert isinstance(sources, list)
    return [source["state"] for source in sources]


def check_container() -> None:
    """The port is published on loopback only, and nothing in the environment is a credential."""
    container = compose("ps", "--quiet", "app").strip()
    inspected = subprocess.run(
        ["docker", "inspect", container],
        capture_output=True,
        text=True,
        check=True,
    )
    (details,) = json.loads(inspected.stdout)
    bindings = details["HostConfig"]["PortBindings"]
    check(
        f"the port is published on 127.0.0.1:{PORT} and nowhere else",
        bindings == {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": PORT}]},
    )
    names = [entry.split("=", 1)[0] for entry in details["Config"]["Env"]]
    check(
        f"none of the container's {len(names)} environment variables names a credential",
        not [
            name
            for name in names
            if CREDENTIAL.search(name) or name.startswith(("GH_", "GITHUB"))
        ],
    )
    check(
        "it has no restart policy: what a killed run leaves stays stopped",
        details["HostConfig"]["RestartPolicy"]["Name"] in {"", "no"},
    )
    mounts = {mount["Destination"]: mount["Type"] for mount in details["Mounts"]}
    check(
        "its one mount is the snapshots volume", mounts == {"/data/snapshots": "volume"}
    )


def check_local_run_restart() -> None:
    """The local run's own restart policy (compose.yaml alone) is not the environment's to set."""
    for exported in ("no", "always"):
        done = subprocess.run(
            [*LOCAL_RUN, "config", "--format", "json"],
            env={**ENVIRONMENT, "LOCAL_RESTART": exported},
            capture_output=True,
            text=True,
            check=True,
        )
        check(
            f"the local run restarts unless-stopped with LOCAL_RESTART={exported} exported",
            json.loads(done.stdout)["services"]["app"]["restart"] == "unless-stopped",
        )


def check_web_app() -> None:
    """The built web app is served from the API's origin, with what it links."""
    page = request("GET", "/")
    check(
        "GET / is the web app's page",
        page.status == 200 and '<div id="root">' in page.text,
    )
    check(
        "the page is HTML", page.headers.get("content-type", "").startswith("text/html")
    )
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', page.text)
    check("the page links its built assets", assets)
    for asset in assets:
        check(
            f"GET {asset.rsplit('.', 1)[-1]} asset", request("GET", asset).status == 200
        )
    icons = re.findall(r'<link rel="icon"[^>]* href="(/[^"]+)"', page.text)
    check("the page links one favicon", len(icons) == 1)
    for icon in icons:
        check(f"GET {icon} is served", request("GET", icon).status == 200)
    check("no CORS header is sent", "access-control-allow-origin" not in page.headers)
    check("GET /healthz", request("GET", "/healthz").json() == {"status": "ok"})


def check_guard() -> None:
    """Design D7: only this run's own origin is answered, for pages, reads and writes alike."""
    snapshot = (EXAMPLES / "snapshot-github.json").read_text(encoding="utf-8")
    for path in ("/", "/api/workstreams/overview", "/healthz"):
        check(
            f"a foreign Host is refused: GET {path}",
            request("GET", path, host="evil.example").status == 403,
        )
        check(
            f"a foreign Origin is refused: GET {path}",
            request("GET", path, origin="http://evil.example").status == 403,
        )
    check(
        "another loopback port is a foreign Host: the allowlist is pinned to this run's",
        request("GET", "/", host="127.0.0.1:8000").status == 403,
    )
    check(
        "another loopback port is a foreign Origin",
        request("GET", "/", origin="http://127.0.0.1:5173").status == 403,
    )
    check(
        "a snapshot from a foreign Origin is refused",
        request(
            "PUT", "/api/snapshots/github", origin="http://evil.example", body=snapshot
        ).status
        == 403,
    )
    check(
        "a snapshot under a foreign Host is refused",
        request(
            "PUT", "/api/snapshots/github", host="evil.example", body=snapshot
        ).status
        == 403,
    )
    check("and nothing was stored", reported() == ["absent", "absent"])
    check(
        "this run's own Origin is answered",
        request("GET", "/api/snapshots", origin=f"http://{ORIGIN}").status == 200,
    )
    check(
        "so is its localhost name",
        request("GET", "/healthz", host=f"localhost:{PORT}").status == 200,
    )


def check_snapshots_and_reads() -> None:
    """The example snapshots are stored, and every view's route answers from them."""
    for source in ("github", "sessions"):
        body = (EXAMPLES / f"snapshot-{source}.json").read_text(encoding="utf-8")
        stored = request("PUT", f"/api/snapshots/{source}", body=body)
        check(f"PUT /api/snapshots/{source} stores the example", stored.status == 200)
    check("both sources are reported", reported() == ["reported", "reported"])
    for path, keys in READ_ROUTES.items():
        reply = request("GET", path)
        document = reply.json() if reply.status == 200 else {}
        check(
            f"GET {path} answers with {', '.join(keys)}",
            all(key in document for key in ("freshness", *keys)),
        )
    overview = request("GET", "/api/workstreams/overview").json()
    expected = json.loads((EXAMPLES / "read-overview.json").read_text(encoding="utf-8"))
    check(
        "the overview holds the example's workstreams",
        [card["id"] for card in overview["workstreams"]]
        == [card["id"] for card in expected["workstreams"]],
    )
    missing = request("GET", "/api/workstreams/items/acme/rocket/999")
    check("an unknown workstream is a JSON 404, not the page", missing.status == 404)


def main() -> None:
    """Build, start, check, restart, check, and always remove what was made."""
    down = (
        "--profile",
        "build-only",
        "down",
        "--volumes",
        "--rmi",
        "local",
        "--remove-orphans",
    )
    for stop in STOP_SIGNALS:
        signal.signal(stop, stopped)
    compose(*down)  # what a killed run left behind
    try:
        print(
            f"e2e: building and starting the local run as {PROJECT} on port {PORT}",
            flush=True,
        )
        start("--build")
        check_timer()
        check_container()
        check_local_run_restart()
        check_web_app()
        check_guard()
        check_snapshots_and_reads()
        print("e2e: restarting it: the volume keeps the snapshots", flush=True)
        compose("down")
        start()
        check_timer()
        check("both sources are still reported", reported() == ["reported", "reported"])
        check(
            "and the overview still answers",
            request("GET", "/api/workstreams/overview").json()["counts"],
        )
    except BaseException:
        sys.stderr.write(compose("logs", "--no-color", "--tail", "50"))
        raise
    finally:
        compose(*down)
    print("e2e: passed")


if __name__ == "__main__":
    main()
