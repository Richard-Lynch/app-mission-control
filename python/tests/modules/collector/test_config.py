"""The shared config loader: a host file outside git, and a clear error naming it."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.domain.models import (
    AttachRule,
    CollectorConfig,
)
from app_mission_control.modules.collector.ports.outbound import (
    ConfigError,
)
from app_mission_control.modules.collector.settings import (
    CollectorSettings,
)

EXAMPLE = Path(__file__).resolve().parents[4] / "docs" / "collector.example.toml"
MINIMAL = 'app_url = "http://127.0.0.1:8000"\n'


@pytest.fixture
def file(tmp_path: Path) -> Path:
    return tmp_path / "collector.toml"


def test_the_committed_example_is_a_valid_config() -> None:
    config = TomlConfigLoader(EXAMPLE).load()
    assert config.model_dump(mode="json") == {
        "app_url": "http://127.0.0.1:8000/",
        "interval_s": 300,
        "github": {"owners": ["acme"], "repos": ["initech/tps-reports"]},
        "sessions": {
            "attach": [
                {
                    "epic": "acme/rocket#1",
                    "repo": "acme/launchpad",
                    "branch": "survey/*",
                    "name": None,
                },
                {"epic": "acme/rocket#1", "repo": None, "branch": None, "name": "guidance-*"},
            ]
        },
    }


def test_only_the_apps_url_is_required(file: Path) -> None:
    file.write_text(MINIMAL)
    config = TomlConfigLoader(file).load()
    assert (config.interval_s, config.github.owners, config.sessions.attach) == (300, (), ())


def test_a_path_given_wins_over_the_default(file: Path, tmp_path: Path) -> None:
    file.write_text(MINIMAL)
    other = tmp_path / "other.toml"
    other.write_text('app_url = "http://localhost:9000"\ninterval_s = 60\n')
    assert TomlConfigLoader(file).load(other).interval_s == 60


def test_a_home_relative_path_is_expanded(
    file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file.write_text(MINIMAL)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert TomlConfigLoader(Path("~/collector.toml")).load() == CollectorConfig.model_validate(
        {"app_url": "http://127.0.0.1:8000"}
    )


def test_the_default_place_is_on_the_host_outside_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_MISSION_CONTROL_COLLECTOR_CONFIG")
    assert CollectorSettings().config == Path("~/.config/app-mission-control/collector.toml")
    monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_CONFIG", "/etc/mission/collector.toml")
    assert CollectorSettings().config == Path("/etc/mission/collector.toml")


def test_a_missing_file_is_a_clear_error_naming_it(file: Path) -> None:
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    assert str(raised.value) == (
        f"collector config not found: {file} (copy docs/collector.example.toml there and edit it)"
    )


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("app_url = ", "is not valid TOML"),
        ("", "is invalid: app_url: Field required"),
        ('app_url = "not a url"', "is invalid: app_url: "),
        ('app_url = "ftp://127.0.0.1"', "is invalid: app_url: "),
        (MINIMAL + "interval_s = 0", "is invalid: interval_s: "),
        (MINIMAL + "interval = 60", "is invalid: interval: Extra inputs are not permitted"),
        (MINIMAL + '[github]\nowners = ["acme/rocket"]', "is invalid: github.owners.0: "),
        (MINIMAL + '[github]\nrepos = ["rocket"]', "is invalid: github.repos.0: "),
        (
            MINIMAL + '[[sessions.attach]]\nepic = "acme/rocket"\nname = "x"',
            "sessions.attach.0.epic",
        ),
        (MINIMAL + '[[sessions.attach]]\nepic = "acme/rocket#1"', "at least one of repo, branch"),
    ],
)
def test_an_invalid_file_is_a_clear_error_naming_it(file: Path, content: str, problem: str) -> None:
    file.write_text(content)
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    assert str(raised.value).startswith(f"collector config {file} ")
    assert problem in str(raised.value)


def test_every_problem_of_an_invalid_file_is_named(file: Path) -> None:
    file.write_text('interval_s = -1\n[github]\nrepos = ["rocket"]\n')
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    for field in ("app_url: ", "interval_s: ", "github.repos.0: "):
        assert field in str(raised.value)


def test_a_file_that_cannot_be_read_is_a_clear_error_naming_it(file: Path) -> None:
    file.mkdir()
    with pytest.raises(ConfigError, match="cannot be read") as raised:
        TomlConfigLoader(file).load()
    assert str(file) in str(raised.value)
    file.rmdir()
    file.write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError, match="cannot be read"):
        TomlConfigLoader(file).load()


def test_an_attach_rule_needs_a_matcher() -> None:
    assert AttachRule(epic="acme/rocket#1", branch="feat/*").repo is None
    with pytest.raises(ValidationError, match="at least one of repo, branch or name"):
        AttachRule(epic="acme/rocket#1")
