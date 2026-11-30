"""`core.reports` properties (B11): shares stay in range and agree with exact fractions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from fractions import Fraction

from hypothesis import given
from hypothesis import strategies as st

from app.core.limits import ADDIS_ABABA, addis_date, addis_month_key
from app.core.reports import FULL_BP, addis_month_bounds, addis_month_bounds_at, share_bp, top_share_bp
from tests.property._settings import PROPERTY

spends = st.lists(st.integers(1, 10_000_000), max_size=300)


@PROPERTY
@given(st.integers(0, 10**12), st.integers(0, 10**12))
def test_share_bp_is_the_exact_fraction_rounded_half_up(a: int, b: int) -> None:
    part, whole = min(a, b), max(a, b)
    got = share_bp(part, whole)
    if whole == 0:
        assert got == 0
        return
    exact = Fraction(part * FULL_BP, whole)
    assert exact - Fraction(1, 2) < got <= exact + Fraction(1, 2)  # half up
    assert 0 <= got <= FULL_BP


@PROPERTY
@given(spends, st.integers(1, 100))
def test_top_share_bounds(amounts: list[int], percent: int) -> None:
    k, share = top_share_bp(amounts, percent)
    if not amounts:
        assert (k, share) == (0, 0)
        return
    assert 1 <= k <= len(amounts)
    assert k * 100 >= len(amounts) * percent > (k - 1) * 100  # k = ceil(n × p / 100)
    assert share >= share_bp(k, len(amounts)) - 1  # the top k hold at least their head-count share
    if k == len(amounts):
        assert share == FULL_BP
    if percent < 100:
        assert top_share_bp(amounts, percent + 1)[1] >= share  # a bigger top never holds less


ONE_MS = timedelta(milliseconds=1)
# Hypothesis takes naive bounds and adds the zone itself
instants = st.datetimes(datetime(2000, 1, 1), datetime(2099, 12, 31, 20, 59), timezones=st.just(UTC))  # noqa: DTZ001


@PROPERTY
@given(instants)
def test_month_bounds_at_hold_the_instant(at: datetime) -> None:
    """B22e (`Me.stats.monthWins`): [start, end) holds `at`; both are Addis midnight on a 1st, a month apart;
    the same month as `addis_month_bounds` and `addis_month_key` name."""
    start, end = addis_month_bounds_at(at)
    assert start <= at < end
    for bound in (start, end):
        local = bound.astimezone(ADDIS_ABABA)
        assert (local.day, local.hour, local.minute, local.second, local.microsecond) == (1, 0, 0, 0, 0)
    assert 28 <= (end - start).days <= 31
    month = addis_date(at)
    assert (start, end) == addis_month_bounds(f"{month.year:04d}-{month.month:02d}")
    assert (
        addis_month_key(start) == addis_month_key(at) == addis_month_key(end - ONE_MS) != addis_month_key(end)
    )
