"""The collector service's GitHub client: ``gh api`` commands answered over HTTPS, by token.

GitHub is ``httpx2.MockTransport`` here. Where a whole cycle is collected it is the ``gh``
double of the source's own tests (``github_fake.py``) behind that transport, so the same
answers build the same snapshot through either runner. Every owner, repo and token is invented.
"""

import asyncio
import json
import shutil
import ssl
import subprocess
from collections.abc import AsyncGenerator, Callable, Coroutine, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import pytest
from structlog.testing import capture_logs

from app_mission_control.modules.collector.adapters import github_api
from app_mission_control.modules.collector.adapters.egress import (
    EgressProxy,
    allowed,
)
from app_mission_control.modules.collector.adapters.github import (
    GH_API,
    REST_GET,
    build_source,
)
from app_mission_control.modules.collector.adapters.github_api import (
    GithubApiRunner,
)
from app_mission_control.modules.collector.adapters.github_gh import (
    MISSING_FILE,
    NO_TOKENS,
    NOT_FOUND,
    RATE_LIMITED,
    REFUSED,
    REFUSED_BY_GITHUB,
    UNREACHABLE,
    UNREADABLE_ANSWER,
    UNREADABLE_FILE,
    failure,
    server_error,
)
from app_mission_control.modules.collector.adapters.github_tokens import (
    TokenDirectory,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    SourceError,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
)
from tests.conftest import FixedClock, Json, example
from tests.modules.collector.github_fake import (
    FakeGh,
    owner_repos,
    rate_limit,
    recorded,
    repo_node,
)

API = "https://api.github.example"
ACME = "github_pat_" + "Ac" * 30
ACME_NEXT = "github_pat_" + "An" * 30
INITECH = "github_pat_" + "In" * 30
TOKENS = (ACME, ACME_NEXT, INITECH)
GRAPHQL = (*GH_API, "graphql", "-f")

type Handler = (
    Callable[[httpx2.Request], httpx2.Response]
    | Callable[[httpx2.Request], Coroutine[None, None, httpx2.Response]]
)


class Host:
    """The runner the API runner wraps: it records what it is handed, and answers nothing else."""

    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        del timeout_s
        self.commands.append(tuple(argv))
        return CommandResult(returncode=0, stdout="from the host", stderr="")


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    (tmp_path / "acme").write_text(f"{ACME}\n")
    (tmp_path / "initech").write_text(f"{INITECH}\n")
    return tmp_path


def runner(directory: Path, handler: Handler, host: Host | None = None) -> GithubApiRunner:
    return GithubApiRunner(
        tokens=TokenDirectory(directory),
        api_url=f"{API}/",
        fallback=host if host is not None else Host(),
        transport=httpx2.MockTransport(handler),
    )


def query(owner: str, **variables: str | int) -> list[str]:
    argv = [*GRAPHQL, "query=query Example { rateLimit { cost } }", "-f", f"owner={owner}"]
    for name, value in variables.items():
        argv += ["-F" if isinstance(value, int) else "-f", f"{name}={value}"]
    return argv


def sent_with(request: httpx2.Request) -> str:
    return request.headers["authorization"].removeprefix("Bearer ")


def answering(
    seen: list[httpx2.Request], status: int = 200, body: Json | None = None, **headers: str
) -> Handler:
    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(status, json=body if body is not None else {}, headers=headers)

    return handler


