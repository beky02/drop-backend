"""contracts/golden/refund_alloc_cases.csv: return-to-telebirr refunds newest top-ups first (ADR-007)."""

from __future__ import annotations

import pytest

from app.core.money import Santim
from app.core.refunds import InsufficientRefundable, RefundableTopup, allocate_return
from tests.golden._golden import params


def _topups(cell: str) -> list[RefundableTopup]:
    out = []
    for item in cell.split(";"):
        order_id, paid, refunded = item.split(":")
        out.append(RefundableTopup(order_id, Santim(int(paid)), Santim(int(refunded))))
    return out


def _allocations(cell: str) -> list[tuple[str, int]]:
    return [(o, int(a)) for o, a in (item.split(":") for item in cell.split(";"))]


@pytest.mark.parametrize("row", params("refund_alloc_cases.csv", "case"))
def test_refund_alloc_case(row: dict[str, str]) -> None:
    topups = _topups(row["topups_newest_first"])
    amount = Santim(int(row["amount_santim"]))
    if row["expected"] == "INSUFFICIENT_REFUNDABLE":
        with pytest.raises(InsufficientRefundable):
            allocate_return(topups, amount)
    else:
        assert allocate_return(topups, amount) == _allocations(row["expected"])
