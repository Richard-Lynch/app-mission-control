"""The ``github`` source and its ``[github]`` config section.

This file is the GitHub collector stream's (S2): it replaces the placeholder's test with the
source's own, and no other test file names this source.
"""

from pathlib import Path

import pytest

from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.adapters.github import (
    build_source,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.ports.outbound import (
    ConfigError,
    SourceError,
)
from tests.conftest import FixedClock
from tests.modules.collector.conftest import COLLECTOR, EXAMPLE_CONFIG, MINIMAL_CONFIG
from tests.modules.collector.fakes import (
    CONFIG,
    FakeRunner,
    RecordingSender,
    StaticLoader,
)


@pytest.mark.anyio
async def test_the_source_is_not_implemented_yet_and_fails_loudly(
    loader: StaticLoader, sender: RecordingSender
) -> None:
    """Until its stream lands, a run must never look as if it collected."""
    runner = FakeRunner()
    source = build_source(clock=FixedClock(), runner=runner)
    assert source.name == "github"
    with pytest.raises(SourceError, match="the github source is not implemented yet"):
        await source.collect(CONFIG)
    service = CollectorService(
        loader=loader, sources=(source,), sender=sender, clock=FixedClock(), collector=COLLECTOR
    )
    assert not (await service.run()).ok
    assert (sender.sent, runner.commands) == ([], [])


def test_the_committed_example_has_a_valid_github_section() -> None:
    config = TomlConfigLoader(EXAMPLE_CONFIG).load()
    assert config.github.model_dump(mode="json") == {
        "owners": ["acme"],
        "repos": ["initech/tps-reports"],
    }


def test_the_github_section_is_optional(tmp_path: Path) -> None:
    file = tmp_path / "collector.toml"
    file.write_text(MINIMAL_CONFIG)
    github = TomlConfigLoader(file).load().github
    assert (github.owners, github.repos) == ((), ())


@pytest.mark.parametrize(
    ("section", "problem"),
    [
        ('[github]\nowners = ["acme/rocket"]', "is invalid: github.owners.0: "),
        ('[github]\nrepos = ["rocket"]', "is invalid: github.repos.0: "),
        ("[github]\nunknown = 1", "github.unknown: Extra inputs are not permitted"),
    ],
)
def test_an_invalid_github_section_is_a_clear_error(
    tmp_path: Path, section: str, problem: str
) -> None:
    file = tmp_path / "collector.toml"
    file.write_text(MINIMAL_CONFIG + section)
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    assert problem in str(raised.value)
