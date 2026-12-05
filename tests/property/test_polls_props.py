"""B34 criterion 1: the shares of a poll add to exactly 100 when there are votes (`app.core.polls.percents`,
largest remainder), over many vote counts."""

from __future__ import annotations

from fractions import Fraction

from hypothesis import given
from hypothesis import strategies as st

from app.core.polls import MAX_OPTIONS, MIN_OPTIONS, percents
from tests.property._settings import PROPERTY

# Up to 10,000 voters (spec §2) and well past it; small counts often, where rounding bites hardest
COUNT = st.one_of(st.integers(0, 5), st.integers(0, 10_000), st.integers(0, 10**9))
COUNTS = st.lists(COUNT, min_size=MIN_OPTIONS, max_size=MAX_OPTIONS).map(tuple)


@PROPERTY
@given(COUNTS)
def test_shares_add_to_100_or_are_all_0(counts: tuple[int, ...]) -> None:
    shares = percents(counts)
    assert len(shares) == len(counts)
    assert all(isinstance(s, int) and 0 <= s <= 100 for s in shares)
    assert sum(shares) == (100 if sum(counts) else 0)


@PROPERTY
@given(COUNTS)
def test_each_share_is_its_exact_share_rounded_down_or_up(counts: tuple[int, ...]) -> None:
    total = sum(counts)
    for count, share in zip(counts, percents(counts), strict=True):
        exact = Fraction(100 * count, total) if total else Fraction(0)
        assert share in (exact.__floor__(), exact.__ceil__())
        if exact.denominator == 1:
            assert share == exact  # a whole share is never moved


@PROPERTY
@given(COUNTS)
def test_more_votes_never_show_a_smaller_share(counts: tuple[int, ...]) -> None:
    shares = percents(counts)
    for i, (a, sa) in enumerate(zip(counts, shares, strict=True)):
        for b, sb in zip(counts[i + 1 :], shares[i + 1 :], strict=True):
            if a > b:
                assert sa >= sb
            if b > a:
                assert sb >= sa
            if a == 0:
                assert sa == 0  # an option nobody picked shows 0


@PROPERTY
@given(COUNTS)
def test_the_same_counts_give_the_same_shares(counts: tuple[int, ...]) -> None:
    assert percents(counts) == percents(tuple(counts))
    assert percents(counts) == percents(list(counts))  # any sequence
