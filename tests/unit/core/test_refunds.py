from __future__ import annotations

import pytest

from app.core.money import Santim
from app.core.refunds import InsufficientRefundable, RefundableTopup, allocate_return


def T(order_id: str, paid: int, refunded: int = 0) -> RefundableTopup:  # noqa: N802 — reads like the CSV
    return RefundableTopup(order_id, Santim(paid), Santim(refunded))


def test_stops_once_amount_is_covered() -> None:
    assert allocate_return([T("T3", 10_000), T("T2", 5_000), T("T1", 5_000)], Santim(5_000)) == [
        ("T3", 5_000)
    ]


def test_exact_fit_across_orders() -> None:
    got = allocate_return([T("T2", 10_000, 6_000), T("T1", 5_000)], Santim(9_000))
    assert got == [("T2", 4_000), ("T1", 5_000)]


def test_skips_zero_room_orders() -> None:
    got = allocate_return([T("T3", 5_000, 5_000), T("T2", 0), T("T1", 5_000)], Santim(1))
    assert got == [("T1", 1)]


def test_insufficient_carries_shortfall() -> None:
    with pytest.raises(InsufficientRefundable) as exc:
        allocate_return([T("T2", 10_000, 6_000), T("T1", 5_000)], Santim(10_000))
    assert exc.value.amount_santim == 10_000
    assert exc.value.refundable_santim == 9_000
    assert exc.value.shortfall_santim == 1_000
    assert isinstance(exc.value, ValueError)


def test_insufficient_with_no_orders() -> None:
    with pytest.raises(InsufficientRefundable) as exc:
        allocate_return([], Santim(100))
    assert exc.value.shortfall_santim == 100


@pytest.mark.parametrize("amount", [0, -1])
def test_amount_must_be_positive(amount: int) -> None:
    with pytest.raises(ValueError, match="amount"):
        allocate_return([T("T1", 5_000)], Santim(amount))


@pytest.mark.parametrize(
    "bad",
    [T("T1", -1), T("T1", 5_000, -1), T("T1", 5_000, 5_001)],
)
def test_corrupt_order_rejected(bad: RefundableTopup) -> None:
    with pytest.raises(ValueError, match="T1") as exc:
        allocate_return([bad], Santim(1))
    assert not isinstance(exc.value, InsufficientRefundable)


def test_duplicate_order_rejected() -> None:
    # a bad JOIN that repeats an order would otherwise refund the same room twice
    with pytest.raises(ValueError, match="duplicate"):
        allocate_return([T("T1", 5_000), T("T1", 5_000)], Santim(8_000))


def test_accepts_a_one_shot_iterator() -> None:
    rows = iter([T("T2", 10_000), T("T1", 5_000)])
    assert allocate_return(rows, Santim(12_000)) == [("T2", 10_000), ("T1", 2_000)]


@pytest.mark.parametrize(
    ("topup", "amount"),
    [(T("T1", 5_000), 0.5), (T("T1", 5_000), True)],
)
def test_amount_must_be_int(topup: RefundableTopup, amount: object) -> None:
    with pytest.raises(TypeError):
        allocate_return([topup], amount)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad",
    [
        RefundableTopup("T1", 5000.0, Santim(0)),  # type: ignore[arg-type]
        RefundableTopup("T1", Santim(5000), True),  # type: ignore[arg-type]
    ],
)
def test_order_amounts_must_be_int(bad: RefundableTopup) -> None:
    with pytest.raises(TypeError):
        allocate_return([bad], Santim(1))


@pytest.mark.parametrize("order_id", ["", 7, None])
def test_order_id_must_be_non_empty_str(order_id: object) -> None:
    with pytest.raises(ValueError, match="order_id"):
        allocate_return([RefundableTopup(order_id, Santim(5_000), Santim(0))], Santim(1))  # type: ignore[arg-type]
