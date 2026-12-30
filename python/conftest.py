"""What holds for every test run: telemetry stays on this machine.

managed by template-core (tests/conftest.py is yours). pytest loads this file before Logfire's
pytest plugin starts and before any test, in each xdist worker too.
"""

import os

import pytest

from app_mission_control import observability

# Export off (docs/template/python.md), whatever the environment and the code say: in it, so that it
# holds for libraries that export by themselves and for the processes a test starts. The app reads
# its variable in any case, so each spelling is set.
# ruff: ignore[banned-api] written for them, not read
os.environ.update(
    observability.LOCAL_ONLY
    | {
        name: "false"
        for name in (*os.environ, observability.VARIABLE)
        if name.upper() == observability.VARIABLE
    }
)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Turn off Logfire's own pytest plugin, as ``--no-logfire`` does: it would send the run."""
    config.option.no_logfire = True


def pytest_report_header(config: pytest.Config) -> list[str]:
    """Say why ``--logfire`` does nothing."""
    asked = config.getoption("--logfire", default=False)
    return ["--logfire: off, tests never send telemetry (docs/template/python.md)"] if asked else []
