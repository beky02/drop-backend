from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from app.core.limits import ADDIS_ABABA, addis_date, addis_day_key, addis_month_key, limit_check
from app.core.money import Santim


def _check(daily: int, today: int, monthly: int, month: int, charge: int) -> str:
    return limit_check(Santim(daily), Santim(today), Santim(monthly), Santim(month), Santim(charge))


def test_limit_check() -> None:
    assert _check(30_000, 0, 200_000, 0, 30_000) == "OK"  # exactly at the limit is allowed
    assert _check(30_000, 0, 200_000, 0, 30_001) == "LIMIT_REACHED_DAILY"
    assert _check(30_000, 0, 20_000, 0, 25_000) == "LIMIT_REACHED_MONTHLY"
    assert _check(30_000, 30_000, 200_000, 200_000, 1) == "LIMIT_REACHED_DAILY"  # daily checked first
    assert _check(30_000, 30_000, 200_000, 0, 0) == "OK"


def test_limit_check_after_lowered_limit() -> None:
    # the user lowered the daily limit below what they already spent today
    assert _check(10_000, 12_000, 200_000, 12_000, 0) == "LIMIT_REACHED_DAILY"


def test_limit_check_rejects_negative_charge() -> None:
    with pytest.raises(ValueError, match="charge"):
        _check(30_000, 0, 200_000, 0, -1)


def test_addis_day_boundary_is_21_utc() -> None:
    assert addis_day_key(datetime(2026, 11, 18, 20, 59, 59, 999_999, tzinfo=UTC)) == "D:2026-11-18"
    assert addis_day_key(datetime(2026, 11, 18, 21, 0, tzinfo=UTC)) == "D:2026-11-19"
    assert addis_date(datetime(2026, 11, 18, 21, 0, tzinfo=UTC)) == date(2026, 11, 19)


def test_addis_month_rollover() -> None:
    assert addis_month_key(datetime(2026, 11, 30, 20, 59, tzinfo=UTC)) == "M:2026-11"
    assert addis_month_key(datetime(2026, 11, 30, 21, 0, tzinfo=UTC)) == "M:2026-12"
    assert addis_month_key(datetime(2026, 12, 31, 21, 0, tzinfo=UTC)) == "M:2027-01"


def test_keys_accept_any_aware_offset() -> None:
    plus_one = timezone(timedelta(hours=1))
    assert addis_day_key(datetime(2026, 11, 18, 22, 30, tzinfo=plus_one)) == "D:2026-11-19"


def test_naive_rejected() -> None:
    naive = datetime(2026, 11, 18, 12, 0)  # noqa: DTZ001 — deliberately naive
    with pytest.raises(ValueError, match="timezone-aware"):
        addis_day_key(naive)


def test_fixed_offset_matches_tz_database() -> None:
    """D1: Africa/Addis_Ababa has been a fixed UTC+3 since 1936; check it against the IANA database."""
    try:
        tz = ZoneInfo("Africa/Addis_Ababa")
    except ZoneInfoNotFoundError:  # pragma: no cover — only on hosts without a tz database
        pytest.skip("no tz database on this host")
    assert ADDIS_ABABA.utcoffset(None) == timedelta(hours=3)
    day = datetime(2020, 1, 1, 12, tzinfo=UTC)
    while day.year < 2036:
        assert tz.utcoffset(day) == timedelta(hours=3), day
        day += timedelta(days=1)


@pytest.mark.parametrize("position", range(5))
def test_negative_inputs_rejected(position: int) -> None:
    args = [30_000, 0, 200_000, 0, 1_000]
    args[position] = -1
    with pytest.raises(ValueError, match=">= 0"):
        _check(*args)


@pytest.mark.parametrize("bad", [0.5, True, Decimal("1")])
@pytest.mark.parametrize("position", range(5))
def test_non_int_inputs_rejected(position: int, bad: object) -> None:
    args: list[object] = [30_000, 0, 200_000, 0, 1_000]
    args[position] = bad
    with pytest.raises(TypeError):
        limit_check(*args)  # type: ignore[arg-type]
