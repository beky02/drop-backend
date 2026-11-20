"""Return-to-telebirr allocation properties (ADR-007)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.money import Santim
from app.core.refunds import InsufficientRefundable, RefundableTopup, allocate_return
from tests.property._settings import PROPERTY
from tests.property._strategies import room, topups


@st.composite
def fundable(draw: st.DrawFn) -> tuple[list[RefundableTopup], Santim]:
    ts = draw(topups().filter(lambda t: room(t) > 0))
    return ts, Santim(draw(st.integers(1, room(ts))))


@PROPERTY
@given(fundable())
def test_allocation_sums_to_amount(case: tuple[list[RefundableTopup], Santim]) -> None:
    ts, amount = case
    allocs = allocate_return(ts, amount)
    assert sum(a for _, a in allocs) == amount
    assert all(a > 0 for _, a in allocs)


@PROPERTY
@given(fundable())
def test_allocation_never_exceeds_room(case: tuple[list[RefundableTopup], Santim]) -> None:
    ts, amount = case
    by_id = {t.order_id: t for t in ts}
    allocs = allocate_return(ts, amount)
    for oid, a in allocs:
        t = by_id[oid]
        assert a <= t.paid_santim - t.refunded_santim
    # newest first, greedily: input order kept, and every order before the last one used is drained
    order = [t.order_id for t in ts if t.order_id in {o for o, _ in allocs}]
    assert [o for o, _ in allocs] == order
    for oid, a in allocs[:-1]:
        assert a == by_id[oid].paid_santim - by_id[oid].refunded_santim


@PROPERTY
@given(topups(), st.integers(1, 10_000))
def test_over_asking_raises_with_exact_shortfall(ts: list[RefundableTopup], extra: int) -> None:
    amount = Santim(room(ts) + extra)
    with pytest.raises(InsufficientRefundable) as exc:
        allocate_return(ts, amount)
    assert exc.value.shortfall_santim == extra
