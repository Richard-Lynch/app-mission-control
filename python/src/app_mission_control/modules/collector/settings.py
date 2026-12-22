"""The collector's settings, read from ``APP_MISSION_CONTROL_COLLECTOR_*`` on the host."""

from pathlib import Path

from pydantic import Field, HttpUrl
from pydantic_settings import BaseSettings, SettingsConfigDict


class CollectorSettings(BaseSettings):
    """Where the collector finds its config file, and the app when the file does not say."""

    model_config = SettingsConfigDict(
        env_prefix="APP_MISSION_CONTROL_COLLECTOR_",
        frozen=True,
        extra="ignore",
    )

    config: Path = Field(
        default=Path("~/.config/app-mission-control/collector.toml"),
        description=(
            "The config file: on the host, outside git (design D10). `--config` overrides it; "
            "docs/collector.example.toml is an invented one to copy."
        ),
    )
    app_url: HttpUrl | None = Field(
        default=None,
        description=(
            "Where the app is, for a config file that does not say (`app_url`). `make collect` "
            "sets it to the local run's address from the one port project.mk defines "
            "(LOCAL_PORT), so the collector and `make local-up` agree. Nothing is assumed "
            "without it: a file with no `app_url` is then an error."
        ),
    )
