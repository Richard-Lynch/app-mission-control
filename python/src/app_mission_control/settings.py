"""Runtime settings, read from environment variables prefixed with ``env_prefix``.

Seeded by template-core: yours.
"""

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Service configuration: the only place that reads the environment."""

    model_config = SettingsConfigDict(
        env_prefix="APP_MISSION_CONTROL_",
        frozen=True,
        extra="ignore",
    )

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    cors_origins: tuple[str, ...] = Field(
        default=(),
        description=(
            "Origins allowed by CORS, as a JSON list. Empty (the default) adds no CORS "
            "middleware: the browser reaches the API through its own origin."
        ),
    )
