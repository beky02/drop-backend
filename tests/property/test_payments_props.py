"""B09, B09g money properties, over any order of notifies, query answers, top-ups and spends."""

from __future__ import annotations

from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from app.core.money import BALANCE_CAP_SANTIM, Santim
from app.core.payments import (
    cap_used,
    credits_that_fit,
    decide_payment,
    fits_under_cap,
    topup_room,
)
from tests.property._settings import PROPERTY

STATES = st.sampled_from(["PENDING", "PAID", "FAILED", "EXPIRED"])
AMOUNT = 5000


@PROPERTY
@given(
    st.lists(st.tuples(STATES, st.sampled_from([AMOUNT, AMOUNT + 1])), max_size=15),
    st.integers(0, 150_000),
)
def test_any_interleaving_at_most_one_credit(events: list[tuple[Any, int]], balance: int) -> None:
    status: Any = "PENDING"
    moved, start = 0, balance
    for state, amount in events:
        decided = decide_payment(status, Santim(AMOUNT), state, Santim(amount), Santim(balance))
        if decided in ("CREDIT", "WAIT"):
            assert amount == AMOUNT
            assert state == "PAID"
            status, moved = "PAID", moved + 1
            if decided == "CREDIT":
                balance += AMOUNT
                assert balance <= BALANCE_CAP_SANTIM
        elif decided == "MARK_FAILED":
            status = "FAILED"
        elif decided == "MARK_EXPIRED":
            status = "EXPIRED"
    assert moved == int(("PAID", AMOUNT) in events)  # at most once, and a real payment is never ignored
    assert balance - start in (0, AMOUNT)


@PROPERTY
@given(st.integers(0, 200_000), st.lists(st.integers(1, 100_000), max_size=8))
def test_waiting_credits_never_pass_the_cap_and_leave_none_that_fits(
    balance: int, waiting: list[int]
) -> None:
    picked = credits_that_fit(Santim(balance), [Santim(amount) for amount in waiting])
    assert picked == sorted(set(picked))
    after = balance + sum(waiting[index] for index in picked)
    if picked:
        assert after <= BALANCE_CAP_SANTIM
    for index, amount in enumerate(waiting):
        if index not in picked:
            assert after + amount > BALANCE_CAP_SANTIM


@PROPERTY
@given(
    st.lists(
        st.tuples(st.sampled_from(["OPEN", "PAY", "CLOSE", "SPEND", "SWEEP"]), st.integers(1, 100_000)),
        max_size=30,
    )
)
def test_reserved_room_means_no_payment_waits(steps: list[tuple[str, int]]) -> None:
    """ADR-016: with no refund arriving meanwhile, a payment that reserved its room always fits."""
    balance = 0
    open_orders: list[int] = []
    for step, amount in steps:
        reserved = cap_used(Santim(balance), Santim(sum(open_orders)))
        if step == "OPEN" and fits_under_cap(reserved, Santim(amount)):
            open_orders.append(amount)
        elif step == "PAY" and open_orders:
            paid = open_orders.pop(amount % len(open_orders))
            decided = decide_payment("PENDING", Santim(paid), "PAID", Santim(paid), Santim(balance))
            assert decided == "CREDIT"
            balance += paid
        elif step == "CLOSE" and open_orders:
            open_orders.pop()
        elif step == "SPEND":
            balance -= min(balance, amount)
        committed = balance + sum(open_orders)
        assert committed <= BALANCE_CAP_SANTIM
        room = topup_room(cap_used(Santim(balance), Santim(sum(open_orders))))
        assert room == BALANCE_CAP_SANTIM - committed
