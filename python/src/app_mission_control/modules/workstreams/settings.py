"""The read model's settings, read from ``APP_MISSION_CONTROL_WORKSTREAMS_*``."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkstreamsSettings(BaseSettings):
    """How the read model judges what it reads."""

    model_config = SettingsConfigDict(
        env_prefix="APP_MISSION_CONTROL_WORKSTREAMS_",
        frozen=True,
        extra="ignore",
    )

    stale_after_s: int = Field(
        default=15 * 60,
        gt=0,
        description="A source older than this many seconds is stale (rule R1: 15 minutes).",
    )
