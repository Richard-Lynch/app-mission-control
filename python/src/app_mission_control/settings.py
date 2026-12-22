"""Runtime settings, read from environment variables prefixed with ``env_prefix``.

Seeded by template-core: yours.
"""

from pathlib import Path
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
    allowed_hosts: tuple[str, ...] = Field(
        default=("127.0.0.1", "localhost"),
        description=(
            "Hosts the app answers to, as a JSON list (design D7): a request whose Host, or whose "
            "Origin when it sends one, is not in the list is refused. An entry is a name or "
            "address with or without a port; without one it allows any port, which the dev "
            "servers need (Docker assigns their host ports). The local run pins its port."
        ),
    )
    web_dir: Path | None = Field(
        default=None,
        description=(
            "The built web app (`make web-build`'s web/dist) to serve from `/`, so the API and "
            "the web app share one origin. The local run's image sets it (local/Dockerfile); "
            "unset, as under `make serve`, the app serves no page and Vite's dev server does."
        ),
    )
    max_body_bytes: int = Field(
        default=20 * 1024 * 1024,
        gt=0,
        description="Largest request body the app reads (a snapshot: 20 MB); over it is a 413.",
    )
