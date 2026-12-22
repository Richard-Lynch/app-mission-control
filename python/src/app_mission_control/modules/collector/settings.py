"""The collector's settings, read from ``APP_MISSION_CONTROL_COLLECTOR_*`` on the host."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class CollectorSettings(BaseSettings):
    """Where the collector finds its config file."""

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
