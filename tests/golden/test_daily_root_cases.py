"""contracts/golden/daily_root_cases.csv: the daily root over a day's final hashes (B11, README)."""

from __future__ import annotations

import pytest

from app.core.hashchain import EMPTY_DAY_ROOT, daily_root
from tests.golden._golden import header_comment, params, rows

NAME = "daily_root_cases.csv"


@pytest.mark.parametrize("row", params(NAME, "case"))
def test_daily_root_case(row: dict[str, str]) -> None:
    hashes = row["final_hashes"].split()
    assert daily_root(hashes) == row["expected_root"]


def test_empty_day_row_is_the_empty_hash() -> None:
    empty = [r for r in rows(NAME) if r["final_hashes"] == ""]
    assert [r["expected_root"] for r in empty] == [EMPTY_DAY_ROOT]


def test_a_case_is_unsorted() -> None:
    """At least one row gives its hashes out of order, so a client that forgets to sort fails it."""
    assert any((hs := r["final_hashes"].split()) != sorted(hs) for r in rows(NAME))
    assert "sorted" in header_comment(NAME)
