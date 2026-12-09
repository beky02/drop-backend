"""`core.reports` (B11): report ratios from integers (no float or Decimal on money)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.core.limits import addis_date, addis_month_key
from app.core.reports import (
    addis_day_bounds,
    addis_month_bounds,
    addis_month_bounds_at,
    funding_ratio_x10000,
    mean_half_up,
    month_days,
    share_bp,
    top_share_bp,
)


@pytest.mark.parametrize(
    ("total", "count", "expected"),
    [
        (0, 1, 0),
        (9, 1, 9),
        (5, 2, 3),  # 2.5 → 3: half up
        (15, 10, 2),  # 1.5 → 2
        (14, 10, 1),  # 1.4 → 1
        (25, 10, 3),  # 2.5 → 3
        (7, 3, 2),  # 2.33 → 2
        (8, 3, 3),  # 2.67 → 3
        (10**15 + 5, 10, 10**14 + 1),  # 1e14 + 0.5 → up, exact past a float's 53 bits
    ],
)
def test_mean_half_up(total: int, count: int, expected: int) -> None:
    """B37: `averageSpentSantim`, the .5 case rounding up."""
    assert mean_half_up(total, count) == expected


@pytest.mark.parametrize(("total", "count"), [(-1, 2), (5, 0), (5, -1), (1.5, 2), (5, True), ("5", 2)])
def test_mean_half_up_refuses(total: object, count: object) -> None:
    with pytest.raises((ValueError, TypeError)):
        mean_half_up(total, count)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("part", "whole", "expected"),
    [
        (0, 0, 0),
        (5, 0, 0),
        (0, 7, 0),
        (1, 3, 3333),
        (2, 3, 6667),
        (1, 8, 1250),
        (1, 20_000, 1),
        (1, 20_001, 0),
    ],
)
def test_share_bp_rounds_half_up(part: int, whole: int, expected: int) -> None:
    assert share_bp(part, whole) == expected


def test_share_bp_refuses_negatives_and_non_ints() -> None:
    with pytest.raises(ValueError):
        share_bp(-1, 3)
    with pytest.raises(ValueError):
        share_bp(4, 3)
    with pytest.raises(TypeError):
        share_bp(1.0, 3)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        share_bp(True, 3)


@pytest.mark.parametrize(
    ("fees", "cost", "expected"),
    [(0, 100, 0), (109_995, 100_000, 11_000), (109_994, 100_000, 10_999), (1, 3, 3333), (2, 3, 6667)],
)
def test_funding_ratio_half_up(fees: int, cost: int, expected: int) -> None:
    assert funding_ratio_x10000(fees, cost) == expected


def test_funding_ratio_needs_a_cost() -> None:
    with pytest.raises(ValueError):
        funding_ratio_x10000(1, 0)
    with pytest.raises(ValueError):
        funding_ratio_x10000(-1, 10)


def test_top_share_empty() -> None:
    assert top_share_bp([], 5) == (0, 0)


def test_top_share_one_spender_is_everything() -> None:
    assert top_share_bp([700], 1) == (1, 10_000)


def test_top_share_ceil_of_the_count() -> None:
    spends = [100] * 99 + [10_000]  # 100 spenders: top 1 % = 1, top 5 % = 5
    assert top_share_bp(spends, 1) == (1, share_bp(10_000, 19_900))
    assert top_share_bp(spends, 5) == (5, share_bp(10_400, 19_900))
    assert top_share_bp([1, 1, 1], 5) == (1, 3333)  # ceil(3 × 5 %) = 1


def test_top_share_order_does_not_matter() -> None:
    assert top_share_bp([3, 1, 2, 9, 4], 20) == top_share_bp([9, 4, 3, 2, 1], 20) == (1, share_bp(9, 19))


@pytest.mark.parametrize("bad", [[0], [-5], [1.5], [True]], ids=["zero", "negative", "float", "bool"])
def test_top_share_spends_are_positive_ints(bad: list[object]) -> None:
    with pytest.raises((TypeError, ValueError)):
        top_share_bp(bad, 5)  # type: ignore[arg-type]


@pytest.mark.parametrize("percent", [0, 101, -1])
def test_top_share_percent_range(percent: int) -> None:
    with pytest.raises(ValueError):
        top_share_bp([1], percent)


# ---------------------------------------------------------------- Addis periods
def test_addis_day_bounds_are_21_utc() -> None:
    start, end = addis_day_bounds(date(2026, 12, 1))
    assert start == datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 1, 21, 0, tzinfo=UTC)
    assert addis_date(start) == date(2026, 12, 1) and addis_date(end) == date(2026, 12, 2)


def test_addis_month_bounds() -> None:
    assert addis_month_bounds("2026-12") == (
        datetime(2026, 11, 30, 21, 0, tzinfo=UTC),
        datetime(2026, 12, 31, 21, 0, tzinfo=UTC),
    )
    assert addis_month_bounds("2026-02")[1] - addis_month_bounds("2026-02")[0] == timedelta(days=28)
    assert addis_month_bounds("2099-12")[1] == datetime(2099, 12, 31, 21, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "bad", ["2026-13", "2026-00", "1999-12", "2100-01", "2026-1", "26-01", "2026-01-01", 202601]
)
def test_addis_month_bounds_refuses(bad: object) -> None:
    with pytest.raises(ValueError):
        addis_month_bounds(bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------- B22e: the month holding an instant
DEC_START = datetime(2026, 11, 30, 21, 0, tzinfo=UTC)  # Addis midnight, 1 December 2026
ONE_MS = timedelta(milliseconds=1)


def test_month_bounds_at_the_addis_month_start() -> None:
    """`Me.stats.monthWins`' month: Addis midnight on the 1st (21:00 UTC the evening before) to the next."""
    december = (DEC_START, datetime(2026, 12, 31, 21, 0, tzinfo=UTC))
    assert addis_month_bounds_at(DEC_START) == december
    assert addis_month_bounds_at(DEC_START - ONE_MS) == addis_month_bounds("2026-11")
    assert addis_month_bounds_at(december[1] - ONE_MS) == december
    assert addis_month_bounds_at(december[1])[0] == december[1]  # 1 January 2027, Addis


