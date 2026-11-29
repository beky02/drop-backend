from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.fees import (
    DEFAULT_ENTRY_FEE_SANTIM,
    DEFAULT_LADDER_SANTIM,
    MAX_BIDS,
    fee_for,
    gross_spend,
    max_spend,
    next_fee,
    require_ladder,
    validate_ladder,
    validate_ladder_santim,
)
from app.core.money import Santim, etb

L = DEFAULT_LADDER_SANTIM


def test_defaults() -> None:
    assert [f // 100 for f in L] == [2, 3, 5, 8, 10, 15, 20, 25, 30, 40]
    assert etb(10) == DEFAULT_ENTRY_FEE_SANTIM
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
    assert max_spend(Santim(0), L[:1]) == 200


@pytest.mark.parametrize(
    "bad",
    [[], [etb(1)] * 11, [Santim(0)], [Santim(-100)], [etb(2), Santim(-1)]],
)
def test_stored_ladder_must_be_sane(bad: list[Santim]) -> None:
    # a negative fee would turn BID_DEBIT -fee into a credit
    with pytest.raises(ValueError, match="ladder"):
        require_ladder(bad)
    with pytest.raises(ValueError, match="ladder"):
        fee_for(1, bad)
    with pytest.raises(ValueError, match="ladder"):
        next_fee(0, bad)
    with pytest.raises(ValueError, match="ladder"):
        max_spend(Santim(0), bad)


@pytest.mark.parametrize("bad", [[2.5], [True], [Decimal("200")]])
def test_stored_ladder_must_be_int(bad: list[Santim]) -> None:
    with pytest.raises(TypeError):
        fee_for(1, bad)


def test_max_spend_rejects_bad_entry() -> None:
    with pytest.raises(ValueError, match="entry"):
        max_spend(Santim(-1), L)
    with pytest.raises(TypeError):
        max_spend(10.0, L)  # type: ignore[arg-type]


def test_indices_must_be_int() -> None:
    with pytest.raises(TypeError):
        fee_for(1.0, L)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        next_fee(True, L)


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
        ([50] * 5, 60, "ENTRY_OUT_OF_RANGE"),  # entry range before the 200 total
        ([20, 40, 50, 50, 50], 0, "STEP_ABOVE_1_7X"),  # pair checks before the 200 total
        ([0] * 11, 0, "LADDER_LENGTH"),  # length before not-positive
    ],
)
def test_validate_ladder_order_of_checks(ladder: list[int], entry: int, expected: str) -> None:
    assert validate_ladder(ladder, entry) == expected


@pytest.mark.parametrize(("ladder", "entry"), [([2.5, 4.25], 0), ([True, True], False), ([2, 3], 1.0)])
def test_validate_ladder_rejects_non_int(ladder: list[int], entry: int) -> None:
    with pytest.raises(TypeError):
        validate_ladder(ladder, entry)


def test_validate_ladder_santim_delegates_for_whole_etb() -> None:
    assert validate_ladder_santim(L, DEFAULT_ENTRY_FEE_SANTIM) == "OK"
    assert validate_ladder_santim([etb(51)], Santim(0)) == "FEE_ABOVE_50"
    assert validate_ladder_santim([etb(20), etb(30), etb(40), etb(50), etb(50)], etb(11)) == "TOTAL_ABOVE_200"


@pytest.mark.parametrize(
    ("ladder", "entry"),
    [
        ([2099, 3099, 4099, 5099, 5099], 1099),  # floors to an OK ladder, but is ETB 205.94 with a 50.99 fee
        ([250], 0),
        ([200], 1050),
        ([-150], 0),
    ],
)
def test_validate_ladder_santim_rejects_part_etb(ladder: list[int], entry: int) -> None:
    with pytest.raises(ValueError, match="whole ETB"):
        validate_ladder_santim([Santim(x) for x in ladder], Santim(entry))


def test_validate_ladder_santim_rejects_non_int() -> None:
    with pytest.raises(TypeError):
        validate_ladder_santim([200.0], Santim(0))  # type: ignore[list-item]


def test_gross_spend() -> None:
    """B22b: the entry fee + the balance bid fees, before any refund (B23a money NIT 4's one formula)."""
    assert gross_spend(1000, 500) == 1500
    assert gross_spend(0, 0) == 0
    with pytest.raises(ValueError):
        gross_spend(-1, 0)
    with pytest.raises(ValueError):
        gross_spend(0, -1)
    with pytest.raises(TypeError):
        gross_spend(Decimal("1000"), 0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        gross_spend(1000, True)
