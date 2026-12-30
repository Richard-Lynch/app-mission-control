"""End-to-end test of the local run: `make e2e` (project.mk), and `make smoke` in CI.

It builds and starts local/compose.yaml as `make local-up` does, under a project name and a port of
its own, sends the invented example snapshots of contract/examples/, and checks what a person
and the collector rely on: every read route answers, the web app is served from the same origin,
the request guard (design D7) refuses a foreign Host or Origin, the port is published on loopback
only, the container holds no credential, the snapshots survive a restart, and a browser lays the
web app out on a 360 px screen with nothing reaching outside it (local/browser.py).

It runs in the devcontainer, where the published port is the Docker host's and out of reach, so
each request is made inside the app's container (`docker compose exec`), with the `Host` a
browser on the host would send, and the browser runs in the app's network for the same reason
(the `browser` service of local/compose.e2e.yaml). Standard library only.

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
import shutil
import signal
import subprocess
import sys
import time
import uuid
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from browser import Browser, BrowserError, pull
from screenshots import COMMITTED, compare, report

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
# What the collector service's part of the run (`check_collector`) keeps on disk: an invented
# config, a token directory written by the real `make collector-tokens` code over a fake `op`,
# and that `op`. Under logs/, which is the checkout's at the same path on the Docker host.
COLLECTOR_FILES = ROOT / "logs" / "e2e-collector"
ENVIRONMENT = {
    **os.environ,
    "LOCAL_PROJECT": PROJECT,
    "LOCAL_PORT": PORT,
    "COLLECTOR_CONFIG_DIR": str(COLLECTOR_FILES / "config"),
    "COLLECTOR_CONFIG_NAME": "collector.toml",
    "COLLECTOR_TOKENS_DIR": str(COLLECTOR_FILES / "tokens"),
    "COLLECTOR_UID": str(os.getuid()),
    "COLLECTOR_GID": str(os.getgid()),
}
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
SOURCES = ("github", "sessions", "system")
READ_ROUTES = {
    "/api/workstreams/overview": ("counts", "attention", "workstreams", "unattached"),
    "/api/workstreams/items/acme/rocket/1": ("workstream", "tree", "pulls", "sessions"),
    "/api/workstreams/sessions": ("teams", "state_unknown"),
    "/api/workstreams/milestones": ("milestones",),
    "/api/workstreams/pulls": ("pulls",),
    "/api/workstreams/system": ("system",),
}

# The narrow screen every view must fit (design section 1), and where the browser's screenshots go.
PHONE_PX = 360
# Where the `browser` service's image (local/compose.e2e.yaml) is pulled from: named when a
# pull fails.
BROWSER_REGISTRY = "Docker Hub (docker.io)"
SHOTS = ROOT / "logs" / "e2e"
# Whether a run fails when docs/screenshots/ is not its screenshots, byte for byte
# (`check_committed_screenshots`). False makes that a printed warning, for every run of this
# checkout, CI's included: the one switch for it, and the way out only when the short hashes show
# that two machines write different bytes from the same tree (local/PURPOSE.md says how to tell).
# Set it to False with a comment that links the issue for it; a difference a refresh on the
# branch removes is never a reason.
HOLD_COMMITTED_SCREENSHOTS = True
# Invented names with nowhere to break: no space, no hyphen. A row that does not wrap its name
# pushes the page sideways with one of these in it.
UNBROKEN = "Recalibratethetelemetrydownlinkantennaalignmentprocedure" * 3
LONG_REPO = "acme/ground_support_equipment_inventory_and_maintenance_scheduling_service"
LONG_ACCOUNT = "ground_support_equipment_inventory_and_maintenance_account"
BACKLOG_ISSUES = 400
BACKLOG_PULLS = 30
BACKLOG_SESSIONS = 20
# Sessions the tool lists in a state it does not know (design D16): the most the contract counts,
# so the sessions view's line about them is at its longest.
BACKLOG_STATE_UNKNOWN = 1_000_000
# A whole owner's worth of invented data, laid over the backlog: about what the collector read
# when it was pointed at a personal owner with a large private repo
# (https://github.com/Richard-Lynch/app-mission-control/issues/40), rounded. With the backlog
# above that is some 2,000 issues, 1,100 pull requests, 120 sessions, 50 milestones and 50
# workstreams, the largest with a hundred issues nested five deep, over 70 repos.
WIDE_OWNER = "initech"
WIDE_REPOS = 70
WIDE_WORKSTREAMS = 50
WIDE_TREE = 25
WIDE_LARGEST_TREE = 100
WIDE_DEPTH = 5
WIDE_OPEN_PULLS = 160
WIDE_ENDED_PULLS = 900
WIDE_MILESTONES = 50
WIDE_SESSIONS = 100
WIDE_SCREENS = ((PHONE_PX, 800), (1280, 900))
# W1: a group of the attention list (of what needs the reader as of what is only worth a look)
# that first appears with more rows than this starts folded
# (`OPEN_UP_TO` in the web app's Attention.tsx). Whether, in the attention list, every such
# group is folded with none of its rows on the page, and at least one group is that long.
OPEN_UP_TO = 5
LONG_GROUPS_FOLDED = f"""
(() => {{
  const long = [...document.querySelectorAll('.attention .group')].filter(
    (group) => Number(group.querySelector('button.fold .count').textContent) > {OPEN_UP_TO},
  );
  return long.length > 0 && long.every(
    (group) =>
      group.querySelector('button.fold').getAttribute('aria-expanded') === 'false' &&
      group.querySelectorAll('.row').length === 0,
  );
}})()
"""
# W11: a long group shows this many rows first, and a source this many of its errors
# (`FOLD_FIRST` in the web app's domain/filters.ts, `ERRORS_FIRST` in its Frame.tsx).
FOLD_FIRST = 3
ERRORS_FIRST = 5
# As many repos as a collection was seen to fail to read at once: all named in the banner.
WIDE_ERRORS = 84
# What the pull requests view shows before any press: its groups in one list (the summary),
# where the lowest of them ends against the foot of the first screen (above the navigation
# when that is fixed there, as on a phone), whether the list names the groups below it one
# for one, how many rows are on the page and how many the tally counts in all.
PULLS_FIRST_SCREEN = """
(() => {
  const groups = [...document.querySelectorAll('.summary li')];
  const text = (element) => element.textContent.replace(/\\s+/g, ' ').trim();
  const nav = document.querySelector('.top nav');
  const fixed = getComputedStyle(nav).position === 'fixed';
  return {
    groups: groups.length,
    bottom: Math.round(Math.max(...groups.map((group) => group.getBoundingClientRect().bottom))),
    foot: Math.round(fixed ? nav.getBoundingClientRect().top : innerHeight),
    named: JSON.stringify(groups.map(text)) ===
      JSON.stringify([...document.querySelectorAll('main .section > h2')].map(text)),
    rows: document.querySelectorAll('.rows .row').length,
    folds: document.querySelectorAll('button.fold--rest[aria-expanded="false"]').length,
    total: Number(/([0-9]+) pull requests/.exec(
      document.querySelector('p.tally[role="status"]').textContent)?.[1]),
    tall: document.documentElement.scrollHeight,
  };
})()
"""
OPEN_EVERY_FOLD = (
    "document.querySelectorAll('button.fold[aria-expanded=\"false\"]')"
    ".forEach((fold) => fold.click())"
)
NO_FOLD_SHUT = "!document.querySelector('button.fold[aria-expanded=\"false\"]')"
# Whether each piece of text in the row headers of the overview's table (a repo's name is two
# pieces, either side of the break offered after its slash) is on one line: a piece laid out
# over two lines was broken inside a word. True only if there is such a table to look at.
WHOLE_WORDS = """
(() => {
  const pieces = [...document.querySelectorAll('table tbody th')]
    .flatMap((cell) => [...cell.childNodes])
    .filter((node) => node.nodeType === Node.TEXT_NODE);
  const lines = (node) => {
    const range = document.createRange();
    range.selectNodeContents(node);
    return new Set([...range.getClientRects()].map((box) => Math.round(box.top))).size;
  };
  return pieces.length > 0 && pieces.every((piece) => lines(piece) === 1);
})()
"""
# Run in a page before its own code, for a screenshot alone (`steady`). The run moves the examples'
# times to now, so that the app answers them as fresh; this moves the times in each answer of the
# read API back by as much (`by`, ms), stands the page's clock at the moment the read examples
# were answered (`at`, ms) and gives each source the age they say it had. Nothing else of an
# answer is touched, and the page's own code lays all of it out.
STEADY = """
(() => {
  const at = %(at)d;
  const by = %(by)d;
  const ages = %(ages)s;
  const stamp = /[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z/g;
  const RealDate = Date;
  globalThis.Date = class extends RealDate {
    constructor(...given) {
      if (given.length === 0) super(at);
      else super(...given);
    }
    static now() {
      return at;
    }
  };
  const send = globalThis.fetch;
  globalThis.fetch = async (...given) => {
    const answer = await send(...given);
    if (!new URL(answer.url).pathname.startsWith('/api/workstreams/')) return answer;
    const earlier = (found) =>
      new RealDate(RealDate.parse(found) - by).toISOString().replace('.000Z', 'Z');
    const body = JSON.parse((await answer.text()).replace(stamp, earlier));
    for (const [source, age] of Object.entries(ages)) {
      if (body.freshness?.[source]) body.freshness[source].age_s = age;
    }
    return new Response(JSON.stringify(body), {
      status: answer.status,
      statusText: answer.statusText,
      headers: answer.headers,
    });
  };
})()
"""
# A timestamp as the contract writes it (design section 4): UTC, to the second.
STAMP = "%Y-%m-%dT%H:%M:%SZ"
STAMPED = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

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
    check("and nothing was stored", reported() == ["absent"] * len(SOURCES))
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
    for source in SOURCES:
        body = (EXAMPLES / f"snapshot-{source}.json").read_text(encoding="utf-8")
        stored = request("PUT", f"/api/snapshots/{source}", body=body)
        check(f"PUT /api/snapshots/{source} stores the example", stored.status == 200)
    check("every source is reported", reported() == ["reported"] * len(SOURCES))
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


def at(document: object, *path: str) -> object:
    """What is at `path` in a JSON document."""
    for key in path:
        if not isinstance(document, dict):
            raise TypeError(f"no {key} in what is not a JSON object")
        document = document[key]
    return document


def listed(document: object, *path: str) -> list[dict[str, object]]:
    """The list of JSON objects at `path` in a JSON document: the list itself, to add to."""
    found = at(document, *path)
    if not isinstance(found, list):
        raise TypeError(f"{'.'.join(path)} is not a list")
    return found


def named(items: list[dict[str, object]], repo: str) -> dict[str, object]:
    """The example's item for `repo` (a repo, or its one milestone), wherever it is in its list."""
    (found,) = [item for item in items if item["repo"] == repo]
    return found


def moved(text: str, by: timedelta) -> str:
    """`text` with every timestamp of the contract's form in it moved by `by`."""

    def later(found: re.Match[str]) -> str:
        return (datetime.strptime(found[0], STAMP).replace(tzinfo=UTC) + by).strftime(
            STAMP
        )

    return STAMPED.sub(later, text)


def examples_answered() -> tuple[datetime, dict[str, object]]:
    """When read-overview.json says it was answered, and how old each source's snapshot was."""
    overview = json.loads((EXAMPLES / "read-overview.json").read_text(encoding="utf-8"))
    collected = at(overview, "freshness", "github", "collected_at")
    ages = {
        source: at(overview, "freshness", source, "age_s")
        for source in SOURCES
    }
    age = ages["github"]
    if not isinstance(collected, str) or not isinstance(age, int):
        raise TypeError("read-overview.json does not say when GitHub was collected")
    answered = datetime.strptime(collected, STAMP).replace(tzinfo=UTC) + timedelta(
        seconds=age
    )
    return answered, ages


def steady(now: datetime) -> str:
    """The script that holds a page still for its screenshot (`STEADY`), in a run that moved the
    examples to `now`: the page then shows the times and ages the read examples themselves hold,
    whenever it is shot, so that two runs' screenshots are the same bytes."""
    answered, ages = examples_answered()
    return STEADY % {
        "at": int(answered.timestamp() * 1000),
        "by": int((now - answered).total_seconds() * 1000),
        "ages": json.dumps(ages),
    }


def examples_as_of(now: datetime) -> dict[str, object]:
    """The example snapshots by source, every time in them moved by one amount, so that the app
    answers at `now` what read-overview.json says it answered then: the same ages, and nothing
    stale.
    """
    answered, _ = examples_answered()
    by = now - answered
    return {
        source: json.loads(
            moved(
                (EXAMPLES / f"snapshot-{source}.json").read_text(encoding="utf-8"), by
            )
        )
        for source in SOURCES
    }


def add_backlog(snapshots: dict[str, object]) -> None:
    """Add an invented backlog to the example snapshots: a long attention list, with names that
    have nowhere to break. Each item is one of the example's own with other names, so it keeps
    whatever shape the contract has.
    """
    repos = listed(snapshots, "github", "data", "repos")
    issues = listed(snapshots, "github", "data", "issues")
    pulls = listed(snapshots, "github", "data", "pulls")
    milestones = listed(snapshots, "github", "data", "milestones")
    accounts = listed(snapshots, "sessions", "data", "accounts")
    sessions = listed(snapshots, "sessions", "data", "sessions")
    loose = next(
        issue
        for issue in issues
        if issue["state"] == "open"
        and issue["parent"] is None
        and issue["sub_issues_total"] == 0
    )
    failing = next(pull for pull in pulls if at(pull, "checks", "state") == "failing")
    live = next(session for session in sessions if session["ended_at"] is None)
    home = f"https://github.com/{LONG_REPO}"

    def issue(number: int, **change: object) -> dict[str, object]:
        return {
            **loose,
            "ref": f"{LONG_REPO}#{number}",
            "url": f"{home}/issues/{number}",
            "milestone": None,
            "labels": [UNBROKEN[:48]],
            **change,
        }

    repos.append({**named(repos, "acme/rocket"), "repo": LONG_REPO, "url": home})
    # A milestone whose title cannot break, for the milestones view.
    milestones.append(
        {
            **named(milestones, "acme/rocket"),
            "repo": LONG_REPO,
            "number": 1,
            "title": UNBROKEN,
            "url": f"{home}/milestone/1",
        }
    )
    # A workstream whose title cannot break, with two issues ready to start.
    epic = f"{LONG_REPO}#1"
    issues += [
        issue(1, title=UNBROKEN, sub_issues_total=2),
        issue(2, title=f"{UNBROKEN} ground run", parent=epic),
        issue(3, title="Cable inventory", parent=epic),
    ]
    # Open issues in no workstream: worth a look, one group of hundreds.
    issues += [
        issue(
            number,
            title=UNBROKEN if number % 10 == 0 else f"Inventory check {number}",
        )
        for number in range(100, 100 + BACKLOG_ISSUES)
    ]
    # Pull requests with failing checks: each needs the reader, so each is always listed.
    pulls += [
        {
            **failing,
            "ref": f"{LONG_REPO}#{number}",
            "url": f"{home}/pull/{number}",
            "title": f"{UNBROKEN} {number}",
            "head_ref": f"feat/{UNBROKEN[:80]}",
            "head_repo": LONG_REPO,
            "closes": [],
            "checks": {"state": "failing", "failing": [UNBROKEN[:64]]},
        }
        for number in range(1000, 1000 + BACKLOG_PULLS)
    ]
    # Sessions waiting on the reader, in no workstream.
    accounts.append({"name": LONG_ACCOUNT})
    sessions += [
        {
            **live,
            "session_id": str(uuid.UUID(int=number)),
            # As long as a session's name may be (80 characters), and still with nowhere to break.
            "name": f"{UNBROKEN[:76]}-{number}",
            "account": LONG_ACCOUNT,
            "repo": LONG_REPO,
            "repo_dir": UNBROKEN[:48],
            "branch": f"feat/{UNBROKEN[:80]}",
            "parent_session_id": None,
            "attached_to": None,
            "waiting": True,
        }
        for number in range(1, 1 + BACKLOG_SESSIONS)
    ]
    # Each of them on the system view too, with what it uses.
    listed(snapshots, "system", "data", "sessions").extend(
        {
            "session_id": str(uuid.UUID(int=number)),
            "cpu_percent": 99.9,
            "memory_bytes": 1023 * 1024**2,
            "processes": 40_000,
        }
        for number in range(1, 1 + BACKLOG_SESSIONS)
    )
    # And sessions that are counted, not listed: the sessions view says how many in one line.
    data = at(snapshots, "sessions", "data")
    if not isinstance(data, dict):
        raise TypeError("sessions.data is not a JSON object")
    data["state_unknown"] = BACKLOG_STATE_UNKNOWN


def add_wide(snapshots: dict[str, object]) -> None:
    """Add a whole owner's worth of invented data (`WIDE_*`): many repos, workstreams with
    trees of sub-issues (one of a hundred, nested), milestones, a fortnight of merged pull
    requests and a team's sessions. Each item is one of the example's own with other names.
    """
    repos = listed(snapshots, "github", "data", "repos")
    issues = listed(snapshots, "github", "data", "issues")
    pulls = listed(snapshots, "github", "data", "pulls")
    milestones = listed(snapshots, "github", "data", "milestones")
    sessions = listed(snapshots, "sessions", "data", "sessions")
    loose = next(
        issue
        for issue in issues
        if issue["state"] == "open"
        and issue["parent"] is None
        and issue["sub_issues_total"] == 0
    )
    done = next(issue for issue in issues if issue["state"] == "closed")
    clean = next(
        pull
        for pull in pulls
        if pull["state"] == "open" and pull["merge_state"] == "clean"
    )
    merged = next(pull for pull in pulls if pull["state"] == "merged")
    ended = next(session for session in sessions if session["ended_at"] is not None)
    names = [f"{WIDE_OWNER}/service-{number:02}" for number in range(WIDE_REPOS)]
    repos += [
        {**named(repos, "acme/rocket"), "repo": repo, "url": f"https://github.com/{repo}"}
        for repo in names
    ]
    milestones += [
        {
            **named(milestones, "acme/rocket"),
            "repo": names[number % 12],
            "number": 1 + number // 12,
            "title": f"Release {number}",
            "url": f"https://github.com/{names[number % 12]}/milestone/{1 + number // 12}",
        }
        for number in range(WIDE_MILESTONES)
    ]

    def issue(repo: str, number: int, **change: object) -> dict[str, object]:
        template = done if change.get("state") == "closed" else loose
        return {
            **template,
            "ref": f"{repo}#{number}",
            "url": f"https://github.com/{repo}/issues/{number}",
            "title": f"Service task {number}",
            "milestone": None,
            "parent": None,
            "sub_issues_total": 0,
            "sub_issues_completed": 0,
            **change,
        }

    # One open issue in no workstream per repo: a row each in the table of what is in none.
    issues += [issue(repo, 1) for repo in names]
    # The workstreams: an epic and its tree, a third of it closed. The first is the largest,
    # nested WIDE_DEPTH deep (each issue of a chain is the parent of the next); the others are
    # flat, as most real ones are.
    for index in range(WIDE_WORKSTREAMS):
        repo = names[index % 12]
        first = 100 + index * 200
        size = WIDE_LARGEST_TREE if index == 0 else WIDE_TREE
        epic = f"{repo}#{first}"
        below = [first + offset for offset in range(1, size + 1)]
        parents = {
            number: (
                epic
                if index or offset % WIDE_DEPTH == 0
                else f"{repo}#{number - 1}"
            )
            for offset, number in enumerate(below)
        }
        children = {ref: 0 for ref in (epic, *(f"{repo}#{number}" for number in below))}
        for parent in parents.values():
            children[parent] += 1
        issues.append(
            issue(repo, first, title=f"Workstream {index}", sub_issues_total=children[epic])
        )
        issues += [
            issue(
                repo,
                number,
                parent=parents[number],
                sub_issues_total=children[f"{repo}#{number}"],
                state="closed" if number % 3 == 0 else "open",
            )
            for number in below
        ]

    def pull_request(template: dict[str, object], number: int) -> dict[str, object]:
        repo = names[number % WIDE_REPOS]
        return {
            **template,
            "ref": f"{repo}#{20000 + number}",
            "url": f"https://github.com/{repo}/pull/{20000 + number}",
            "title": f"Service change {number}",
            "head_ref": f"feat/change-{number}",
            "head_repo": repo,
            # Every fifth closes an issue of the largest workstream, so its tree shows PRs.
            "closes": [f"{names[0]}#{101 + number % WIDE_LARGEST_TREE}"] if number % 5 == 0 else [],
        }

    pulls += [pull_request(clean, number) for number in range(WIDE_OPEN_PULLS)]
    pulls += [
        pull_request(merged, number)
        for number in range(WIDE_OPEN_PULLS, WIDE_OPEN_PULLS + WIDE_ENDED_PULLS)
    ]
    sessions += [
        {
            **ended,
            "session_id": str(uuid.UUID(int=10_000 + number)),
            "name": f"service-run-{number}",
            "repo": names[number % WIDE_REPOS],
            "branch": "main",
            # Teams of five: a lead and the four it started.
            "parent_session_id": (
                None if number % 5 == 0 else str(uuid.UUID(int=10_000 + number - number % 5))
            ),
            "attached_to": None,
        }
        for number in range(WIDE_SESSIONS)
    ]


def send(snapshots: dict[str, object], what: str) -> None:
    """Replace every source's snapshot."""
    for source, snapshot in snapshots.items():
        stored = request("PUT", f"/api/snapshots/{source}", body=json.dumps(snapshot))
        check(f"PUT /api/snapshots/{source} stores {what}", stored.status == 200)


def check_fits(browser: Browser, what: str, width: int = PHONE_PX) -> None:
    """Nothing on the page the browser shows reaches outside a screen `width` px wide."""
    found = browser.overflow()
    fits = (
        found["width"] == width
        and found["scroll"] == width
        and found["outside"] == 0
    )
    if not fits:
        print(f"  the page measured: {json.dumps(found, indent=2)}", flush=True)
    check(
        f"{what}: laid out {width} px wide, none of its {found['elements']} elements"
        " reaches outside the screen and the page does not scroll sideways",
        fits,
    )


def check_committed_screenshots() -> None:
    """docs/screenshots/ is this run's screenshots, byte for byte: a page is held still for its
    shot (`steady`), so a difference is a change in what the page shows, never the time of day.

    `make screenshots` is the run that is allowed to differ (E2E_SCREENSHOTS=refresh): it copies
    the run's screenshots over the committed ones afterwards.
    """
    if os.environ.get("E2E_SCREENSHOTS") == "refresh":
        return
    said = {
        "updated": "differs",
        "added": "is not committed",
        "removed": "is no longer made",
    }
    outcome = compare(SHOTS, COMMITTED)
    # Each screenshot's short hashes, pass or fail: what another machine's log is compared with.
    for line in report(SHOTS, COMMITTED, outcome):
        print(f"  {line}", flush=True)
    differ = sorted(
        f"{name} {said[became]}"
        for name, became in outcome.items()
        if became != "unchanged"
    )
    where = COMMITTED.relative_to(ROOT)
    what = f"{where}/ holds this run's screenshots, byte for byte"
    if differ:
        what += (
            f": but {', '.join(differ)}. On this branch, `make screenshots` refreshes them:"
            " look at what changed, then commit and push them. If that reports 0 changed,"
            " the two machines write different bytes: compare the hashes above with its own"
            " (local/PURPOSE.md)"
        )
    if differ and not HOLD_COMMITTED_SCREENSHOTS:
        print(f"  WARNING, not held (HOLD_COMMITTED_SCREENSHOTS): {what}", flush=True)
        return
    check(what, not differ)


def check_narrow_screen() -> None:
    """The built web app, laid out by a real browser engine on a 360 px screen (design section 1).

    Two sets of invented data. The examples, as the views' screenshots (written to logs/e2e/, at
    360 and 1280 px, light and dark, each of a page held still (`steady`); docs/screenshots/ is
    held to them, and `make screenshots` copies them there). Then the examples with
    a backlog added: an attention list of hundreds of rows with names that have no place to
    break, which is where a row that does not wrap would push the page sideways. The overview
    is measured with it, folded and open, and then every other view.
    """
    overview = f"http://{ORIGIN}/#/"
    attention = "document.querySelector('.attention .row')"
    views = {
        "overview": (overview, attention),
        "workstream": (
            f"http://{ORIGIN}/#/workstreams/acme/rocket/1",
            "document.querySelector('.tree .row')",
        ),
        "system": (f"http://{ORIGIN}/#/system", "document.querySelector('.rows .row')"),
    }
    now = datetime.now(UTC).replace(microsecond=0)
    snapshots = examples_as_of(now)
    send(snapshots, "the example, as of now")
    SHOTS.mkdir(parents=True, exist_ok=True)
    for stale in SHOTS.glob("*.png"):  # an earlier run's: only this run's are there afterwards
        stale.unlink()
    try:
        pull([*COMPOSE, "pull", "--quiet", "browser"], ENVIRONMENT, BROWSER_REGISTRY)
    except BrowserError as error:
        raise SystemExit(f"e2e: {error}") from error
    # --no-deps: the app is running, and nothing may write to stdout but the browser.
    command = [*COMPOSE, "run", "--rm", "--no-TTY", "--no-deps", "browser"]
    with Browser(command, ENVIRONMENT) as browser:
        for width, height in ((PHONE_PX, 800), (1280, 900)):
            for scheme in ("light", "dark"):
                browser.screen(width, height, dark=scheme == "dark")
                for name, (url, shown) in views.items():
                    browser.open(url, shown)
                    if width == PHONE_PX:
                        check_fits(browser, f"the example's {name}, {scheme}")
                    if width == PHONE_PX and name == "overview":
                        check(
                            f"the example's {name}, {scheme}: no repo's name in the table of"
                            " what is in no workstream is broken inside a word",
                            browser.evaluate(WHOLE_WORDS) is True,
                        )
                    # Measured as it is; then loaded once more, held still, for the shot alone.
                    browser.open_with(steady(now), url, shown)
                    browser.screenshot(SHOTS / f"{name}-{width}-{scheme}.png")
        check(
            f"the views' screenshots are in {SHOTS.relative_to(ROOT)}/",
            len(list(SHOTS.glob("*.png"))) == 2 * 2 * len(views),
        )
        check_committed_screenshots()

        add_backlog(snapshots)
        send(snapshots, "the example with a backlog")
        browser.screen(PHONE_PX, 800)
        browser.open(overview, attention)
        check_fits(browser, "the overview with a backlog, its long groups folded")
        browser.evaluate(OPEN_EVERY_FOLD)
        browser.wait(NO_FOLD_SHUT)
        rows = browser.evaluate("document.querySelectorAll('.attention .row').length")
        check(
            f"with every group open the attention list has {rows} rows",
            isinstance(rows, int)
            and rows >= BACKLOG_ISSUES + BACKLOG_PULLS + BACKLOG_SESSIONS,
        )
        check(
            "names with nowhere to break are among them",
            browser.evaluate(
                f"document.body.innerText.includes({json.dumps(UNBROKEN)})"
            ),
        )
        check_fits(
            browser, "the overview with a backlog, every group and the scope open"
        )

        # Every other view with the same backlog (design section 1: every view works at 360 px).
        # Each is asked for something only the backlog puts there, so that none passes for being
        # empty: a name with nowhere to break (the long account's on the sessions view), and on
        # the overview scoped to the long repo, whose rows carry those names, the line that says
        # what the scope leaves out.
        owner, name = LONG_REPO.split("/")
        row = "document.querySelector('.rows .row')"
        tree = "document.querySelector('.tree .row')"
        others = {
            "the sessions view": ("sessions", tree, LONG_ACCOUNT),
            "the pull requests view": ("pulls", row, UNBROKEN),
            "the milestones view": ("milestones", row, UNBROKEN),
            "the system view": ("system", row, LONG_ACCOUNT),
            "a workstream": (f"workstreams/{owner}/{name}/1", tree, UNBROKEN),
            "the overview scoped to a repo": (
                f"?repo={owner}%2F{name}",
                attention,
                "outside this scope",
            ),
        }
        for what, (path, shown, said) in others.items():
            browser.open(f"http://{ORIGIN}/#/{path}", shown)
            check(
                f"{what} with a backlog shows {said[:40]!r}",
                browser.evaluate(f"document.body.textContent.includes({json.dumps(said)})"),
            )
            if path == "sessions":
                # The line about the sessions that are counted, not listed (W8): on the page
                # before it is measured, so that it is laid out at 360 px too.
                line = f"Not shown: {BACKLOG_STATE_UNKNOWN} sessions"
                check(
                    f"{what} with a backlog shows {line!r}",
                    browser.evaluate(
                        "(document.querySelector('.set-aside')?.textContent ?? '')"
                        f".startsWith({json.dumps(line)})"
                    ),
                )
            check_fits(browser, f"{what} with a backlog")

        check_wide(browser, snapshots)


def check_wide(browser: Browser, snapshots: dict[str, object]) -> None:
    """Every view with a whole owner's worth of data (`add_wide`), on a phone and at 1280 px.

    Each view is held to what the volume puts on it, so that none passes for being short, then
    measured: nothing reaches outside the screen and the page does not scroll sideways. On the
    overview the first screen is also held to still be the top of the page's content: the
    freshness banner, the counts and the start of the attention list, and every group of
    things worth a look that is longer than `OPEN_UP_TO` is folded, none of its rows on the
    page (W1). That last check is then shown to be one that can fail: one long group is
    opened, and it must no longer hold. The workstream cards start within two screens (W11).

    The pull requests view is held to its folds (`check_wide_pulls`), then the filters and
    the folds to the address (`check_wide_address`), and last the banner to a collection
    that could not read `WIDE_ERRORS` repos (`check_wide_errors`).
    """
    add_wide(snapshots)
    send(snapshots, "a whole owner's worth of data")
    repo = f"{WIDE_OWNER}/service-00"
    count = "document.querySelectorAll({}).length"
    views = {
        "the overview": (
            "",
            "document.querySelector('.cards .card')",
            {"'.cards .card'": WIDE_WORKSTREAMS, "'table tbody tr'": WIDE_REPOS},
        ),
        "the sessions view": (
            "sessions",
            "document.querySelector('.tree .row')",
            {"'.tree .row'": WIDE_SESSIONS + BACKLOG_SESSIONS},
        ),
        "the milestones view": (
            "milestones",
            "document.querySelector('.rows .row')",
            {"'.rows .row'": WIDE_MILESTONES},
        ),
        "the pull requests view": (
            "pulls",
            "document.querySelector('.rows .row')",
            # Folded (W11): its three groups, each with its first rows.
            {"'.summary li'": 3, "'.rows .row'": 3 * FOLD_FIRST},
        ),
        "the largest workstream": (
            f"workstreams/{repo}/100",
            "document.querySelector('.tree .row')",
            {"'.tree .row'": WIDE_LARGEST_TREE},
        ),
    }
    for width, height in WIDE_SCREENS:
        browser.screen(width, height)
        for what, (path, shown, least) in views.items():
            name = f"{what} with a whole owner's data at {width} px"
            browser.open(f"http://{ORIGIN}/#/{path}", shown)
            for selector, expected in least.items():
                found = browser.evaluate(count.format(selector))
                check(
                    f"{name} has {found} of {selector}, at least {expected}",
                    isinstance(found, int) and found >= expected,
                )
            if not path:
                check(
                    f"{name}: the attention list starts on the first screen",
                    browser.evaluate(
                        "document.querySelector('.attention').getBoundingClientRect().top"
                        f" < {height}"
                    )
                    is True,
                )
                check(
                    f"{name}: every group of the attention list that is longer than"
                    f" {OPEN_UP_TO} is folded, and there is one",
                    browser.evaluate(LONG_GROUPS_FOLDED) is True,
                )
                top = browser.evaluate(
                    "Math.round(document.querySelector('.cards').getBoundingClientRect().top"
                    " + scrollY)"
                )
                check(
                    f"{name}: the workstream cards start {top} px down, within two"
                    f" screens ({2 * height} px)",
                    isinstance(top, int) and 0 < top <= 2 * height,
                )
            if path == "pulls":
                check_wide_pulls(browser, name, height)
            check_fits(browser, name, width)
            if path == "pulls":
                browser.evaluate(OPEN_EVERY_FOLD)
                browser.wait(NO_FOLD_SHUT)
                rows = browser.evaluate(count.format("'.rows .row'"))
                expected = WIDE_OPEN_PULLS + WIDE_ENDED_PULLS + BACKLOG_PULLS
                check(
                    f"{name}: with every group shown in full it has {rows} rows, at least"
                    f" {expected}",
                    isinstance(rows, int) and rows >= expected,
                )
                check_fits(browser, f"{name}, every group shown in full", width)
            if not path:
                # The check above is one that can fail: with one long group opened, it does.
                browser.evaluate(
                    "document.querySelector("
                    "'.attention--watch button.fold[aria-expanded=\"false\"]').click()"
                )
                browser.wait("document.querySelector('.attention--watch .rows')")
                check(
                    f"{name}: with one long group opened, that check no longer holds",
                    browser.evaluate(LONG_GROUPS_FOLDED) is False,
                )
    check_wide_address(browser)
    check_wide_errors(browser, snapshots)


def check_wide_pulls(browser: Browser, name: str, height: int) -> None:
    """The pull requests view as it opens with a whole owner's data (W11): the first screen
    holds the group headings (the list of the groups, each with its count, above the foot of
    the screen), that list names the groups below it one for one, and the page holds a few
    rows a group, not the 1,100 the tally counts."""
    found = browser.evaluate(PULLS_FIRST_SCREEN)
    if not isinstance(found, dict):
        raise SystemExit("e2e: the pull requests view did not measure itself")
    print(f"  the pull requests view measured: {json.dumps(found)}", flush=True)
    check(
        f"{name}: the first screen holds the {found['groups']} group headings (the last"
        f" ends {found['bottom']} px down, above the screen's foot at {found['foot']} px)",
        found["groups"] >= 3 and 0 < found["bottom"] <= found["foot"] <= height,
    )
    check(
        f"{name}: the groups listed there are the groups below, one for one",
        found["named"] is True,
    )
    expected = WIDE_OPEN_PULLS + WIDE_ENDED_PULLS + BACKLOG_PULLS
    check(
        f"{name}: {found['rows']} rows are on the page of the {found['total']} the tally"
        f" counts, the rest behind {found['folds']} controls, one a group",
        found["total"] >= expected
        and found["rows"] == found["groups"] * FOLD_FIRST
        and found["folds"] == found["groups"],
    )
    said = browser.evaluate(
        "[...document.querySelectorAll('button.fold--rest')].map((fold) => fold.textContent)"
    )
    check(
        f"{name}: each control says how many more it shows: {said}",
        isinstance(said, list)
        and len(said) == found["groups"]
        and all(re.match(r"Show [0-9]+ more in ", str(words)) for words in said),
    )


def check_wide_address(browser: Browser) -> None:
    """Filters and folds live in the address (W12, W13), with a whole owner's data on a phone:
    a filtered view opens from its address alone, a filter that matches nothing says so and
    what it hides, a fold opened by a press is in the address and open again after a reload,
    and junk in the address is ignored. Each page is measured: none scrolls sideways."""
    repo = f"{WIDE_OWNER}%2Fservice-00"
    tally = "(document.querySelector('p.tally[role=\"status\"]')?.textContent ?? '')"
    row = "document.querySelector('.rows .row')"
    browser.screen(PHONE_PX, 800)
    filtered = {
        "the pull requests view filtered to a repo's merged ones": (
            f"pulls?repo={repo}&state=merged",
            row,
            r"^[1-9][0-9]* of [0-9]+ pull requests match(es)? the filters, which hide [1-9]",
        ),
        "the pull requests view filtered by words in a title": (
            "pulls?q=service+change+1&checks=passing&review=approved",
            row,
            r"^[1-9][0-9]* of [0-9]+ pull requests match(es)? the filters, which hide [1-9]",
        ),
        "the pull requests view with junk in its address": (
            "pulls?state=sleeping&open=nothing&shut=&%%=%&q=",
            row,
            r"^[1-9][0-9]* pull requests$",
        ),
        "the milestones view filtered to a repo's open ones": (
            f"milestones?repo={repo}&state=open",
            row,
            r"^[1-9][0-9]* of [0-9]+ milestones match(es)? the filters, which hide [1-9]",
        ),
        "the overview filtered to one rule": (
            "?rule=pr-ready",
            "document.querySelector('.attention .group')",
            r"^Showing [1-9][0-9]* of [0-9]+ items, under the rule Ready to merge\.",
        ),
    }
    for what, (path, shown, pattern) in filtered.items():
        browser.open(f"http://{ORIGIN}/#/{path}", shown)
        said = browser.evaluate(tally)
        check(
            f"{what} says {str(said)[:70]!r}",
            isinstance(said, str) and re.search(pattern, said) is not None,
        )
        check_fits(browser, what)
    nothing = {
        "the pull requests view": ("pulls?q=no-such-pull-request", "pull request"),
        "the milestones view": ("milestones?repo=hooli%2Fnowhere", "milestone"),
    }
    for what, (path, noun) in nothing.items():
        name = f"{what} under a filter that matches nothing"
        browser.open(f"http://{ORIGIN}/#/{path}", "document.querySelector('main .empty')")
        said = browser.evaluate("document.querySelector('main .empty').textContent")
        check(
            f"{name} says so, and what is hidden: {str(said)[:90]!r}",
            isinstance(said, str)
            and re.match(
                rf"No {noun} matches these filters: they hide all [0-9]+ {noun}s\."
                rf".*Show every {noun}$",
                said,
            )
            is not None,
        )
        check_fits(browser, name)

    # A fold: opened by a press, written to the address, and open again after a reload.
    browser.open(f"http://{ORIGIN}/#/pulls?state=merged", row)
    browser.evaluate("document.querySelector('button.fold--rest').click()")
    browser.wait("location.hash.includes('open=done')")
    address = browser.evaluate("location.href")
    check(
        f"a press on a fold is written to the address: {address}",
        isinstance(address, str) and address.endswith("#/pulls?state=merged&open=done"),
    )
    browser.open(str(address), row)
    rows = browser.evaluate("document.querySelectorAll('.rows .row').length")
    check(
        f"opened again from that address the group is still open: {rows} rows, at"
        f" least {WIDE_ENDED_PULLS}",
        isinstance(rows, int) and rows >= WIDE_ENDED_PULLS,
    )
    check_wide_fold_back(browser)


# The view's first group shown in full and scrolled to its end, as the reader who read it all
# has it; then, after the button there is pressed, where the group is on the screen and where
# focus is. The first group, with the others under it: the page stays far longer than the
# screen when it folds, so nothing but the app brings the group back into view.
FIRST_GROUP_ROWS = "document.querySelector('.folded').querySelectorAll('.row').length"
TO_THE_GROUPS_END = """
(() => {
  const group = document.querySelector('.folded');
  const under = group.querySelector('.folded-under button');
  under.scrollIntoView({ block: 'center' });
  under.focus({ preventScroll: true });
  return {
    buttons: group.querySelectorAll('button.fold--rest').length,
    rows: group.querySelectorAll('.row').length,
    scrolled: Math.round(scrollY),
  };
})()
"""
AFTER_FOLDING_BACK = """
(() => {
  const group = document.querySelector('.folded').closest('section').getBoundingClientRect();
  const nav = document.querySelector('.top nav');
  const fixed = getComputedStyle(nav).position === 'fixed';
  const focused = document.activeElement;
  const button = focused.getBoundingClientRect();
  return {
    top: Math.round(group.top),
    foot: Math.round(fixed ? nav.getBoundingClientRect().top : innerHeight),
    scrolled: Math.round(scrollY),
    focused: focused.matches('.folded button.fold--rest') ? focused.textContent : null,
    button: [Math.round(button.top), Math.round(button.bottom)],
    rows: document.querySelector('.folded').querySelectorAll('.row').length,
    tall: document.documentElement.scrollHeight,
  };
})()
"""
# Where focus is once the first group is opened by its one button: on the upper of its two.
AFTER_OPENING = """
(() => {
  const buttons = [...document.querySelector('.folded').querySelectorAll('button.fold--rest')];
  return { buttons: buttons.length, focused: buttons.indexOf(document.activeElement) };
})()
"""


def fold_back(browser: Browser, how: str) -> None:
    """Press the focused button of the first group, shown in full, and hold what is left: the
    group's three rows, with focus on its one button and that button on the screen (above
    the phone's navigation), in a page still much taller than the screen."""
    browser.evaluate("document.activeElement.click()")
    browser.wait("location.hash.includes('shut=')")
    browser.wait(f"{FIRST_GROUP_ROWS} === {FOLD_FIRST}")
    after = browser.evaluate(AFTER_FOLDING_BACK)
    if not isinstance(after, dict) or not isinstance(after["button"], list):
        raise SystemExit("e2e: the folded group did not measure itself")
    print(f"  folded back {how}, the group measured: {json.dumps(after)}", flush=True)
    top, bottom = after["button"]
    check(
        f"folded back {how}, the group is {after['rows']} rows, focus is on"
        f" {after['focused']!r} and that button is on the screen ({top} to {bottom} px, above"
        f" the foot at {after['foot']} px), the group starting {after['top']} px from its top",
        isinstance(after["focused"], str)
        and after["focused"].startswith("Show ")
        and 0 <= top < bottom <= after["foot"]
        and after["top"] <= 8
        and after["rows"] == FOLD_FIRST
        and after["tall"] > 1600,
    )


def check_wide_fold_back(browser: Browser) -> None:
    """A long group opened and folded back (W11), on a phone. Opened by its one button, focus
    is on the same button above the rows, so the keyboard goes on into them. Folded back from
    there, or from the button at its end after scrolling through its rows, the reader is left
    at that group with focus on its button and the button on the screen, not at whatever
    else is that far down the page, and not with focus below the screen's foot."""
    browser.open(f"http://{ORIGIN}/#/pulls", "document.querySelector('.rows .row')")
    opening = (
        "(() => { const button = document.querySelector('.folded button.fold--rest');"
        " button.focus(); button.click(); })()"
    )
    browser.evaluate(opening)
    browser.wait(f"{FIRST_GROUP_ROWS} > {FOLD_FIRST}")
    opened = browser.evaluate(AFTER_OPENING)
    check(
        f"opened by its one button, the first group has two and focus is on the upper: {opened}",
        opened == {"buttons": 2, "focused": 0},
    )
    fold_back(browser, "from the button above its rows")
    browser.evaluate(opening)
    browser.wait(f"{FIRST_GROUP_ROWS} > {FOLD_FIRST}")
    before = browser.evaluate(TO_THE_GROUPS_END)
    if not isinstance(before, dict):
        raise SystemExit("e2e: the open group did not measure itself")
    check(
        f"shown in full, the first group has its button above its {before['rows']} rows and"
        f" under them, and the one under them is {before['scrolled']} px down",
        before["buttons"] == 2 and before["scrolled"] > 1600,
    )
    fold_back(browser, "from the button at its end")


def check_wide_errors(browser: Browser, snapshots: dict[str, object]) -> None:
    """The banner with a collection that could not read `WIDE_ERRORS` repos (W11), on a phone:
    the first `ERRORS_FIRST` are listed and the rest are behind one control that says how
    many more, on every view; the pull requests view's first screen still holds its group
    headings under it; a press lists them all, and the page still does not scroll sideways."""
    github = snapshots["github"]
    if not isinstance(github, dict):
        raise TypeError("the github snapshot is not a JSON object")
    github["complete"] = False
    github["errors"] = [
        {
            "target": f"{WIDE_OWNER}/service-{number:02}",
            "message": "GitHub answered HTTP 502 to the pull requests query",
        }
        for number in range(WIDE_ERRORS)
    ]
    send(snapshots, f"a partial collection with {WIDE_ERRORS} errors")
    # GitHub's cell is the banner's first: the sessions source has an error of its own.
    listed_now = "document.querySelector('.source-errors').children.length"
    control = "document.querySelector('.freshness button.fold')"
    browser.screen(PHONE_PX, 800)
    for what, path in {"the overview": "", "the pull requests view": "pulls"}.items():
        name = f"{what} after a collection with {WIDE_ERRORS} errors"
        browser.open(f"http://{ORIGIN}/#/{path}", control)
        shown = browser.evaluate(listed_now)
        said = browser.evaluate(f"{control}.textContent")
        check(
            f"{name}: the banner lists {shown} of them, and one control says {said!r}",
            shown == ERRORS_FIRST
            and isinstance(said, str)
            and said.startswith(f"Show {WIDE_ERRORS - ERRORS_FIRST} more"),
        )
        check_fits(browser, name)
    # The banner is at its tallest here, folded: the list of the groups is still on the
    # first screen (it stands above the filters).
    found = browser.evaluate(PULLS_FIRST_SCREEN)
    if not isinstance(found, dict):
        raise SystemExit("e2e: the pull requests view did not measure itself")
    check(
        f"under that banner the first screen still holds the {found['groups']} group"
        f" headings (the last ends {found['bottom']} px down, above the screen's foot at"
        f" {found['foot']} px)",
        found["groups"] >= 3 and 0 < found["bottom"] <= found["foot"] <= 800,
    )
    browser.evaluate(f"{control}.click()")
    browser.wait(f"{listed_now} === {WIDE_ERRORS}")
    check(
        f"pressed, it lists all {WIDE_ERRORS}, and the address says so",
        browser.evaluate("location.hash") == "#/pulls?show=github-errors",
    )
    check_fits(browser, f"the pull requests view with all {WIDE_ERRORS} errors listed")


# --- the collector service (design D20): everything below is its own, down to `main`.

COLLECTOR_SERVICES = ("github-fake", "egress", "collector")
# Invented owners, and invented tokens in the shape of a fine-grained one, in an invented
# 1Password Environment: the fake `op` hands the writer whatever the test last said it holds.
COLLECTOR_CONFIG = """
[github]
owners = ["acme", "initech"]
interval_s = 1
rate_limit_floor = 0

[github.tokens]
environment_name = "example-mission-control"

[github.tokens.variables]
acme = "GITHUB_TOKEN_ACME"
initech = "GITHUB_TOKEN_INITECH"
"""
VARIABLES = {"acme": "GITHUB_TOKEN_ACME", "initech": "GITHUB_TOKEN_INITECH"}
TOKENS = {
    "acme first": "github_pat_" + "A1" * 30,
    "acme second": "github_pat_" + "A2" * 30,
    "initech first": "github_pat_" + "B1" * 30,
    "initech unknown": "github_pat_" + "B9" * 30,
}
# What `local/collector.py` asks of the 1Password command line, and no more: its version, the
# Environments by name, and a command run with one Environment's variables in its environment.
FAKE_OP = """#!{python}
import json, os, pathlib, subprocess, sys
held = json.loads(pathlib.Path({held!r}).read_text())
argv = sys.argv[1:]
if argv == ["--version"]:
    print("2.41.0")
elif argv == ["environment", "list", "--format=json"]:
    print(json.dumps([{{"id": "exampleenvironmentid000001", "name": "example-mission-control"}}]))
elif argv[:4] == ["run", "--environment", "exampleenvironmentid000001", "--"]:
    print("op: loaded", json.dumps(held), flush=True)
    sys.exit(subprocess.run(argv[4:], env={{**os.environ, **held}}, check=False).returncode)
else:
    sys.exit("[ERROR] not a command this op has")
"""
# Every variable the collector's container is given beyond its image's own, by name: paths and
# addresses. One more (a credential handed over in a variable, say) fails the test.
COLLECTOR_ENVIRONMENT = {
    "APP_MISSION_CONTROL_COLLECTOR_CONFIG",
    "APP_MISSION_CONTROL_COLLECTOR_APP_URL",
    "APP_MISSION_CONTROL_COLLECTOR_APP_VIA",
    "APP_MISSION_CONTROL_COLLECTOR_GITHUB_TOKENS_DIR",
    "APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_URL",
    "APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_PLAIN_HTTP_FOR_TESTS",
}
REFUSED = (
    "GitHub refused the token for this owner (HTTP 401): it has expired or been revoked, "
    "or is not a token"
)
MISSING = "no token for this owner: the token directory has no file named after it"
# Run inside the fake's container: tell it which tokens it accepts, or ask what it was sent.
FAKE_CONTROL = """
import json, sys, urllib.request
spec = sys.stdin.read()
request = urllib.request.Request(
    "http://127.0.0.1:8080" + sys.argv[1], data=spec.encode() if spec else None
)
print(urllib.request.urlopen(request, timeout=10).read().decode())
"""
# Run inside the collector's container: how many certificate authorities its GitHub client
# trusts. The test's GitHub speaks plain HTTP, so this is all that shows the image can verify
# the real one: with none, every request to GitHub would fail.
CA_STORE = """
from app_mission_control.modules.collector.adapters.github_api import tls_context
print(tls_context().cert_store_stats()["x509_ca"])
"""
# Run inside the collector's container: what it can reach. Nothing here leaves the machine.
# A connection to a container on the other network (the egress service's address there, handed
# in) must fail: the collector's network has no route to it. The proxy must refuse every
# target that is not on its allowlist, and any method but CONNECT, before it connects anywhere.
REACH = """
import json, socket, sys
def direct(address):
    try:
        socket.create_connection((address, 3128), timeout=5).close()
    except OSError as error:
        return type(error).__name__
    return "connected"
def through(head):
    with socket.create_connection(("egress", 3128), timeout=30) as proxy:
        proxy.settimeout(30)
        proxy.sendall(head.encode() + b"\\r\\n\\r\\n")
        return proxy.recv(64).decode().split(" ")[1]
print(json.dumps({
    "other network": direct(sys.argv[1]),
    "own network": direct("egress"),
    "other host": through("CONNECT example.com:443 HTTP/1.1"),
    "the app": through("CONNECT app:8000 HTTP/1.1"),
    "plain": through("CONNECT api.github.com:80 HTTP/1.1"),
    "not a tunnel": through("POST api.github.com:443 HTTP/1.1"),
}))
"""


COLLECTOR_STEP_S = 300


def bounded(*args: str, stdin: str | None = None) -> str:
    """`docker compose` on the test's project with its optional services' profiles on; its stdout.

    Every such step has an end: it is given no terminal to ask on (an empty stdin, unless the
    step has input of its own) and `COLLECTOR_STEP_S` seconds, after which what it wrote is
    shown and the test fails, where a step that waited for ever would only be cancelled.
    """
    command = [*COMPOSE, "--profile", "collector", "--profile", "system", *args]
    try:
        done = subprocess.run(
            command,
            input=stdin if stdin is not None else "",
            env=ENVIRONMENT,
            capture_output=True,
            text=True,
            check=False,
            timeout=COLLECTOR_STEP_S,
        )
    except subprocess.TimeoutExpired as late:
        for written in (late.stdout, late.stderr):
            if written:
                sys.stderr.write(
                    written if isinstance(written, str) else written.decode(errors="replace")
                )
        raise SystemExit(
            f"e2e: docker compose {' '.join(args[:3])} did not end in {COLLECTOR_STEP_S} s"
        ) from None
    if done.returncode != 0:
        sys.stderr.write(done.stdout + done.stderr)
        raise SystemExit(
            f"e2e: docker compose {' '.join(args[:3])} failed ({done.returncode})"
        )
    return done.stdout


def collector_tokens(held: dict[str, str]) -> None:
    """`make collector-tokens`, as the host runs it, over a fake `op` that holds `held`."""
    (COLLECTOR_FILES / "op.json").write_text(
        json.dumps({VARIABLES[owner]: TOKENS[name] for owner, name in held.items()})
    )
    done = subprocess.run(
        [sys.executable, str(ROOT / "local" / "collector.py"), "tokens"],
        env={
            **ENVIRONMENT,
            "PATH": f"{COLLECTOR_FILES / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "APP_MISSION_CONTROL_COLLECTOR_CONFIG": str(
                COLLECTOR_FILES / "config" / "collector.toml"
            ),
        },
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=COLLECTOR_STEP_S,
    )
    said = done.stdout + done.stderr
    check(
        f"collector-tokens writes {len(held)} token(s) and prints none",
        done.returncode == 0 and not any(token in said for token in TOKENS.values()),
    )


