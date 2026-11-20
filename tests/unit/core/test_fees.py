from __future__ import annotations

import pytest

from app.core.fees import (
    DEFAULT_ENTRY_FEE_SANTIM,
    DEFAULT_LADDER_SANTIM,
    MAX_BIDS,
    fee_for,
    max_spend,
    next_fee,
    validate_ladder,
)
from app.core.money import Santim, etb

L = DEFAULT_LADDER_SANTIM


def test_defaults() -> None:
    assert [f // 100 for f in L] == [2, 3, 5, 8, 10, 15, 20, 25, 30, 40]
    assert DEFAULT_ENTRY_FEE_SANTIM == etb(10)
    assert MAX_BIDS == 10
    assert max_spend(DEFAULT_ENTRY_FEE_SANTIM, L) == etb(168)  # TDD §0 #1
    assert max_spend(Santim(0), L) == etb(158)  # free entry: PRD §4.2


def test_fee_for() -> None:
    assert fee_for(1, L) == etb(2)
    assert fee_for(10, L) == etb(40)


@pytest.mark.parametrize("bid_number", [0, -1, 11])
def test_fee_for_out_of_range(bid_number: int) -> None:
    with pytest.raises(ValueError, match="bid_number"):
        fee_for(bid_number, L)


def test_next_fee() -> None:
    assert next_fee(0, L) == etb(2)
    assert next_fee(9, L) == etb(40)
    assert next_fee(10, L) is None
    short = [etb(5), etb(8)]
    assert next_fee(1, short) == etb(8)
    assert next_fee(2, short) is None


@pytest.mark.parametrize("bids_used", [-1, 11])
def test_next_fee_out_of_range(bids_used: int) -> None:
    with pytest.raises(ValueError, match="bids_used"):
        next_fee(bids_used, L)


def test_max_spend_of_prefix() -> None:
    assert max_spend(Santim(1000), L[:4]) == 2800
    assert max_spend(Santim(1000), []) == 1000


@pytest.mark.parametrize(
    ("ladder", "entry", "expected"),
    [
        ([], 0, "LADDER_LENGTH"),
        ([1] * 11, 0, "LADDER_LENGTH"),
        ([1] * 10, 0, "OK"),
        ([-1, 1], 0, "FEE_NOT_POSITIVE"),
        ([0, 100], 0, "FEE_NOT_POSITIVE"),  # not-positive is checked before the 50 cap
        ([51], 0, "FEE_ABOVE_50"),
        ([50], 0, "OK"),
        ([5, 3, 100], 0, "FEE_ABOVE_50"),  # the cap is checked before ordering
        ([5, 3], 99, "NOT_NON_DECREASING"),  # ordering before entry range
        ([2, 4, 3], 0, "STEP_ABOVE_1_7X"),  # first broken pair wins
        ([5, 3, 10], 0, "NOT_NON_DECREASING"),
        ([10, 17], 0, "OK"),  # exactly 1.7x
        ([10, 18], 0, "STEP_ABOVE_1_7X"),
        ([7, 7, 7], 0, "OK"),  # flat is fine
        ([2], -1, "ENTRY_OUT_OF_RANGE"),
        ([2], 51, "ENTRY_OUT_OF_RANGE"),
        ([2], 50, "OK"),
        ([40, 40, 40, 40, 40], 1, "TOTAL_ABOVE_200"),
        ([40, 40, 40, 40, 40], 0, "OK"),
    ],
)
def test_validate_ladder_order_of_checks(ladder: list[int], entry: int, expected: str) -> None:
    assert validate_ladder(ladder, entry) == expected