def by_token(good: set[str], seen: list[httpx2.Request]) -> Handler:
    """GitHub, accepting only the tokens in ``good``."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if sent_with(request) not in good:
            return httpx2.Response(401, json={"message": "Bad credentials"})
        return httpx2.Response(200, json=rate_limit(4000))

    return handler


# --- the three commands


@pytest.mark.anyio
async def test_a_graphql_command_is_one_post_with_the_token_of_the_owner_it_asks_about(
    directory: Path,
) -> None:
    seen: list[httpx2.Request] = []
    answer: Json = {"data": {"rateLimit": {"cost": 1}}}
    result = await runner(directory, answering(seen, body=answer)).run(
        query("Acme", name="rocket", number=7, after="cursor=1")
    )
    (request,) = seen
    assert (request.method, str(request.url)) == ("POST", f"{API}/graphql")
    assert sent_with(request) == ACME  # the owner's file is named in lower case
    assert json.loads(request.content) == {
        "query": "query Example { rateLimit { cost } }",
        "variables": {"owner": "Acme", "name": "rocket", "number": 7, "after": "cursor=1"},
    }
    assert request.headers["content-type"] == "application/json"
    assert request.headers["user-agent"].startswith("app-mission-control/")
    assert (result.returncode, json.loads(result.stdout), result.stderr) == (0, answer, "")


@pytest.mark.anyio
async def test_each_owners_requests_carry_that_owners_token_and_no_other(directory: Path) -> None:
    seen: list[httpx2.Request] = []
    api = runner(directory, answering(seen))
    await api.run(query("acme"))
    await api.run(query("initech"))
    await api.run([*REST_GET, "repos/initech/tps-reports"])
    assert [(request.method, request.url.path, sent_with(request)) for request in seen] == [
        ("POST", "/graphql", ACME),
        ("POST", "/graphql", INITECH),
        ("GET", "/repos/initech/tps-reports", INITECH),
    ]


@pytest.mark.anyio
async def test_the_look_asks_with_every_token_and_answers_the_tightest_budget(
    directory: Path,
) -> None:
    left = {ACME: 4000, INITECH: 1200}
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=rate_limit(left[sent_with(request)]))

    result = await runner(directory, handler).run([*REST_GET, "rate_limit"])
    assert [(request.url.path, sent_with(request)) for request in seen] == [
        ("/rate_limit", ACME),
        ("/rate_limit", INITECH),
    ]
    assert json.loads(result.stdout)["resources"]["graphql"]["remaining"] == 1200


@pytest.mark.anyio
async def test_a_look_answered_with_something_else_is_what_the_source_gets_to_read(
    directory: Path,
) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if sent_with(request) == ACME:
            return httpx2.Response(200, json=rate_limit(4000))
        return httpx2.Response(200, content=b"<html>not the API</html>")

    result = await runner(directory, handler).run([*REST_GET, "rate_limit"])
    assert result.stdout == "<html>not the API</html>"  # never a budget nobody read


@pytest.mark.anyio
async def test_any_other_command_is_the_hosts_to_run(directory: Path) -> None:
    host = Host()
    api = runner(directory, answering([]), host)
    result = await api.run(["ccs", "list", "--json"], timeout_s=5)
    assert result.stdout == "from the host"
    assert host.commands == [("ccs", "list", "--json")]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "rest",
    [
        [],
        ["--method", "POST", "repos/acme/rocket/issues"],
        ["--method", "DELETE", "repos/acme/rocket"],
        ["--method", "GET", "user"],
        ["--method", "GET", "repos/acme/rocket/../../user"],
        ["--method", "GET", "repos/acme/rocket", "--paginate"],
        ["graphql", "-f", "mutation=mutation { x }", "-f", "owner=acme"],
        ["graphql", "-f", "query=query X { viewer { login } }"],  # no owner: whose token?
        ["graphql", "-f", "query=query X { x }", "-f", "owner=acme", "-f"],
        ["graphql", "-f", "query=query X { x }", "--input", "owner=acme"],
        ["graphql", "-f", "query=query X { x }", "-F", "owner=@/etc/passwd"],
        ["graphql", "-f", "query=query X { x }", "-f", "owner"],
        ["graphql", "-F", "query=query X { x }", "-f", "owner=acme"],
    ],
)
async def test_a_gh_api_command_the_source_does_not_send_is_refused_and_nothing_is_sent(
    rest: list[str], directory: Path
) -> None:
    seen: list[httpx2.Request] = []
    host = Host()
    with pytest.raises(CommandError, match="not a GitHub request the collector makes"):
        await runner(directory, answering(seen), host).run([*GH_API, *rest])
    assert (seen, host.commands) == ([], [])


# --- tokens: read each cycle and after a 401, and never told


@pytest.mark.anyio
async def test_a_token_is_read_again_at_the_start_of_each_cycle(directory: Path) -> None:
    seen: list[httpx2.Request] = []
    api = runner(directory, answering(seen, body=rate_limit(4000)))
    await api.run([*REST_GET, "rate_limit"])
    await api.run(query("acme"))
    (directory / "acme").write_text(ACME_NEXT)
    await api.run(query("acme"))  # inside the cycle the token read at its start is kept
    await api.run([*REST_GET, "rate_limit"])  # the next cycle's look
    await api.run(query("acme"))
    acme = [sent_with(request) for request in seen if sent_with(request) != INITECH]
    assert acme == [ACME, ACME, ACME, ACME_NEXT, ACME_NEXT]


@pytest.mark.anyio
async def test_after_a_401_the_file_is_read_again_and_a_newer_token_is_sent(
    directory: Path,
) -> None:
    seen: list[httpx2.Request] = []
    good = {ACME, ACME_NEXT}
    api = runner(directory, by_token(good, seen))
    await api.run(query("acme"))  # the old token is held from here
    (directory / "acme").write_text(ACME_NEXT)  # replaced on disk, mid-cycle
    good.remove(ACME)  # and the old one revoked
    with capture_logs() as logs:
        result = await api.run(query("acme"))
        await api.run(query("acme"))  # the newer one is held from then on
    assert result.returncode == 0
    assert [sent_with(request) for request in seen] == [ACME, ACME, ACME_NEXT, ACME_NEXT]
    assert logs == []


@pytest.mark.anyio
async def test_a_token_github_refuses_is_said_in_fixed_words_and_asked_once(
    directory: Path,
) -> None:
    seen: list[httpx2.Request] = []
    with capture_logs() as logs:
        result = await runner(directory, by_token(set(), seen)).run(query("acme"))
    assert (result.returncode, result.stdout, result.stderr) == (1, "", REFUSED_BY_GITHUB)
    assert failure(result) == REFUSED_BY_GITHUB
    assert len(seen) == 1  # the file holds the same token: asking again would say the same
    assert logs == [{"event": "github_token_refused", "owner": "acme", "log_level": "warning"}]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("content", "words"), [(None, MISSING_FILE), (b"two words", UNREADABLE_FILE)]
)
async def test_an_owner_with_no_usable_token_fails_in_fixed_words_and_nothing_is_sent(
    content: bytes | None, words: str, directory: Path
) -> None:
    (directory / "acme").unlink()
    if content is not None:
        (directory / "acme").write_bytes(content)
    seen: list[httpx2.Request] = []
    result = await runner(directory, answering(seen)).run(query("acme"))
    assert (result.returncode, result.stdout, result.stderr) == (1, "", words)
    assert failure(result) == words
    assert seen == []


@pytest.mark.anyio
async def test_a_token_that_goes_missing_after_a_401_is_said_as_missing(directory: Path) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        (directory / "acme").unlink()
        return httpx2.Response(401, request=request)

    result = await runner(directory, handler).run(query("acme"))
    assert result.stderr == MISSING_FILE


@pytest.mark.anyio
async def test_the_look_goes_on_one_good_token_and_fails_on_none(
    directory: Path, tmp_path: Path
) -> None:
    seen: list[httpx2.Request] = []
    one_good = await runner(directory, by_token({INITECH}, seen)).run([*REST_GET, "rate_limit"])
    assert one_good.returncode == 0
    none_good = await runner(directory, by_token(set(), seen)).run([*REST_GET, "rate_limit"])
    assert failure(none_good) == REFUSED_BY_GITHUB
    empty = tmp_path / "empty"
    empty.mkdir()
    for nowhere in (empty, tmp_path / "absent"):
        nothing = await runner(nowhere, by_token(set(), seen)).run([*REST_GET, "rate_limit"])
        assert (nothing.returncode, failure(nothing)) == (1, NO_TOKENS)


@pytest.mark.anyio
async def test_when_a_token_expires_is_logged_at_the_look_from_githubs_header(
    directory: Path,
) -> None:
    expiry = {"github-authentication-token-expiration": "2027-03-01 00:00:00 UTC"}
    api = runner(directory, answering([], body=rate_limit(4000), **expiry))
    with capture_logs() as logs:
        await api.run([*REST_GET, "rate_limit"])
        await api.run(query("acme"))  # said once a cycle, not with every answer
    assert logs == [
        {
            "event": "github_token_expires",
            "owner": owner,
            "expires": "2027-03-01 00:00:00 UTC",
            "log_level": "info",
        }
        for owner in ("acme", "initech")
    ]
    odd = {"github-authentication-token-expiration": "<script>" + "x" * 50}
    with capture_logs() as logs:
        await runner(directory, answering([], body=rate_limit(4000), **odd)).run(
            [*REST_GET, "rate_limit"]
        )
    assert logs == []


# --- failures: an HTTP status and fixed words, never an answer's text


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "headers", "words"),
    [
        (404, {}, NOT_FOUND),
        (403, {}, REFUSED),
        (403, {"x-ratelimit-remaining": "0"}, RATE_LIMITED),
        (403, {"retry-after": "60"}, RATE_LIMITED),
        (429, {"retry-after": "60"}, RATE_LIMITED),
        (403, {"x-ratelimit-remaining": "12"}, REFUSED),
        (302, {"location": "https://elsewhere.example/"}, "GitHub answered HTTP 302"),
        (422, {}, "GitHub answered HTTP 422"),
        (502, {}, "GitHub had a server error (HTTP 502)"),
        (504, {}, "GitHub had a server error (HTTP 504)"),
    ],
)
async def test_an_answer_that_is_not_a_2xx_is_its_status_in_fixed_words(
    status: int, headers: dict[str, str], words: str, directory: Path
) -> None:
    seen: list[httpx2.Request] = []
    body: Json = {"message": "rate limit exceeded for /Users/someone, gh auth login, HTTP 500"}
    result = await runner(directory, answering(seen, status, body, **headers)).run(query("acme"))
    assert (result.returncode, result.stdout) == (1, "")  # GitHub's own text goes nowhere
    assert failure(result) == words
    assert server_error(result) is (status >= 500)
    assert len(seen) == 1  # a redirect is not followed


@pytest.mark.anyio
@pytest.mark.parametrize("error", [httpx2.ConnectError, httpx2.ReadTimeout, httpx2.ProxyError])
async def test_no_answer_is_said_in_fixed_words_without_the_clients_own(
    error: type[httpx2.TransportError], directory: Path
) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        msg = f"cannot reach http://egress:3128 with {sent_with(request)}"
        raise error(msg, request=request)

    result = await runner(directory, handler).run(query("acme"))
    assert (result.returncode, result.stdout) == (1, "")
    assert failure(result) == UNREACHABLE
    assert "egress" not in result.stderr


@pytest.mark.anyio
async def test_an_answer_the_client_cannot_decode_is_one_failed_query_in_fixed_words(
    directory: Path,
) -> None:
    """Not a transport error: left to rise, it would end the whole cycle."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        del request
        return httpx2.Response(200, headers={"content-encoding": "gzip"}, content=b"not gzip")

    result = await runner(directory, handler).run(query("acme"))
    assert (result.returncode, result.stdout) == (1, "")
    assert failure(result) == UNREADABLE_ANSWER
    assert not server_error(result)