def fake_github(path: str, document: object = None) -> dict[str, object]:
    """One control request to the invented GitHub, made inside its own container."""
    spec = "" if document is None else json.dumps(document)
    answer = bounded(
        "exec", "--no-TTY", "github-fake", "python", "-c", FAKE_CONTROL, path, stdin=spec
    )
    return json.loads(answer)


def accept(*names: str) -> None:
    """Tell the invented GitHub which tokens are good from now on, and forget what it saw."""
    valid = {
        TOKENS[name]: {"owner": name.split(" ")[0], "name": name} for name in names
    }
    fake_github("/_control", {"valid": valid})


def github_status() -> dict[str, object]:
    """What the app says of its GitHub snapshot (`GET /api/snapshots`)."""
    sources = request("GET", "/api/snapshots").json()["sources"]
    assert isinstance(sources, list)
    return next(source for source in sources if source["source"] == "github")


def awaited(what: str, found, seconds: int = 90) -> None:
    """Wait until `found()` is true: the collector works on its own clock, not the test's."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found():
            check(what, True)
            return
        time.sleep(1)
    check(what, False)


def inspected(service: str) -> dict[str, object]:
    container = bounded("ps", "--quiet", service).strip()
    done = subprocess.run(
        ["docker", "inspect", container], capture_output=True, text=True, check=True
    )
    (details,) = json.loads(done.stdout)
    return details


def environment_names(service: str) -> set[str]:
    """The variables a service's container was given beyond those its image sets itself."""
    details = inspected(service)
    done = subprocess.run(
        ["docker", "image", "inspect", details["Image"]],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        timeout=COLLECTOR_STEP_S,
    )
    (image,) = json.loads(done.stdout)
    of_the_image = {entry.split("=", 1)[0] for entry in image["Config"]["Env"] or []}
    given = {entry.split("=", 1)[0] for entry in details["Config"]["Env"] or []}
    return given - of_the_image


