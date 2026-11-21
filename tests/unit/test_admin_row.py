"""`AdminDropRow.fundingRatio`: fees / cost, rounded half-up to 4 places from integers (money review L5)."""

from __future__ import annotations

import pytest

from app.modules.admin.schemas import funding_ratio_x10000


@pytest.mark.parametrize(
    ("fees", "cost", "expected"),
    [
        (109_995, 100_000, 11_000),  # 1.09995 → 1.1 (a floor would say 1.0999, under the PRD's 1.1 target)
        (109_994, 100_000, 10_999),
        (3_000, 3_300_000, 9),  # 0.000909… → 0.0009
        (0, 1, 0),
        (1, 3, 3_333),
        (2, 3, 6_667),
        (5, 20_000, 3),  # 2.5 → 3 (half up)
        (3_300_000, 3_300_000, 10_000),
    ],
)
def test_funding_ratio_rounds_half_up(fees: int, cost: int, expected: int) -> None:
    assert funding_ratio_x10000(fees, cost) == expected
