"""The shared config loader: a host file outside git, and a clear error naming it.

What is shared: the file, its top-level keys and how a problem is reported. Each source's own
section is tested in that source's file (``test_github.py``, ``test_sessions.py``).
"""

from pathlib import Path

import pytest

from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.domain.models import (
    CollectorConfig,
)
from app_mission_control.modules.collector.ports.outbound import (
    ConfigError,
)
from app_mission_control.modules.collector.settings import (
    CollectorSettings,
)
from app_mission_control.modules.snapshots.ports.models import (
    SOURCES,
)
from tests.modules.collector.conftest import EXAMPLE_CONFIG, LOCAL_RUN
from tests.modules.collector.conftest import MINIMAL_CONFIG as MINIMAL

MOVED_INTERVAL = (
    "no longer a top-level key: each source has its own, so set `interval_s` under [github] and "
    "under [sessions]"
)
"""What the error for the removed top-level ``interval_s`` says: where it went."""


@pytest.fixture
def file(tmp_path: Path) -> Path:
    return tmp_path / "collector.toml"


def test_the_committed_example_is_a_valid_config_with_a_section_per_source() -> None:
    config = TomlConfigLoader(EXAMPLE_CONFIG, app_url=LOCAL_RUN).load().model_dump(mode="json")
    assert config["app_url"] == "http://127.0.0.1:8642/"  # it names none: the one handed over
    assert set(config) == {"app_url", *SOURCES}


def test_only_the_apps_url_is_required(file: Path) -> None:
    file.write_text(MINIMAL)
    config = TomlConfigLoader(file).load()
    assert config == CollectorConfig.model_validate({"app_url": "http://127.0.0.1:8000"})


def test_each_source_has_an_interval_of_its_own(file: Path) -> None:
    file.write_text(MINIMAL)
    config = TomlConfigLoader(file).load()
    assert {source: config.interval_s(source) for source in SOURCES} == {
        "github": 900,
        "sessions": 60,
        "system": 30,
    }
    file.write_text(MINIMAL + "[github]\ninterval_s = 1800\n[sessions]\ninterval_s = 30\n")
    config = TomlConfigLoader(file).load()
    assert (config.interval_s("github"), config.interval_s("sessions")) == (1800, 30)


def test_a_file_that_names_no_app_gets_the_one_handed_over(file: Path) -> None:
    """`make collect` hands over the local run's address: the file's own still wins."""
    file.write_text("")
    assert str(TomlConfigLoader(file, app_url=LOCAL_RUN).load().app_url) == f"{LOCAL_RUN}/"
    file.write_text(MINIMAL)
    assert str(TomlConfigLoader(file, app_url=LOCAL_RUN).load().app_url) == "http://127.0.0.1:8000/"


def test_the_apps_address_comes_from_the_environment_and_nowhere_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert CollectorSettings().app_url is None  # nothing assumed: the file must then say
    monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_APP_URL", LOCAL_RUN)
    assert str(CollectorSettings().app_url) == f"{LOCAL_RUN}/"


def test_a_path_given_wins_over_the_default(file: Path, tmp_path: Path) -> None:
    file.write_text(MINIMAL)
    other = tmp_path / "other.toml"
    other.write_text('app_url = "http://localhost:9000"\n')
    assert str(TomlConfigLoader(file).load(other).app_url) == "http://localhost:9000/"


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
        # No interval for every source: each section has its own, and the error says so.
        (MINIMAL + "interval_s = 300", f"is invalid: interval_s: {MOVED_INTERVAL}"),
        (MINIMAL + "interval = 60", "is invalid: interval: Extra inputs are not permitted"),
        (MINIMAL + "[gitlab]\nowners = []", "is invalid: gitlab: Extra inputs are not permitted"),
    ],
)
def test_an_invalid_file_is_a_clear_error_naming_it(file: Path, content: str, problem: str) -> None:
    file.write_text(content)
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    assert str(raised.value).startswith(f"collector config {file} ")
    assert problem in str(raised.value)


def test_only_the_top_level_interval_is_said_to_have_moved(file: Path) -> None:
    """A source's own unknown key is an unknown key: nothing moved there."""
    file.write_text(MINIMAL + "interval_s = 300\n[sessions]\ninterval = 5\n")
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    assert str(raised.value).count("no longer a top-level key") == 1
    assert "sessions.interval: Extra inputs are not permitted" in str(raised.value)


def test_every_problem_of_an_invalid_file_is_named(file: Path) -> None:
    file.write_text("[unknown]\nnested = 1\n[sessions]\ninterval_s = -1\n")
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    for field in ("app_url: ", "sessions.interval_s: ", "unknown: "):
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


# --- [github.tokens]: where each owner's token is kept, for `make collector-tokens` (D20)

VARIABLES = '[github.tokens.variables]\nacme = "GITHUB_TOKEN_ACME"\n'


def test_tokens_name_an_environment_and_a_variable_per_owner(file: Path) -> None:
    file.write_text(MINIMAL + '[github.tokens]\nenvironment_name = "example"\n' + VARIABLES)
    tokens = TomlConfigLoader(file).load().github.tokens
    assert tokens is not None
    assert (tokens.environment_id, tokens.environment_name) == (None, "example")
    assert tokens.variables == {"acme": "GITHUB_TOKEN_ACME"}
    file.write_text(
        MINIMAL + '[github.tokens]\nenvironment_id = "exampleenvironmentid000001"\n' + VARIABLES
    )
    tokens = TomlConfigLoader(file).load().github.tokens
    assert tokens is not None
    assert tokens.environment_id == "exampleenvironmentid000001"
    file.write_text(MINIMAL)
    assert TomlConfigLoader(file).load().github.tokens is None


NAMED = '[github.tokens]\nenvironment_name = "example"\n'
OWNERS = "[github.tokens.variables]\n"


@pytest.mark.parametrize(
    "table",
    [
        VARIABLES,  # no Environment
        NAMED + 'environment_id = "exampleenvironmentid000001"\n' + VARIABLES,  # two
        NAMED,  # no owner
        '[github.tokens]\nenvironment_id = "not an id"\n' + VARIABLES,
        NAMED + OWNERS + 'acme = "github_pat-0123456789"\n',  # a token never goes in the file
        NAMED + OWNERS + 'acme = "1ST"\n',
        NAMED + OWNERS + '"a/b" = "GITHUB_TOKEN_ACME"\n',
        NAMED + OWNERS + 'acme = "A"\nAcme = "B"\n',  # one owner, two cases
        '[github.tokens]\nacme = "op://Example-Vault/item/password"\n',  # the old shape
    ],
)
def test_a_token_table_that_holds_anything_else_is_refused(table: str, file: Path) -> None:
    file.write_text(MINIMAL + table)
    with pytest.raises(ConfigError, match=r"github\.tokens"):
        TomlConfigLoader(file).load()
