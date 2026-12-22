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
    github_stale_after_s: int = Field(
        default=30 * 60,
        gt=0,
        description=(
            "The GitHub source's own limit (rule R1: 30 minutes). The collector repeats it every "
            "15 minutes by default and a cycle takes minutes, so under the common limit a "
            "healthy source would be flagged stale before its next snapshot arrived: this is "
            "two intervals, one missed cycle."
        ),
    )
