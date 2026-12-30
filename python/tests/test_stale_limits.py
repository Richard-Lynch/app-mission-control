"""The stale limits and the collector's intervals are set in two modules: they are held together.

The app (in Docker) and the collector (on the host) read their own settings, so neither can be
derived from the other when they run. Their defaults are paired here instead (design section 7):
a change to one fails this until the other, and the design's worked example, follow.
"""

from app_mission_control.modules.collector.adapters.system import (
    TIMEOUT_S,
)
from app_mission_control.modules.collector.domain.github_config import (
    GithubConfig,
)
from app_mission_control.modules.collector.domain.sessions_config import (
    SessionsConfig,
)
from app_mission_control.modules.collector.domain.system_config import (
    DEFAULT_INTERVAL_S,
)
from app_mission_control.modules.workstreams.settings import (
    WorkstreamsSettings,
)

CYCLE_S = 270
"""The worked example's GitHub cycle: 4.5 minutes from its start to its snapshot's stamp."""


def test_the_github_limit_is_twice_the_collectors_github_interval() -> None:
    limit_s = WorkstreamsSettings().github_stale_after_s
    interval_s = GithubConfig().interval_s
    assert (interval_s, limit_s) == (900, 1800)
    assert limit_s == 2 * interval_s


def test_the_worked_example_holds_for_the_defaults() -> None:
    """Section 7: healthy snapshots are 19.5 minutes apart; one miss makes that 34.5 to 39."""
    limit_s = WorkstreamsSettings().github_stale_after_s
    interval_s = GithubConfig().interval_s
    between_s = interval_s + CYCLE_S  # stamped at a cycle's end, then the wait
    assert between_s == 1170
    assert between_s <= limit_s  # a healthy source is never flagged
    # One missed cycle is not tolerated: the source goes stale, however the cycle was missed.
    # The wait for the next cycle starts where the missed one ended.
    skipped_s = 2 * interval_s + CYCLE_S  # skipped at the rate-limit floor: it returns at once
    failed_s = 2 * between_s  # failed at its very end
    assert (skipped_s, failed_s) == (2070, 2340)  # 34.5 and 39 minutes
    assert limit_s < skipped_s < failed_s
    assert (skipped_s - limit_s, failed_s - limit_s) == (270, 540)  # stale for 4.5 to 9 minutes


def test_the_system_limit_is_ten_of_the_collectors_system_intervals() -> None:
    limit_s = WorkstreamsSettings().system_stale_after_s
    assert (DEFAULT_INTERVAL_S, limit_s) == (30, 300)
    # One measurement may take its whole timeout, twice over, before the source is called stale.
    assert limit_s > 2 * (DEFAULT_INTERVAL_S + TIMEOUT_S)


def test_the_common_limit_is_fifteen_of_the_collectors_sessions_intervals() -> None:
    limit_s = WorkstreamsSettings().stale_after_s
    interval_s = SessionsConfig().interval_s
    assert (interval_s, limit_s) == (60, 900)
    assert limit_s == 15 * interval_s