def test_month_bounds_at_a_new_year() -> None:
    assert addis_month_bounds_at(datetime(2026, 12, 31, 22, 0, tzinfo=UTC)) == (
        datetime(2026, 12, 31, 21, 0, tzinfo=UTC),
        datetime(2027, 1, 31, 21, 0, tzinfo=UTC),
    )


def test_month_bounds_at_any_zone_is_the_same_instant() -> None:
    plus_three = timezone(timedelta(hours=3))
    assert addis_month_bounds_at(datetime(2026, 12, 1, 0, 0, tzinfo=plus_three)) == addis_month_bounds(
        "2026-12"
    )
    assert addis_month_bounds_at(datetime(2026, 12, 1, 2, 59, tzinfo=timezone(timedelta(hours=6)))) == (
        addis_month_bounds("2026-11")
    )


def test_month_bounds_at_refuses_a_naive_time() -> None:
    with pytest.raises(ValueError):
        addis_month_bounds_at(datetime(2026, 12, 1, 12, 0))  # noqa: DTZ001 — deliberately naive


def test_month_bounds_at_agrees_with_the_month_key() -> None:
    for at in (DEC_START - ONE_MS, DEC_START, datetime(2028, 2, 29, 20, 59, tzinfo=UTC)):
        start, end = addis_month_bounds_at(at)
        assert addis_month_key(start) == addis_month_key(at) == addis_month_key(end - ONE_MS)
        assert addis_month_key(end) != addis_month_key(at)


def test_month_days() -> None:
    assert month_days("2026-02") == [date(2026, 2, d) for d in range(1, 29)]
    assert len(month_days("2028-02")) == 29
