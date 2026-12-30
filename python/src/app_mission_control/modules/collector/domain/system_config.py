"""The ``[system]`` section of the collector's config file (design D21)."""

from typing import Annotated

from pydantic import Field, PositiveInt

from app_mission_control.modules.collector.domain.base import (
    Model,
)

DEFAULT_INTERVAL_S = 30

UserName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")]
HostName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$")]
"""Both go on ssh's command line: neither can start with a dash, so neither is ever an option."""


class SystemConfig(Model):
    """The Mac the system source measures, over SSH. Without this section the source is off."""

    user: UserName = Field(description="The Mac account whose authorized_keys has the key.")
    host: HostName = Field(
        default="host.docker.internal",
        description=(
            "The Mac, as the container knows it and as `known_hosts` names it. The local run's "
            "egress service lets this one name through, on port 22, and no other."
        ),
    )
    interval_s: PositiveInt = Field(
        default=DEFAULT_INTERVAL_S,
        description=(
            "Seconds between two measurements under --watch, counted from the end of one to the "
            "start of the next. The app's limit for this source, APP_MISSION_CONTROL_"
            "WORKSTREAMS_SYSTEM_STALE_AFTER_S (default 300), judges it: keep it well above this."
        ),
    )
