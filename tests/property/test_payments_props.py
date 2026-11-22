"""B09 money properties, over any order of notifies, query answers and refund answers."""

from __future__ import annotations

from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from app.core.money import BALANCE_CAP_SANTIM, Santim
from app.core.payments import FINAL_REFUSALS, WINDOW_EXPIRED, decide_payment, refund_outcome, refundable
from app.core.refunds import allocate_return
from tests.property._settings import PROPERTY
from tests.property._strategies import room, topups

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
        if decided in ("CREDIT", "OVER_CAP"):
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


CODES = st.sampled_from([*sorted(FINAL_REFUSALS), WINDOW_EXPIRED, "SOMETHING_ELSE", None])


@PROPERTY
@given(
    st.lists(
        st.tuples(st.sampled_from(["SUCCEEDED", "FAILED", "PENDING"]), CODES, st.booleans()), max_size=15
    ),
    st.booleans(),
)
def test_never_reversed_after_a_possible_success(
    answers: list[tuple[Any, Any, bool]], reversible: bool
) -> None:
    """A reversal only follows a first-attempt refusal telebirr is known to mean, or its signed last word."""
    status = "SENT"
    for attempts, (state, code, from_notify) in enumerate(answers, 1):
        if status in ("SUCCEEDED", "FAILED"):
            break  # final: a later answer only opens a case
        got = refund_outcome(state, code, attempts=attempts, from_notify=from_notify, reversible=reversible)
        if got == "FAILED":
            assert reversible
            assert state == "FAILED"
            assert code != WINDOW_EXPIRED
            assert from_notify or (attempts == 1 and code in FINAL_REFUSALS)
        if got != "RETRY":
            status = got


@PROPERTY
@given(topups(), st.integers(0, 200_000))
def test_refundable_is_exactly_what_allocates(ts: Any, balance: int) -> None:
    most = refundable(Santim(balance), ts)
    assert most == min(balance, room(ts))
    if most > 0:
        assert sum(amount for _, amount in allocate_return(ts, most)) == most
