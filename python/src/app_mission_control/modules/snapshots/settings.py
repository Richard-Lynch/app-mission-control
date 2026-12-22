"""The snapshot store's settings, read from ``APP_MISSION_CONTROL_SNAPSHOTS_*``."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SnapshotsSettings(BaseSettings):
    """Where the latest snapshots are kept."""

    model_config = SettingsConfigDict(
        env_prefix="APP_MISSION_CONTROL_SNAPSHOTS_",
        frozen=True,
        extra="ignore",
    )

    dir: Path = Field(
        default=Path("../data/snapshots"),
        description=(
            "Directory of the JSON-file store, created on the first write. The default is relative "
            "to the working directory: the checkout's gitignored data/ under `make serve` (which "
            "runs in python/), and /data/snapshots in the image (which runs in /app), where the "
            "local run mounts its volume."
        ),
    )