@pytest.mark.anyio
async def test_an_answer_longer_than_the_bound_is_not_read_to_its_end(
    directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(github_api, "MAX_ANSWER_BYTES", 100)
    api = runner(directory, answering([], body={"data": "x" * 200}))
    with pytest.raises(CommandError, match="GitHub answered more than 100 bytes"):
        await api.run(query("acme"))


@pytest.mark.anyio
async def test_no_token_is_in_anything_handed_back_logged_or_raised(directory: Path) -> None:
    """Every way a request can end, and the token is in none of what comes out."""
    told: list[str] = []

    def refusing(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, json={"message": f"Bad credentials: {sent_with(request)}"})

    def echoing(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500, text=f"token {sent_with(request)}")

    def failing(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(sent_with(request), request=request)

    with capture_logs() as logs:
        for handler in (refusing, echoing, failing):
            api = runner(directory, handler)
            for argv in (query("acme"), [*REST_GET, "rate_limit"], [*REST_GET, "repos/acme/x"]):
                result = await api.run(argv)
                told += [result.stdout, result.stderr, failure(result)]
    told.append(json.dumps(logs))
    assert not [text for text in told for token in TOKENS if token in text]


# --- a whole cycle through it: the source is the same code on either runner


class GithubBehindHttp:
    """The source's own ``gh`` double as GitHub's API: each request is asked of it as a command.

    A token reaches one owner: a request about another owner's repos is answered as GitHub
    answers a fine-grained token that cannot see them, and a token it does not know is a 401.
    """

    def __init__(self, gh: FakeGh, good: dict[str, str]) -> None:
        self.gh = gh
        self.good = good  # token -> the owner it reaches

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        reaches = self.good.get(sent_with(request))
        if reaches is None:
            return httpx2.Response(401, json={"message": "Bad credentials"})
        if request.method == "GET":
            argv = [*REST_GET, request.url.path.removeprefix("/")]
        else:
            asked = json.loads(request.content)
            assert reaches == asked["variables"]["owner"].lower(), "another owner's token"
            argv = [*GRAPHQL, f"query={asked['query']}"]
            for name, value in asked["variables"].items():
                argv += ["-F" if isinstance(value, int) else "-f", f"{name}={value}"]
        result = await self.gh.run(argv)
        return httpx2.Response(200 if result.returncode == 0 else 502, text=result.stdout)


def config(*owners: str) -> CollectorConfig:
    return CollectorConfig.model_validate(
        {"app_url": "http://127.0.0.1:8000", "github": {"owners": owners}}
    )


@pytest.mark.anyio
async def test_the_recorded_answers_build_the_contract_example_through_the_api_too(
    directory: Path,
) -> None:
    github = GithubBehindHttp(FakeGh(recorded()), {ACME: "acme", INITECH: "initech"})
    api = GithubApiRunner(
        tokens=TokenDirectory(directory),
        api_url=API,
        fallback=Host(),
        transport=httpx2.MockTransport(github),
    )
    source = build_source(clock=FixedClock(), runner=api)
    collection = await source.collect(config("acme"))
    assert isinstance(collection, Collection)
    assert collection.data.model_dump(mode="json") == example("snapshot-github")["data"]
    assert collection.complete


def two_owners() -> FakeGh:
    return FakeGh(
        {
            "OwnerRepos acme": owner_repos(repo_node("acme/rocket")),
            "OwnerRepos initech": owner_repos(repo_node("initech/tps-reports")),
        }
    )


@pytest.mark.anyio
async def test_an_owner_whose_token_is_refused_fails_alone_in_fixed_words(directory: Path) -> None:
    github = GithubBehindHttp(two_owners(), {ACME: "acme"})  # initech's has expired
    api = runner(directory, github)
    collection = await build_source(clock=FixedClock(), runner=api).collect(
        config("acme", "initech")
    )
    assert isinstance(collection, Collection)
    assert isinstance(collection.data, GithubData)
    assert [repo.repo for repo in collection.data.repos] == ["acme/rocket"]
    assert not collection.complete
    assert [(error.target, error.message) for error in collection.errors] == [
        ("initech", f"repos: {REFUSED_BY_GITHUB}")
    ]


@pytest.mark.anyio
async def test_an_owner_with_no_token_file_fails_alone_in_fixed_words(directory: Path) -> None:
    (directory / "initech").unlink()
    github = GithubBehindHttp(two_owners(), {ACME: "acme"})
    api = runner(directory, github)
    collection = await build_source(clock=FixedClock(), runner=api).collect(
        config("acme", "initech")
    )
    assert isinstance(collection, Collection)
    assert [(error.target, error.message) for error in collection.errors] == [
        ("initech", f"repos: {MISSING_FILE}")
    ]


@pytest.mark.anyio
async def test_with_no_token_github_accepts_the_source_fails_and_nothing_is_sent(
    directory: Path,
) -> None:
    api = runner(directory, GithubBehindHttp(two_owners(), {}))
    with pytest.raises(SourceError) as raised:
        await build_source(clock=FixedClock(), runner=api).collect(config("acme", "initech"))
    assert str(raised.value) == f"gh api rate_limit failed: {REFUSED_BY_GITHUB}"


# --- the real transport: no proxy from the environment, and the one it is given


@pytest.mark.anyio
async def test_without_a_transport_of_the_tests_it_connects_for_real_and_says_so_when_it_cannot(
    directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")  # not this service's way out
    for proxy in (None, "http://127.0.0.1:9"):
        api = GithubApiRunner(
            tokens=TokenDirectory(directory),
            api_url="http://127.0.0.1:9",  # the discard port: nothing answers
            fallback=Host(),
            proxy=proxy,
        )
        result = await api.run(query("acme"), timeout_s=5)
        assert failure(result) == UNREACHABLE


class LocalGithub:
    """A server on this machine that answers every request as the rate limit, and keeps them."""

    def __init__(self) -> None:
        self.heads: list[bytes] = []

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            self.heads.append(await reader.readuntil(b"\r\n\r\n"))
        except asyncio.IncompleteReadError, OSError:  # a client that refused the certificate
            writer.close()
            return
        body = json.dumps(rate_limit(4000)).encode()
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode()
            + body
        )
        await writer.drain()
        writer.close()


@asynccontextmanager
async def listening(
    handle: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Coroutine[None, None, None]],
    tls: ssl.SSLContext | None = None,
) -> AsyncGenerator[int]:
    server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=tls)
    async with server:
        port = server.sockets[0].getsockname()[1]
        assert isinstance(port, int)
        yield port