def check_collector_containers() -> None:
    """Who holds what: the tokens are in the collector's mount, and nowhere else at all."""
    app = inspected("app")
    check(
        "the app's one mount is still the snapshots volume",
        {mount["Destination"]: mount["Type"] for mount in app["Mounts"]}
        == {"/data/snapshots": "volume"},
    )
    names = [entry.split("=", 1)[0] for entry in app["Config"]["Env"]]
    check(
        "the app's environment still names no credential",
        not [
            name
            for name in names
            if CREDENTIAL.search(name) or name.startswith(("GH_", "GITHUB"))
        ],
    )
    collector = inspected("collector")
    mounts = {
        mount["Destination"]: (mount["Type"], mount["RW"]) for mount in collector["Mounts"]
    }
    check(
        "the collector's mounts are its config and token directories, both read-only",
        mounts == {"/config": ("bind", False), "/run/github-tokens": ("bind", False)},
    )
    for service, expected in (
        ("collector", COLLECTOR_ENVIRONMENT),
        ("egress", set()),
        ("github-fake", set()),
    ):
        given = environment_names(service)
        check(
            f"{service} is given exactly the variables this test expects, by name "
            f"({len(expected)}), and no other",
            given == expected,
        )
    networks = {
        service: sorted(inspected(service)["NetworkSettings"]["Networks"])
        for service in ("app", *COLLECTOR_SERVICES)
    }
    check(
        "the collector is on the internal network alone; the egress service is the way out",
        networks["collector"] == [f"{PROJECT}_collect"]
        and networks["github-fake"] == [f"{PROJECT}_collect"]
        and networks["egress"] == [f"{PROJECT}_collect", f"{PROJECT}_default"]
        and networks["app"]
        == [f"{PROJECT}_collect", f"{PROJECT}_default", f"{PROJECT}_system"],
    )
    for service in COLLECTOR_SERVICES:
        details = inspected(service)
        check(
            f"{service} publishes no port",
            not details["HostConfig"]["PortBindings"],
        )
        check(
            f"no token is anywhere in what Docker knows of {service} (environment, command, labels)",
            not any(token in json.dumps(details) for token in TOKENS.values()),
        )
    check(
        "nor in what Docker knows of the app",
        not any(token in json.dumps(app) for token in TOKENS.values()),
    )


