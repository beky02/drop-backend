"""B09 money properties, over any order of notifies, query answers and refund answers."""

from __future__ import annotations

from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from app.core.money import BALANCE_CAP_SANTIM, Santim
from app.core.payments import (
    FINAL_REFUSALS,
    WINDOW_EXPIRED,
    cap_used,
    decide_payment,
    fits_under_cap,
    refund_outcome,
    refundable,
    topup_room,
)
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
        st.tuples(
            st.sampled_from(["SUCCEEDED", "FAILED", "PENDING"]),
            CODES,
            st.booleans(),  # sent again before this answer
            st.booleans(),  # a success was reported meanwhile (settlement, an old notify)
        ),
        max_size=15,
    ),
    st.booleans(),
)
def test_never_reversed_after_a_possible_success(
    events: list[tuple[Any, Any, bool, bool]], reversible: bool
) -> None:
    """R1: a reversal only follows a known final refusal of the only attempt, with no success ever seen."""
    status: Any = "SENT"
    attempts, seen, waiting, was_review = 1, False, False, False
    for state, code, resent, reported in events:
        if resent and status == "SENT" and not waiting:
            attempts += 1
        seen = seen or reported
        got = refund_outcome(
            state, code, status=status, attempts=attempts, reversible=reversible, success_seen=seen
        )
        if got == "FAILED":
            assert reversible and state == "FAILED" and code in FINAL_REFUSALS
            assert attempts == 1 and not seen and not was_review
            assert status == "SENT"
        seen = seen or state == "SUCCEEDED"
        if got == "WAIT":
            waiting = True
        elif got != "NOOP":
            status = got
        was_review = was_review or status == "REVIEW"


@PROPERTY
@given(
    st.lists(
        st.tuples(
            st.sampled_from(["TOPUP", "RETURN", "SPEND", "SUCCEED", "REVERSE"]), st.integers(1, 100_000)
        ),
        max_size=30,
    )
)
def test_a_reversal_always_has_room(steps: list[tuple[str, int]]) -> None:
    """R2 (M-B1): money on its way out keeps its room, so reversals alone never take a balance past the cap."""
    balance, outgoing = 0, 0
    for step, amount in steps:
        if step == "TOPUP":
            if fits_under_cap(cap_used(Santim(balance), Santim(outgoing)), Santim(amount)):
                balance += amount
        elif step in ("RETURN", "SPEND"):
            taken = min(balance, amount)
            balance -= taken
            outgoing += taken if step == "RETURN" else 0
        else:
            done = min(outgoing, amount)
            outgoing -= done
            balance += done if step == "REVERSE" else 0
        assert balance + outgoing <= BALANCE_CAP_SANTIM
        room_left = topup_room(cap_used(Santim(balance), Santim(outgoing)))
        assert room_left == BALANCE_CAP_SANTIM - balance - outgoing


@PROPERTY
@given(topups(), st.integers(0, 200_000))
def test_refundable_is_exactly_what_allocates(ts: Any, balance: int) -> None:
    most = refundable(Santim(balance), ts)
    assert most == min(balance, room(ts))
    if most > 0:
        assert sum(amount for _, amount in allocate_return(ts, most)) == most
