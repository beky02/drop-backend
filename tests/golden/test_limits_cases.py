"""contracts/golden/limits_cases.csv: daily then monthly spend limits; entry fees count (TDD §3.4)."""

from __future__ import annotations

import pytest

from app.core.limits import limit_check
from app.core.money import Santim
from tests.golden._golden import params


@pytest.mark.parametrize("row", params("limits_cases.csv", "case"))
def test_limits_case(row: dict[str, str]) -> None:
    result = limit_check(
        Santim(int(row["daily_limit_santim"])),
        Santim(int(row["today_spent_santim"])),
        Santim(int(row["monthly_limit_santim"])),
        Santim(int(row["month_spent_santim"])),
        Santim(int(row["charge_santim"])),
    )
    assert result == row["expected"]