LOOK = (*GH_API, "--method", "GET", "rate_limit")


@pytest.mark.anyio
async def test_a_live_proxy_named_in_the_environment_sees_no_connection(
    directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The environment's proxy answers here, so a client that read it would be seen to."""
    connections: list[str] = []

    async def environment_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        del reader
        connections.append("one")
        writer.close()

    github = LocalGithub()
    async with listening(environment_proxy) as named, listening(github.handle) as port:
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "all_proxy"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{named}")
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        api = GithubApiRunner(
            tokens=TokenDirectory(directory),
            api_url=f"http://127.0.0.1:{port}",
            fallback=Host(),
        )
        result = await api.run(LOOK, timeout_s=10)
    assert result.returncode == 0, result.stderr
    assert len(github.heads) == 2  # both owners' looks went straight to it
    assert connections == []


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """A certificate for ``localhost`` that signs itself, made here: no authority knows it."""
    openssl = shutil.which("openssl")
    if openssl is None:  # pragma: no cover - the devcontainer and CI have it
        pytest.skip("no openssl to make a certificate with")
    made = tmp_path_factory.mktemp("tls")
    key, certificate = made / "key.pem", made / "certificate.pem"
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] the openssl on PATH, fixed arguments
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "2",
            "-keyout",
            str(key),
            "-out",
            str(certificate),
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost",
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return key, certificate


