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
        description=(
            "A source older than this many seconds is stale (rule R1: 15 minutes). It judges the "
            "sessions source, which the collector repeats every `[sessions] interval_s` (default "
            "60, on the host): 15 of its intervals."
        ),
    )
    github_stale_after_s: int = Field(
        default=30 * 60,
        gt=0,
        description=(
            "The GitHub source's own limit (rule R1: 30 minutes). Paired with the collector's "
            "`[github] interval_s` (default 900, on the host): keep this at twice that interval. "
            "A snapshot is stamped when its cycle ends and the next cycle starts an interval "
            "later, so two healthy snapshots are an interval plus a cycle apart (about 19.5 "
            "minutes with a 4.5 minute cycle): under the common 15 minute limit a healthy "
            "source would be flagged stale. Twice the interval leaves room for a cycle as long "
            "as the interval itself. It does not tolerate a missed cycle: after one miss the "
            "snapshot is 34.5 to 39 minutes old before the next arrives, past this limit, and "
            "the source is rightly shown stale (design section 7)."
        ),
    )
    system_stale_after_s: int = Field(
        default=5 * 60,
        gt=0,
        description=(
            "The system source's own limit (rule R1: 5 minutes, once it has reported). Paired "
            "with the collector's `[system] interval_s` (default 30): ten of its intervals, so "
            "a few missed cycles of a busy Mac are tolerated and an old load is not shown as now."
        ),
    )