def check_collector() -> None:
    """The collector service: collects by itself, token by owner, rotation, a bad token, egress."""
    print("e2e: the collector service, against an invented GitHub", flush=True)
    shutil.rmtree(COLLECTOR_FILES, ignore_errors=True)
    for part in ("config", "tokens", "bin"):
        (COLLECTOR_FILES / part).mkdir(parents=True)
    (COLLECTOR_FILES / "config" / "collector.toml").write_text(COLLECTOR_CONFIG)
    op = COLLECTOR_FILES / "bin" / "op"
    op.write_text(
        FAKE_OP.format(python=sys.executable, held=str(COLLECTOR_FILES / "op.json"))
    )
    op.chmod(0o755)
    collector_tokens({"acme": "acme first", "initech": "initech first"})
    check(
        "each token file is the owner's alone to read (0600, in a 0700 directory)",
        all(
            (COLLECTOR_FILES / "tokens" / owner).stat().st_mode & 0o777 == 0o600
            for owner in VARIABLES
        )
        and (COLLECTOR_FILES / "tokens").stat().st_mode & 0o777 == 0o700,
    )

    bounded("up", "--detach", "github-fake", "egress")
    for service in ("github-fake", "egress"):
        bounded("exec", "--detach", service, "python", "-c", REAPER, LIFETIME_S)
    def answers() -> bool:
        # Asked directly, not through `bounded`: it fails until the fake listens. Its stdin
        # is closed, because the script inside reads it to its end.
        return (
            subprocess.run(
                [*COMPOSE, "--profile", "collector", "exec", "--no-TTY", "github-fake",
                 "python", "-c", FAKE_CONTROL, "/_seen"],
                env=ENVIRONMENT,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                timeout=60,
            ).returncode
            == 0
        )

    awaited("the invented GitHub answers", answers)
    accept("acme first", "initech first")
    bounded("up", "--detach", "collector")
    bounded("exec", "--detach", "collector", "python", "-c", REAPER, LIFETIME_S)

    def collected(repos: int, complete: bool) -> bool:
        status = github_status()
        counts = status["counts"]
        assert isinstance(counts, dict)
        return (
            status["state"] == "reported"
            and counts.get("repos") == repos
            and status["complete"] is complete
        )

    def tokens_seen() -> set[object]:
        return {entry["token"] for entry in listed(fake_github("/_seen"), "requests")}

    awaited(
        "with no host process, the service collects both owners' repos and the app stores them, complete",
        lambda: collected(4, True),
    )
    first = github_status()["collected_at"]
    awaited(
        "and again on its interval: a later snapshot arrives by itself",
        lambda: github_status()["collected_at"] != first,
    )
    asked = [entry for entry in listed(fake_github("/_seen"), "requests") if entry["asked"]]
    check(
        "every query about an owner was sent with that owner's token, and no other",
        asked
        and all(entry["token_owner"] == entry["asked"] for entry in asked)
        and {entry["asked"] for entry in asked} == {"acme", "initech"},
    )
    check_collector_containers()
    started = inspected("collector")["State"]["StartedAt"]

    # A token replaced on disk (a rename, as `make collector-tokens` and a minter do it).
    collector_tokens({"acme": "acme second", "initech": "initech first"})
    accept("acme second", "initech first")  # the first is revoked, and what was seen forgotten
    awaited(
        "a token replaced on disk is the one sent from then on",
        lambda: "acme second" in tokens_seen() and collected(4, True),
    )
    check(
        "with no restart of the collector",
        inspected("collector")["State"]["StartedAt"] == started
        and inspected("collector")["RestartCount"] == 0,
    )

    # A token GitHub refuses: that owner's part fails in fixed words, the other's is kept.
    collector_tokens({"acme": "acme second", "initech": "initech unknown"})

    def refused(words: str) -> bool:
        status = github_status()
        return collected(2, False) and status["errors"] == [
            {"target": "initech", "message": f"repos: {words}"}
        ]

    awaited(
        "a token GitHub refuses makes its owner's part fail in fixed words; the other owner's is still collected",
        lambda: refused(REFUSED),
    )
    (COLLECTOR_FILES / "tokens" / "initech").unlink()
    awaited(
        "a token file that is gone is said so, in fixed words",
        lambda: refused(MISSING),
    )
    collector_tokens({"acme": "acme second", "initech": "initech first"})
    awaited(
        "and once a good token is back the snapshot is complete again",
        lambda: collected(4, True),
    )
    check(
        "still with no restart",
        inspected("collector")["State"]["StartedAt"] == started,
    )

    said = bounded("logs", "--no-color")
    check(
        "no token is in any container's log",
        "github_token_refused" in said
        and not any(token in said for token in TOKENS.values()),
    )
    check(
        "nor in what the app stored or answers",
        not any(
            token in request("GET", path).text
            for path in ("/api/snapshots", "/api/workstreams/overview")
            for token in TOKENS.values()
        ),
    )
    authorities = bounded(
        "exec", "--no-TTY", "collector", "python", "-c", CA_STORE
    ).strip()
    check(
        "the collector's client has certificate authorities to check GitHub's certificate "
        f"against, in an image that has none of its own ({authorities})",
        int(authorities) > 100,
    )
    outside = inspected("egress")["NetworkSettings"]["Networks"][f"{PROJECT}_default"][
        "IPAddress"
    ]
    reach = json.loads(
        bounded("exec", "--no-TTY", "collector", "python", "-c", REACH, outside)
    )
    check(
        "the collector cannot connect to an address on the other network "
        f"({reach['other network']}), though it can to the same service on its own",
        reach["other network"] != "connected" and reach["own network"] == "connected",
    )
    check(
        "the egress service refuses a tunnel to anything but GitHub's API, and anything "
        "that is not a tunnel (403 each), connecting nowhere",
        [reach[what] for what in ("other host", "the app", "plain", "not a tunnel")]
        == ["403"] * 4,
    )
    bounded("rm", "--stop", "--force", *COLLECTOR_SERVICES)
    shutil.rmtree(COLLECTOR_FILES, ignore_errors=True)


