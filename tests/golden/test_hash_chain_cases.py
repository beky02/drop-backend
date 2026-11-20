"""contracts/golden/hash_chain_cases.csv: per-drop fairness hash chain (TDD §8.1)."""

from __future__ import annotations

from datetime import datetime
from itertools import pairwise

import pytest

from app.core.clock import DEFAULT_PHASES
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.hashchain import h0, hn, iso_ms
from tests.golden._golden import comment_value, params, rows

NAME = "hash_chain_cases.csv"
DROP_ID = comment_value(NAME, "drop_id")
START_AT = comment_value(NAME, "start_at")


@pytest.mark.parametrize("row", params(NAME, "seq"))
def test_hash_chain_case(row: dict[str, str]) -> None:
    if row["seq"] == "0":
        assert [row["handle"], row["bid_number"], row["accepted_at"], row["prev_hash"]] == ["", "", "", ""]
        got = h0(DROP_ID, START_AT, DEFAULT_LADDER_SANTIM, DEFAULT_PHASES)
    else:
        got = hn(
            row["prev_hash"],
            DROP_ID,
            int(row["seq"]),
            row["handle"],
            int(row["bid_number"]),
            row["accepted_at"],
        )
        # iso_ms reproduces the golden timestamp format exactly
        assert iso_ms(datetime.fromisoformat(row["accepted_at"])) == row["accepted_at"]
    assert got == row["expected_hash"]


def test_chain_links() -> None:
    rs = rows(NAME)
    assert iso_ms(datetime.fromisoformat(START_AT)) == START_AT
    for prev, cur in pairwise(rs):
        assert int(cur["seq"]) == int(prev["seq"]) + 1
        assert cur["prev_hash"] == prev["expected_hash"]