@pytest.mark.anyio
@pytest.mark.parametrize("trusted", [False, True])
async def test_through_the_real_proxy_over_tls_only_a_trusted_certificate_is_talked_to(
    trusted: bool,
    certificate: tuple[Path, Path],
    directory: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service's whole way out: the real client, the real proxy, TLS inside the tunnel."""
    key, public = certificate
    serving = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    serving.load_cert_chain(public, key)
    # Naming the certificate in the environment does not make it trusted: only the bundle does.
    monkeypatch.setenv("SSL_CERT_FILE", str(public))
    if trusted:
        monkeypatch.setattr(
            github_api, "tls_context", lambda: ssl.create_default_context(cafile=str(public))
        )
    github = LocalGithub()
    async with listening(github.handle, serving) as port:
        proxy = EgressProxy(allowed([f"localhost:{port}"]))
        async with listening(proxy.handle) as proxy_port:
            api = GithubApiRunner(
                tokens=TokenDirectory(directory),
                api_url=f"https://localhost:{port}",
                fallback=Host(),
                proxy=f"http://127.0.0.1:{proxy_port}",
            )
            with capture_logs() as logs:
                result = await api.run([*LOOK], timeout_s=20)
    if not trusted:
        assert (result.returncode, failure(result)) == (1, UNREACHABLE)
        assert github.heads == []  # no request, and so no token, was sent to it
    else:
        assert result.returncode == 0, result.stderr
        assert len(github.heads) == 2
        sent = {
            line.split(b" ")[-1]
            for head in github.heads
            for line in head.split(b"\r\n")
            if line.lower().startswith(b"authorization:")
        }
        assert sent == {ACME.encode(), INITECH.encode()}  # inside TLS, each owner's own
    assert all(token not in str(logs) for token in TOKENS)


def test_githubs_certificate_is_checked_against_a_ca_bundle_that_comes_with_the_package(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The production image has no CA store: without a bundle of its own nothing verifies."""
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "another.pem"))  # not read
    context = github_api.tls_context()
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname
    assert context.cert_store_stats()["x509_ca"] > 100