# --- the system service (design D21), against the invented Mac of local/mac_fake/.

SYSTEM_SERVICES = ("mac-fake", "system-egress", "system")
SYSTEM_CONFIG = """
[system]
user = "app"
interval_s = 1
"""
SYSTEM_ENVIRONMENT = {
    "APP_MISSION_CONTROL_COLLECTOR_CONFIG",
    "APP_MISSION_CONTROL_COLLECTOR_APP_URL",
    "APP_MISSION_CONTROL_COLLECTOR_APP_VIA",
    "APP_MISSION_CONTROL_COLLECTOR_SYSTEM_SSH_DIR",
    "APP_MISSION_CONTROL_COLLECTOR_SYSTEM_PROXY",
}
# Run inside the system service's container, with the ssh command the source itself builds: what
# the key gets for the shipped probe, for one with a byte more, and for a command of its own.
KEY_ALLOWS = """
import json, os, pathlib, subprocess
from app_mission_control.modules.collector.adapters.system import PROBE, ssh_command
from app_mission_control.modules.collector.domain.system_config import SystemConfig
command = ssh_command(
    SystemConfig(user="app"),
    pathlib.Path(os.environ["APP_MISSION_CONTROL_COLLECTOR_SYSTEM_SSH_DIR"]),
    os.environ["APP_MISSION_CONTROL_COLLECTOR_SYSTEM_PROXY"],
)
def run(argv, sent):
    done = subprocess.run(argv, input=sent, capture_output=True, timeout=60)
    return [done.returncode, done.stdout.decode()[:12], done.stderr.decode().strip()]
probe = PROBE.read_bytes()
print(json.dumps({
    "the probe": run(command, probe),
    "a byte more": run(command, probe + b" "),
    "a command": run([*command[:-1], "echo mine"], b""),
}))
"""
# Run inside a container: whether it can open the SSH port, by itself or through the proxy.
SYSTEM_REACH = """
import json, socket
def opened(host, port, head=None):
    try:
        with socket.create_connection((host, port), timeout=5) as there:
            if head is None:
                return "connected"
            there.settimeout(30)
            there.sendall(head.encode() + b"\\r\\n\\r\\n")
            return there.recv(64).decode().split(" ")[1]
    except OSError as error:
        return type(error).__name__
print(json.dumps({
    "the Mac": opened("host.docker.internal", 22),
    "the way out": opened("system-egress", 3128),
    "GitHub": opened("system-egress", 3128, "CONNECT api.github.com:443 HTTP/1.1"),
    "another port": opened("system-egress", 3128, "CONNECT host.docker.internal:80 HTTP/1.1"),
}))
"""


