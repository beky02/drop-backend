"""`core.reports` properties (B11): shares stay in range and agree with exact fractions."""

from __future__ import annotations

from fractions import Fraction

from hypothesis import given
from hypothesis import strategies as st

from app.core.reports import FULL_BP, share_bp, top_share_bp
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
