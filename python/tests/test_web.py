"""The built web app served from the app's own origin (``web.py``), behind the request guard."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app_mission_control.main import create_app
from app_mission_control.settings import Settings

PAGE = '<!doctype html><script type="module" src="/assets/index-abc123.js"></script>'
SCRIPT = "console.log('mission control');"


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    """A directory shaped like ``web/dist``, with a file beside it that is not part of it."""
    directory = tmp_path / "dist"
    (directory / "assets").mkdir(parents=True)
    (directory / "index.html").write_text(PAGE)
    (directory / "assets" / "index-abc123.js").write_text(SCRIPT)
    (tmp_path / "outside.txt").write_text("not served")
    return directory


@pytest.fixture
def web(dist: Path) -> Iterator[TestClient]:
    with TestClient(create_app(Settings(web_dir=dist))) as test_client:
        yield test_client


def test_the_page_is_served_at_the_root_and_revalidated(web: TestClient) -> None:
    for path in ("/", "/index.html"):
        reply = web.get(path)
        assert (reply.status_code, reply.text) == (200, PAGE)
        assert reply.headers["content-type"].startswith("text/html")
        assert reply.headers["cache-control"] == "no-cache"


def test_what_the_page_links_is_served_with_its_type(web: TestClient) -> None:
    reply = web.get("/assets/index-abc123.js")
    assert (reply.status_code, reply.text) == (200, SCRIPT)
    assert "javascript" in reply.headers["content-type"]
    assert "cache-control" not in reply.headers


@pytest.mark.parametrize(
    "path",
    [
        "/nothing.js",
        "/assets",
        "/assets/",
        "/../outside.txt",
        "/%2e%2e/outside.txt",
        "/assets/../../outside.txt",
        "/assets/%2e%2e/%2e%2e/outside.txt",
        "/assets//index-abc123.js",
    ],
)
def test_only_files_of_the_directory_are_served(web: TestClient, path: str) -> None:
    reply = web.get(path)
    assert reply.status_code == 404
    assert "not served" not in reply.text


def test_the_api_routes_win_over_the_files(web: TestClient) -> None:
    assert web.get("/healthz").json() == {"status": "ok"}
    assert web.get("/api/snapshots").status_code == 200
    unknown = web.get("/api/nothing")
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "Not Found"})


def test_the_files_are_read_only(web: TestClient) -> None:
    assert web.post("/", json={}).status_code == 405
    assert web.put("/index.html", json={}).status_code == 405


def test_the_page_is_behind_the_request_guard(web: TestClient) -> None:
    """Design D7: a foreign Host or Origin is refused for the static files too."""
    assert web.get("/", headers={"Host": "evil.example"}).status_code == 403
    assert web.get("/", headers={"Origin": "http://evil.example"}).status_code == 403
    assert "access-control-allow-origin" not in web.get("/").headers


def test_no_page_is_served_unless_a_directory_is_named(client: TestClient) -> None:
    assert Settings().web_dir is None
    assert client.get("/").status_code == 404


def test_the_setting_is_read_from_the_environment(
    dist: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_MISSION_CONTROL_WEB_DIR", str(dist))
    assert Settings().web_dir == dist


def test_a_directory_without_a_page_fails_startup(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"APP_MISSION_CONTROL_WEB_DIR: no index\.html in "):
        create_app(Settings(web_dir=tmp_path))
