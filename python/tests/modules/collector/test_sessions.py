"""The ``sessions`` source and its ``[sessions]`` config section.

This file is the sessions collector stream's (S3): it replaces the placeholder's test with the
source's own, and no other test file names this source.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app_mission_control.modules.collector.adapters.config import (
    TomlConfigLoader,
)
from app_mission_control.modules.collector.adapters.sessions import (
    build_source,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.sessions_config import (
    AttachRule,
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
    assert source.name == "sessions"
    with pytest.raises(SourceError, match="the sessions source is not implemented yet"):
        await source.collect(CONFIG)
    service = CollectorService(
        loader=loader, sources=(source,), sender=sender, clock=FixedClock(), collector=COLLECTOR
    )
    assert not (await service.run()).ok
    assert (sender.sent, runner.commands) == ([], [])


def test_the_committed_example_has_a_valid_sessions_section() -> None:
    config = TomlConfigLoader(EXAMPLE_CONFIG).load()
    assert config.sessions.model_dump(mode="json") == {
        "attach": [
            {"epic": "acme/rocket#1", "repo": "acme/launchpad", "branch": "survey/*", "name": None},
            {"epic": "acme/rocket#1", "repo": None, "branch": None, "name": "guidance-*"},
        ]
    }


def test_the_sessions_section_is_optional(tmp_path: Path) -> None:
    file = tmp_path / "collector.toml"
    file.write_text(MINIMAL_CONFIG)
    assert TomlConfigLoader(file).load().sessions.attach == ()


@pytest.mark.parametrize(
    ("section", "problem"),
    [
        ('[[sessions.attach]]\nepic = "acme/rocket"\nname = "x"', "sessions.attach.0.epic"),
        ('[[sessions.attach]]\nepic = "acme/rocket#1"', "at least one of repo, branch"),
        ("[sessions]\nunknown = 1", "sessions.unknown: Extra inputs are not permitted"),
    ],
)
def test_an_invalid_sessions_section_is_a_clear_error(
    tmp_path: Path, section: str, problem: str
) -> None:
    file = tmp_path / "collector.toml"
    file.write_text(MINIMAL_CONFIG + section)
    with pytest.raises(ConfigError) as raised:
        TomlConfigLoader(file).load()
    assert problem in str(raised.value)


def test_an_attach_rule_needs_a_matcher() -> None:
    assert AttachRule(epic="acme/rocket#1", branch="feat/*").repo is None
    with pytest.raises(ValidationError, match="at least one of repo, branch or name"):
        AttachRule(epic="acme/rocket#1")