def authorize(probe: str) -> None:
    """Put the real `make system-authorized-key` line in the invented Mac, for `probe`'s hash."""
    key = bounded("exec", "--no-TTY", "mac-fake", "cat", "/keys/id_ed25519.pub")
    line = subprocess.run(
        [sys.executable, str(ROOT / "local" / "system.py"), "authorize"],
        env={**ENVIRONMENT, "PUBLIC_KEY": key},
        capture_output=True,
        text=True,
        check=True,
        timeout=COLLECTOR_STEP_S,
    ).stdout
    if probe == "another":
        line = re.sub(r"!='[0-9a-f]{64}'", f"!='{'0' * 64}'", line)
    bounded(
        "exec", "--no-TTY", "mac-fake", "sh", "-c", "cat >/home/app/.ssh/authorized_keys",
        stdin=line,
    )  # fmt: skip


def check_system() -> None:
    """The system service: over real SSH, through its real egress service, with the real probe."""
    print("e2e: the system service, against an invented Mac", flush=True)
    shutil.rmtree(COLLECTOR_FILES, ignore_errors=True)
    (COLLECTOR_FILES / "config").mkdir(parents=True)
    (COLLECTOR_FILES / "config" / "collector.toml").write_text(SYSTEM_CONFIG)
    bounded("build", "mac-fake")
    bounded("up", "--detach", "mac-fake", "system-egress")
    for service in ("mac-fake", "system-egress"):
        bounded("exec", "--detach", service, "python", "-c", REAPER, LIFETIME_S)
    awaited(
        "the invented Mac has its keys",
        lambda: "known_hosts" in bounded("exec", "--no-TTY", "mac-fake", "ls", "/keys"),
    )

    def measured() -> dict[str, object]:
        sources = listed(request("GET", "/api/snapshots").json(), "sources")
        return next(source for source in sources if source["source"] == "system")

    before = measured()["collected_at"]
    authorize("another")
    bounded("up", "--detach", "system")
    bounded("exec", "--detach", "system", "python", "-c", REAPER, LIFETIME_S)
    awaited(
        "a Mac whose line is for another probe refuses this one, and the log says what to do",
        lambda: "the Mac refused the probe" in bounded("logs", "--no-color", "system"),
    )
    check(
        "and nothing was sent: the app keeps its last measurement",
        measured()["collected_at"] == before,
    )
    authorize("shipped")
    awaited(
        "with the line for this probe, a measurement arrives by itself",
        lambda: measured()["collected_at"] != before,
    )
    first = measured()["collected_at"]
    awaited("and again on its interval", lambda: measured()["collected_at"] != first)

    answer = request("GET", "/api/workstreams/system").json()
    view = at(answer, "system")
    check(
        "the Mac's numbers are what its tools printed",
        at(view, "machine", "cpu_percent") == 42.5
        and at(view, "machine", "swap_used_bytes") == 1024.5 * 1024**2,
    )
    rows = {row["session_id"]: row for row in listed(view, "sessions")}
    lead, tests = (f"{digit * 8}-{digit * 4}-4{digit * 3}-8{digit * 3}-{digit * 12}" for digit in "12")
    check(
        "each process counts once, for its nearest session, and the rest is the rest",
        {name: (row["memory_bytes"], row["processes"]) for name, row in rows.items()}
        == {lead: (1000 * 1024**2, 2), tests: (640 * 1024**2, 2)}
        and at(view, "other", "processes") == 3,
    )
    check(
        "and each session has its name from the sessions source",
        rows[lead]["name"] == "guidance-lead" and rows[tests]["name"] == "guidance-tests",
    )

    allows = json.loads(
        bounded("exec", "--no-TTY", "system", "python", "-c", KEY_ALLOWS)
    )
    check(
        f"the key runs the shipped probe, and refuses one with a byte more and a command: {allows}",
        allows["the probe"][:2] == [0, '{"probe": 1,']
        and allows["a byte more"] == [1, "", "refused"]
        and allows["a command"] == [1, "", "refused"],
    )
    mounts = {
        mount["Destination"]: mount["RW"] for mount in inspected("system")["Mounts"]
    }
    check(
        "the service's mounts are its config and its SSH directory, both read-only",
        mounts == {"/config": False, "/run/system-ssh": False},
    )
    check(
        "the app has neither: its one mount is still the snapshots volume",
        [mount["Destination"] for mount in inspected("app")["Mounts"]]
        == ["/data/snapshots"],
    )
    check(
        "the service is given exactly the variables this test expects, by name",
        environment_names("system") == SYSTEM_ENVIRONMENT
        and environment_names("system-egress") == set(),
    )
    for service in ("system", "system-egress"):
        details = inspected(service)
        check(
            f"{service} publishes no port, writes nothing and has no capability",
            not details["HostConfig"]["PortBindings"]
            and details["HostConfig"]["ReadonlyRootfs"]
            and details["HostConfig"]["CapDrop"] == ["ALL"],
        )
    from_system, from_app = (
        json.loads(bounded("exec", "--no-TTY", service, "python", "-c", SYSTEM_REACH))
        for service in ("system", "app")
    )
    check(
        f"the service reaches the Mac through its way out alone, and nothing else by it: {from_system}",
        from_system["the Mac"] != "connected"
        and from_system["the way out"] == "connected"
        and from_system["GitHub"] == from_system["another port"] == "403",
    )
    check(
        f"the app cannot reach that way out: {from_app}",
        from_app["the way out"] != "connected",
    )
    bounded("rm", "--stop", "--force", *SYSTEM_SERVICES)
    shutil.rmtree(COLLECTOR_FILES, ignore_errors=True)


def main() -> None:
    """Build, start, check, restart, check, and always remove what was made."""
    down = (
        "--profile",
        "collector",
        "--profile",
        "system",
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
        check_narrow_screen()
        print("e2e: restarting it: the volume keeps the snapshots", flush=True)
        compose("down")
        start()
        check_timer()
        check(
            "every source is still reported",
            reported() == ["reported"] * len(SOURCES),
        )
        check(
            "and the overview still answers",
            request("GET", "/api/workstreams/overview").json()["counts"],
        )
        check_collector()
        check_system()
    except BaseException:
        sys.stderr.write(
            compose(
                "--profile", "collector", "--profile", "system",
                "logs", "--no-color", "--tail", "50",
            )
        )
        raise
    finally:
        compose(*down)
    print("e2e: passed")


if __name__ == "__main__":
    main()
