"""The config loader: a TOML file on the host, outside git (design D10)."""

import tomllib
from pathlib import Path

from pydantic import ValidationError

from app_mission_control.modules.collector.domain.models import (
    CollectorConfig,
)
from app_mission_control.modules.collector.ports.outbound import (
    ConfigError,
)

EXAMPLE = "docs/collector.example.toml"


class TomlConfigLoader:
    """Implements ``ConfigLoader`` over a TOML file; every failure names the file."""

    def __init__(self, default: Path, app_url: str | None = None) -> None:
        """``app_url`` is the app's address for a file that names none (``settings.py``)."""
        self._default = default
        self._app_url = app_url

    def load(self, path: Path | None = None) -> CollectorConfig:
        """The validated config, from ``path`` or the default place.

        Returns:
            The config.

        Raises:
            ConfigError: The file is missing, unreadable, not TOML or not a valid config.
        """
        file = (path if path is not None else self._default).expanduser()
        try:
            document = tomllib.loads(file.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            msg = f"collector config not found: {file} (copy {EXAMPLE} there and edit it)"
            raise ConfigError(msg) from error
        except (OSError, UnicodeDecodeError) as error:
            msg = f"collector config {file} cannot be read: {error}"
            raise ConfigError(msg) from error
        except tomllib.TOMLDecodeError as error:
            msg = f"collector config {file} is not valid TOML: {error}"
            raise ConfigError(msg) from error
        if self._app_url is not None:
            document.setdefault("app_url", self._app_url)
        try:
            return CollectorConfig.model_validate(document)
        except ValidationError as error:
            problems = "; ".join(
                f"{'.'.join(str(part) for part in problem['loc']) or 'file'}: {problem['msg']}"
                for problem in error.errors()
            )
            msg = f"collector config {file} is invalid: {problems}"
            raise ConfigError(msg) from error
