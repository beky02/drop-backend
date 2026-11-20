"""Fee ladder properties (PRD §4.2, TDD §3.4)."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.core.fees import MAX_BIDS, fee_for, max_spend, next_fee, validate_ladder
from app.core.money import Santim, etb
from tests.property._settings import PROPERTY
from tests.property._strategies import valid_ladder_etb

ladders = st.lists(st.integers(1, 10_000).map(Santim), min_size=1, max_size=MAX_BIDS)


@PROPERTY
@given(ladders, st.integers(0, 5_000).map(Santim))
def test_cumulative_fees_never_exceed_max_spend(ladder: list[Santim], entry: Santim) -> None:
    cap = max_spend(entry, ladder)
    spent = entry
    bids_used = 0
    while (fee := next_fee(bids_used, ladder)) is not None:
        assert fee == fee_for(bids_used + 1, ladder)
        spent = Santim(spent + fee)
        bids_used += 1
        assert spent <= cap
    assert spent == cap
    assert bids_used == len(ladder) <= MAX_BIDS


@PROPERTY
@given(valid_ladder_etb())
def test_valid_ladders_cap_spend_at_200_etb(case: tuple[list[int], int]) -> None:
    ladder_etb, entry_etb = case
    assert validate_ladder(ladder_etb, entry_etb) == "OK"
    assert max_spend(etb(entry_etb), [etb(f) for f in ladder_etb]) <= etb(200)
