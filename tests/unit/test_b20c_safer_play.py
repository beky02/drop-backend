"""B20c: the play gate with safer play off (ADR-021 §3). No database: `BidLimits` is the row the bid path
read.

While `SAFER_PLAY_ENABLED` is off a break no longer stops a join or a bid; an exclusion set by DROP
operations still does. With it on, nothing changes (B04's order: EXCLUDED, then ON_BREAK with `breakUntil`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.limits import DEFAULT_DAILY_LIMIT_SANTIM, DEFAULT_MONTHLY_LIMIT_SANTIM, LimitState
from app.modules.limits.interface import BidLimits
from app.shared.errors import ErrorCode, ProblemError

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(days=7)
DEFAULTS = LimitState(DEFAULT_DAILY_LIMIT_SANTIM, DEFAULT_MONTHLY_LIMIT_SANTIM)


def _limits(*, break_until: datetime | None = None, excluded_until: datetime | None = None) -> BidLimits:
    return BidLimits(DEFAULTS, break_until, excluded_until)


def test_play_gate_skips_the_break_while_off() -> None:
    _limits(break_until=LATER).check_play(NOW, safer_play=False)  # no ON_BREAK


def test_play_gate_checks_the_break_while_on() -> None:
    with pytest.raises(ProblemError) as err:
        _limits(break_until=LATER).check_play(NOW, safer_play=True)
    assert err.value.code is ErrorCode.ON_BREAK and err.value.status == 409


def test_play_gate_is_on_unless_told() -> None:
    """The protective side by default: only the routers turn it off, from the settings (plan D5)."""
    with pytest.raises(ProblemError) as err:
        _limits(break_until=LATER).check_play(NOW)
    assert err.value.code is ErrorCode.ON_BREAK


@pytest.mark.parametrize("safer_play", [False, True])
def test_play_gate_keeps_the_exclusion_while_off(safer_play: bool) -> None:
    with pytest.raises(ProblemError) as err:
        _limits(break_until=LATER, excluded_until=LATER).check_play(NOW, safer_play=safer_play)
    assert err.value.code is ErrorCode.EXCLUDED  # checked first, whatever the setting


def test_the_break_still_running_is_what_the_bidders_you_shows() -> None:
    """Plan D8: with safer play off a bid on a break goes through; its `you` shows the break as `/me` does."""
    assert _limits(break_until=LATER).break_at(NOW) == LATER
    assert _limits(break_until=NOW).break_at(NOW) is None  # over at `now`
    assert _limits().break_at(NOW) is None
