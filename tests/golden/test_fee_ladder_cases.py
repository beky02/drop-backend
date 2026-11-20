"""contracts/golden/fee_ladder_cases.csv: default ladder, next fee and spend so far (PRD §4.2, TDD §0)."""

from __future__ import annotations

import pytest

from app.core.fees import DEFAULT_ENTRY_FEE_SANTIM, DEFAULT_LADDER_SANTIM, fee_for, max_spend, next_fee
from tests.golden._golden import params, rows

NAME = "fee_ladder_cases.csv"
LADDER = DEFAULT_LADDER_SANTIM
ENTRY = DEFAULT_ENTRY_FEE_SANTIM


@pytest.mark.parametrize("row", params(NAME, "bid_number"))
def test_fee_ladder_case(row: dict[str, str]) -> None:
    n = int(row["bid_number"])
    assert fee_for(n, LADDER) == int(row["fee_santim"])
    assert next_fee(n - 1, LADDER) == int(row["fee_santim"])  # before bid n, the next fee is bid n's
    expected_next = int(row["next_fee_santim"]) if row["next_fee_santim"] else None
    assert next_fee(n, LADDER) == expected_next
    assert max_spend(ENTRY, LADDER[:n]) == int(row["cumulative_with_entry_santim"])


def test_max_spend_matches_last_row() -> None:
    last = rows(NAME)[-1]
    assert int(last["bid_number"]) == len(LADDER)
    assert max_spend(ENTRY, LADDER) == int(last["cumulative_with_entry_santim"])
