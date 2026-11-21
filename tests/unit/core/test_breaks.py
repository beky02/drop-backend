"""core.breaks: take a break / self-exclusion end times (PRD §5.3 S7, §7.2; plan D6)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.core.breaks import BREAK_DURATIONS, add_months_addis, break_end, extend_break

NOW = datetime(2026, 11, 21, 9, 30, 15, 123000, tzinfo=UTC)


@pytest.mark.parametrize(
    ("duration", "delta"),
    [("24h", timedelta(hours=24)), ("7d", timedelta(days=7)), ("30d", timedelta(days=30))],
)
def test_fixed_durations(duration: str, delta: timedelta) -> None:
    assert break_end(NOW, duration) == NOW + delta  # type: ignore[arg-type]


def test_six_months_is_calendar_months_in_addis() -> None:
    assert break_end(NOW, "6m") == datetime(2027, 5, 21, 9, 30, 15, 123000, tzinfo=UTC)
    # 22:00 UTC on 31 Aug is 01:00 on 1 Sep in Addis → 1 Mar in Addis → 28 Feb 22:00 UTC
    late = datetime(2026, 8, 31, 22, 0, tzinfo=UTC)
    assert break_end(late, "6m") == datetime(2027, 2, 28, 22, 0, tzinfo=UTC)
    assert break_end(late, "6m").tzinfo is UTC


def test_month_end_clamp() -> None:
    eat = timezone(timedelta(hours=3))
    assert add_months_addis(datetime(2026, 8, 31, 12, 0, tzinfo=eat), 6) == datetime(
        2027, 2, 28, 9, 0, tzinfo=UTC
    )
    assert add_months_addis(datetime(2027, 8, 31, 12, 0, tzinfo=eat), 6) == datetime(
        2028, 2, 29, 9, 0, tzinfo=UTC
    )  # leap year
    assert add_months_addis(datetime(2026, 12, 15, 12, 0, tzinfo=eat), 1) == datetime(
        2027, 1, 15, 9, 0, tzinfo=UTC
    )


def test_extend_never_shortens() -> None:
    long_end = break_end(NOW, "30d")
    assert extend_break(long_end, NOW, "24h") == long_end
    assert extend_break(None, NOW, "24h") == NOW + timedelta(hours=24)
    expired = NOW - timedelta(days=1)
    assert extend_break(expired, NOW, "7d") == NOW + timedelta(days=7)


def test_durations_listed() -> None:
    assert BREAK_DURATIONS == ("24h", "7d", "30d", "6m")


def test_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        break_end(NOW, "1y")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        break_end(NOW.replace(tzinfo=None), "24h")
    with pytest.raises(ValueError):
        add_months_addis(NOW, -1)
    with pytest.raises(TypeError):
        add_months_addis(NOW, 1.5)  # type: ignore[arg-type]
