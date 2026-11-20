"""contracts/golden/ladder_validation_cases.csv: admin ladder guardrails (PRD §4.2, TDD §3.4)."""

from __future__ import annotations

import pytest

from app.core.fees import validate_ladder
from tests.golden._golden import params


@pytest.mark.parametrize("row", params("ladder_validation_cases.csv", "case"))
def test_ladder_validation_case(row: dict[str, str]) -> None:
    ladder_etb = [int(x) for x in row["ladder_etb"].split()]
    assert validate_ladder(ladder_etb, int(row["entry_etb"])) == row["expected"]
