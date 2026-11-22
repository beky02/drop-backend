"""core/payments.py (B09): what a payment does to an order, what a refund answer does, when to ask again."""

from __future__ import annotations

from datetime import UTC, date, datetime
from itertools import pairwise
from typing import Any

import pytest

from app.core.clock import Phase
from app.core.money import Santim
from app.core.payments import (
    EXPIRE_AFTER_MS,
    FINAL_REFUSALS,
    NOTIFY_MAX_AGE_MS,
    NOTIFY_MAX_AHEAD_MS,
    ORDER_NOT_FOUND,
    PAYABLE_FOR_MS,
    UNKNOWN_CODE,
    WINDOW_EXPIRED,
    cap_used,
    check_claim_budget_ms,
    check_lease_until,
    contradicts_paid,
    decide_payment,
    expires,
    first_check_at,
    fits_under_cap,
    in_final_phase,
    known_refund_code,
    new_order_wait_ms,
    new_orders_since,
    next_check_at,
    notify_is_fresh,
    payable,
    payable_until,
    refund_outcome,
    refund_retry_delay_ms,
    refundable,
    return_amount_allowed,
    return_status,
    settlement_days,
    topup_room,
)
from app.core.refunds import RefundableTopup

S = Santim
MIN = 60_000
HOUR = 60 * MIN


# ---------------------------------------------------------------- decide_payment
@pytest.mark.parametrize(
    ("status", "state", "amount", "balance", "expected"),
    [
        ("PENDING", "PAID", 5000, 0, "CREDIT"),
        ("PENDING", "PAID", 5000, 95_000, "CREDIT"),  # exactly to the cap
        ("PENDING", "PAID", 5000, 95_001, "OVER_CAP"),  # plan D2
        ("PENDING", "PAID", 5000, 150_000, "OVER_CAP"),  # already above it through refunds
        ("FAILED", "PAID", 5000, 0, "CREDIT"),  # a late payment still lands
        ("EXPIRED", "PAID", 5000, 0, "CREDIT"),
        ("FAILED", "PAID", 5000, 99_000, "OVER_CAP"),
        ("PAID", "PAID", 5000, 0, "NOOP"),  # a repeat
        ("PAID", "PAID", 5000, 99_999, "NOOP"),  # a repeat never turns into an over-cap refund
        ("PAID", "FAILED", 5000, 0, "NOOP"),  # FAILED never overrides PAID
        ("PAID", "EXPIRED", 5000, 0, "NOOP"),
        ("PENDING", "FAILED", 5000, 0, "MARK_FAILED"),
        ("PENDING", "EXPIRED", 5000, 0, "MARK_EXPIRED"),
        ("PENDING", "PENDING", 5000, 0, "NOOP"),
        ("EXPIRED", "FAILED", 5000, 0, "NOOP"),
        ("FAILED", "EXPIRED", 5000, 0, "NOOP"),
        ("PENDING", "PAID", 4999, 0, "MISMATCH"),
        ("PENDING", "PAID", 5001, 0, "MISMATCH"),
        ("PENDING", "FAILED", 4999, 0, "MISMATCH"),
        ("PAID", "PAID", 50_000, 0, "MISMATCH"),
    ],
)
def test_decide_payment(status: Any, state: Any, amount: int, balance: int, expected: str) -> None:
    decided = decide_payment(status, S(5000), state, S(amount), S(balance))
    assert decided == expected


@pytest.mark.parametrize("bad", [1.5, True, "5000", None])
def test_decide_payment_int_only(bad: Any) -> None:
    cases: list[tuple[Any, Any, Any]] = [(bad, 5000, 0), (5000, bad, 0), (5000, 5000, bad)]
    for args in cases:
        with pytest.raises(TypeError):
            decide_payment("PENDING", args[0], "PAID", args[1], args[2])


def test_fits_under_cap() -> None:
    assert fits_under_cap(S(0), S(100_000))
    assert fits_under_cap(S(99_900), S(100))
    assert not fits_under_cap(S(99_901), S(100))
    assert not fits_under_cap(S(120_000), S(100))
    with pytest.raises(TypeError):
        fits_under_cap(S(0), 1.0)  # type: ignore[arg-type]


# ---------------------------------------------------------------- the cap (review R2)
@pytest.mark.parametrize(
    ("balance", "outgoing", "used", "room"),
    [
        (0, 0, 0, 100_000),
        (40_000, 30_000, 70_000, 30_000),
        (0, 100_000, 100_000, 0),  # all of it on its way out still fills the cap (M-B1)
        (99_999, 0, 99_999, 1),
        (150_000, 0, 150_000, 0),  # above the cap through refunds: no room, never negative
        (90_000, 20_000, 110_000, 0),
    ],
)
def test_cap_counts_money_on_its_way_out(balance: int, outgoing: int, used: int, room: int) -> None:
    occupied = cap_used(S(balance), S(outgoing))
    assert occupied == used
    assert topup_room(occupied) == room
    if room:
        assert fits_under_cap(occupied, S(room))
    assert not fits_under_cap(occupied, S(room + 1))


@pytest.mark.parametrize("args", [(1.0, 0), (0, 1.0), (True, 0)])
def test_cap_int_only(args: tuple[Any, Any]) -> None:
    with pytest.raises(TypeError):
        cap_used(*args)
    with pytest.raises(TypeError):
        topup_room(1.0)  # type: ignore[arg-type]


def test_cap_rejects_negative_outgoing() -> None:
    with pytest.raises(ValueError):
        cap_used(S(0), S(-1))


# ---------------------------------------------------------------- refund_outcome (review R1)
KNOWN, OTHER = "NOT_PAID", "DUPLICATE_REQUEST"


@pytest.mark.parametrize(
    ("state", "code", "status", "attempts", "seen", "expected"),
    [
        ("SUCCEEDED", None, "SENT", 1, False, "SUCCEEDED"),
        ("SUCCEEDED", None, "SENT", 7, True, "SUCCEEDED"),
        ("SUCCEEDED", None, "REVIEW", 2, False, "SUCCEEDED"),
        ("PENDING", None, "SENT", 1, False, "WAIT"),  # processing: never sent again
        ("PENDING", None, "SENT", 3, False, "WAIT"),
        ("FAILED", KNOWN, "SENT", 1, False, "FAILED"),  # the only way to a reversal
        ("FAILED", "EXCEEDS_REFUNDABLE", "SENT", 1, False, "FAILED"),
        ("FAILED", KNOWN, "SENT", 2, False, "REVIEW"),  # an earlier attempt may have gone through
        ("FAILED", KNOWN, "SENT", 5, False, "REVIEW"),  # M-H1: not even on telebirr's signed word
        ("FAILED", KNOWN, "SENT", 1, True, "REVIEW"),  # M-H2: telebirr once said it paid
        ("FAILED", OTHER, "SENT", 1, False, "REVIEW"),
        ("FAILED", None, "SENT", 1, False, "REVIEW"),
        ("FAILED", ORDER_NOT_FOUND, "SENT", 1, False, "REVIEW"),
        ("FAILED", WINDOW_EXPIRED, "SENT", 1, False, "REVIEW"),
        ("FAILED", KNOWN, "REVIEW", 1, False, "NOOP"),  # M-H3: REVIEW is sticky
        ("FAILED", None, "REVIEW", 1, False, "NOOP"),
        ("PENDING", None, "REVIEW", 1, False, "NOOP"),
    ],
)
def test_refund_outcome(
    state: Any, code: str | None, status: Any, attempts: int, seen: bool, expected: str
) -> None:
    got = refund_outcome(state, code, status=status, attempts=attempts, reversible=True, success_seen=seen)
    assert got == expected


@pytest.mark.parametrize("status", ["QUEUED", "SUCCEEDED", "FAILED"])
@pytest.mark.parametrize("state", ["SUCCEEDED", "FAILED", "PENDING"])
def test_only_an_open_refund_takes_an_answer(status: Any, state: Any) -> None:
    attempts = 0 if status == "QUEUED" else 1
    got = refund_outcome(state, KNOWN, status=status, attempts=attempts, reversible=True, success_seen=False)
    assert got == "NOOP"


def test_over_cap_refund_never_fails_into_a_reversal() -> None:
    """There is no debit to reverse: finance settles it."""
    failed = refund_outcome("FAILED", KNOWN, status="SENT", attempts=1, reversible=False, success_seen=False)
    assert failed == "REVIEW"
    ok = refund_outcome("SUCCEEDED", None, status="SENT", attempts=1, reversible=False, success_seen=False)
    assert ok == "SUCCEEDED"


def test_window_is_not_a_final_refusal() -> None:
    assert WINDOW_EXPIRED not in FINAL_REFUSALS
    assert ORDER_NOT_FOUND not in FINAL_REFUSALS


def test_refund_outcome_needs_an_attempt() -> None:
    with pytest.raises(ValueError):
        refund_outcome("FAILED", KNOWN, status="SENT", attempts=0, reversible=True, success_seen=False)


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        (None, None),
        *((code, code) for code in sorted(FINAL_REFUSALS)),
        (WINDOW_EXPIRED, WINDOW_EXPIRED),
        (ORDER_NOT_FOUND, ORDER_NOT_FOUND),
        ("ABEBE_KEBEDE", UNKNOWN_CODE),  # S-L3: a name shaped like a code
        ("", UNKNOWN_CODE),
        (UNKNOWN_CODE, UNKNOWN_CODE),
    ],
)
def test_known_refund_code(raw: str | None, stored: str | None) -> None:
    assert known_refund_code(raw) == stored
    assert UNKNOWN_CODE not in FINAL_REFUSALS


def test_refund_retry_delay() -> None:
    got = [refund_retry_delay_ms(n) // 1000 for n in range(1, 10)]
    assert got == [60, 120, 240, 480, 960, 1800, 1800, 1800, 1800]
    assert refund_retry_delay_ms(10_000) == 1_800_000
    with pytest.raises(ValueError):
        refund_retry_delay_ms(0)


# ---------------------------------------------------------------- return_status
@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (["SUCCEEDED"], "DONE"),
        (["SUCCEEDED", "SUCCEEDED"], "DONE"),
        (["FAILED"], "FAILED"),
        (["SUCCEEDED", "FAILED"], "FAILED"),
        (["FAILED", "FAILED"], "FAILED"),
        (["QUEUED"], "PENDING"),
        (["SENT", "SUCCEEDED"], "PENDING"),
        (["REVIEW", "FAILED"], "PENDING"),  # finance hasn't settled it
        (["FAILED", "QUEUED"], "PENDING"),
    ],
)
def test_return_status(statuses: list[Any], expected: str) -> None:
    assert return_status(statuses) == expected


def test_return_status_needs_refunds() -> None:
    with pytest.raises(ValueError):
        return_status([])


# ---------------------------------------------------------------- refundable
def test_refundable() -> None:
    tops = [RefundableTopup("T2", S(10_000), S(6000)), RefundableTopup("T1", S(5000), S(0))]
    assert refundable(S(20_000), tops) == 9000
    assert refundable(S(700), tops) == 700
    assert refundable(S(700), []) == 0
    with pytest.raises(TypeError):
        refundable(S(700), [RefundableTopup("T", 1.0, S(0))])  # type: ignore[arg-type]


# ---------------------------------------------------------------- when to ask telebirr (D1, R4, X1)
def _query_times(delay_into_tick: int, tick_offset: int, failed_tick: int | None = None) -> list[int]:
    """The worker as it runs: a cron tick each minute, the claim up to 45 s into the run, and possibly one
    query that fails (its lease is then all that moves the order)."""
    due_at, times = first_check_at(0), []
    for tick in range(tick_offset, EXPIRE_AFTER_MS + 10 * MIN, MIN):
        run_due = tick + 1000  # the run reads the DB clock a moment into the tick
        if due_at > run_due:
            continue
        claimed = run_due + delay_into_tick
        if tick == failed_tick:
            due_at = check_lease_until(run_due, claimed, 5000)
        else:
            times.append(claimed)
            due_at = next_check_at(0, run_due)
    return times


@pytest.mark.parametrize("delay", [0, 1000, 29_000, 45_000])
def test_wait_at_most_300_s_wherever_the_run_gets_to_it(delay: int) -> None:
    """Criterion 3: whatever instant of the 24 h the payment lands on, a query follows within 300 s, even
    from late in a backlogged run. The longest wait is the longest gap between two answered queries."""
    for offset in range(0, MIN, 1000):  # where the order's creation falls inside the cron minute
        times = _query_times(delay, offset)
        assert times[0] >= 2 * MIN  # the spec: PENDING for more than 2 minutes
        assert times[-1] >= EXPIRE_AFTER_MS
        assert max(b - a for a, b in pairwise([0, *times])) <= 240_000 + delay, (offset, delay)


@pytest.mark.parametrize("age_min", [3, 14, 15, 16, 19, 31, 600])
def test_one_failed_query_still_within_300_s(age_min: int) -> None:
    """K-2: one failure used to mean 480 s. It retries on the next tick."""
    for offset in (0, 13_000, 59_000):
        asked = _query_times(1000, offset)
        failed = next(t for t in asked if t >= age_min * MIN) - 2000  # the tick of that query
        times = _query_times(1000, offset, failed)
        assert max(b - a for a, b in pairwise([0, *times])) <= 300_000
        assert max(b - a for a, b in pairwise([0, *times])) <= 4 * MIN


def test_queries_each_minute_for_15_min_then_every_3() -> None:
    steps = list(pairwise(_query_times(1000, 0)))
    assert {b - a for a, b in steps if a < 15 * MIN} == {MIN}
    assert {b - a for a, b in steps if a >= 17 * MIN} == {3 * MIN}


def test_next_check_is_never_due_again_within_its_run() -> None:
    for age in (0, 2 * MIN, 15 * MIN, 30 * HOUR):
        assert next_check_at(0, age) > age


@pytest.mark.parametrize("timeout_ms", [1000, 5000, 20_000])  # telebirr_timeout_s is at most 20
def test_lease_outlasts_the_call_and_ends_before_the_next_tick(timeout_ms: int) -> None:
    run_due, budget = 10 * MIN, check_claim_budget_ms(timeout_ms)
    assert budget >= 30_000
    for claimed in (run_due, run_due + budget):
        lease = check_lease_until(run_due, claimed, timeout_ms)
        assert lease >= claimed + timeout_ms  # overlapping runs never ask twice at once
        assert run_due < lease < run_due + MIN  # a failed query is asked again on the next tick


def test_expires() -> None:
    assert not expires(1000, 1000 + EXPIRE_AFTER_MS - 1)
    assert expires(1000, 1000 + EXPIRE_AFTER_MS)


def test_notify_is_fresh() -> None:
    now = 100 * HOUR
    assert notify_is_fresh(now, now)
    assert notify_is_fresh(now - NOTIFY_MAX_AGE_MS, now)
    assert not notify_is_fresh(now - NOTIFY_MAX_AGE_MS - 1, now)
    assert notify_is_fresh(now + NOTIFY_MAX_AHEAD_MS, now)
    assert not notify_is_fresh(now + NOTIFY_MAX_AHEAD_MS + 1, now)
    assert not notify_is_fresh(None, now)


def test_settlement_days_are_addis_days() -> None:
    just_after_midnight = datetime(2026, 11, 21, 21, 30, tzinfo=UTC)  # 00:30 on the 22nd in Addis
    assert settlement_days(just_after_midnight) == [
        date(2026, 11, 19),
        date(2026, 11, 20),
        date(2026, 11, 21),
    ]
    just_before = datetime(2026, 11, 21, 20, 59, tzinfo=UTC)
    assert settlement_days(just_before)[-1] == date(2026, 11, 20)
    with pytest.raises(ValueError):
        settlement_days(datetime(2026, 11, 21, 20, 59))  # noqa: DTZ001 - the reject test


# ---------------------------------------------------------------- new orders, sheets (review R4, R5)
NOON = int(datetime(2026, 11, 22, 9, 0, tzinfo=UTC).timestamp() * 1000)  # 12:00 in Addis


def test_five_orders_in_15_minutes() -> None:
    recent = [NOON - n * MIN for n in (1, 2, 3, 4)]
    assert new_order_wait_ms(recent, NOON, window_max=5, day_max=20) == 0
    recent.append(NOON - 14 * MIN)
    assert new_order_wait_ms(recent, NOON, window_max=5, day_max=20) == MIN
    recent[-1] = NOON - 15 * MIN  # just out of the window
    assert new_order_wait_ms(recent, NOON, window_max=5, day_max=20) == 0


def test_the_wait_is_until_enough_have_left_the_window() -> None:
    recent = [NOON - n * MIN for n in (14, 1, 12, 3, 2, 4, 13)]  # seven (made before the limit), any order
    assert new_order_wait_ms(recent, NOON, window_max=5, day_max=20) == 3 * MIN


def test_twenty_orders_in_an_addis_day() -> None:
    today = [NOON - n * 30 * MIN for n in range(1, 21)]
    assert new_order_wait_ms(today, NOON, window_max=5, day_max=20) == 12 * HOUR
    assert new_order_wait_ms(today[:19], NOON, window_max=5, day_max=20) == 0


def test_yesterday_in_addis_does_not_count() -> None:
    midnight = NOON - 12 * HOUR
    before = [midnight - n * 30 * MIN for n in range(1, 21)]
    assert new_order_wait_ms(before, NOON, window_max=5, day_max=20) == 0


def test_new_orders_since() -> None:
    midnight = NOON - 12 * HOUR
    assert new_orders_since(NOON) == midnight
    assert new_orders_since(midnight + 5 * MIN) == midnight - 10 * MIN  # the 15 minutes reach into yesterday


@pytest.mark.parametrize(
    ("amount", "most", "allowed"),
    [(100, 100, True), (500, 70, True), (70, 70, True), (69, 70, False), (70, 500, False), (0, 0, False)],
)
def test_return_amount_allowed(amount: int, most: int, allowed: bool) -> None:
    """R7. An amount of 100 or more passes here: whether it is too much is the allocation's answer."""
    assert return_amount_allowed(S(amount), S(most)) is allowed


@pytest.mark.parametrize("bad", [{"window_max": 0, "day_max": 20}, {"window_max": 5, "day_max": 0}])
def test_new_order_limits_are_positive(bad: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        new_order_wait_ms([], NOON, **bad)


def test_sheet_is_payable_for_15_minutes() -> None:
    assert PAYABLE_FOR_MS == 15 * MIN
    assert payable_until(1000) == 1000 + 15 * MIN
    assert payable(1000, 1000 + 15 * MIN - 1)
    assert not payable(1000, 1000 + 15 * MIN)


@pytest.mark.parametrize(
    ("stored", "reported", "trade", "expected"),
    [
        ("T1", "PAID", "T1", False),
        ("T1", "PAID", None, False),
        ("T1", "PAID", "T2", True),  # maybe paid twice
        (None, "PAID", "T2", True),  # K-9: a trade number we never saw
        (None, "PAID", None, False),
        ("T1", "PENDING", None, False),  # only out of order
        ("T1", "FAILED", "T1", True),
        (None, "EXPIRED", None, True),
    ],
)
def test_contradicts_paid(stored: str | None, reported: Any, trade: str | None, expected: bool) -> None:
    assert contradicts_paid(stored, reported, trade) is expected


# ---------------------------------------------------------------- final phase (plan D6)
PHASES = (Phase(0, 300), Phase(1200, 180), Phase(2700, 30))


@pytest.mark.parametrize(
    ("now_s", "paused_s", "expected"),
    [
        (2699, None, False),
        (2700, None, True),
        (9000, None, True),
        (9000, 1000, False),  # frozen before the final phase
        (9000, 2800, True),  # frozen in it
    ],
)
def test_in_final_phase(now_s: int, paused_s: int | None, expected: bool) -> None:
    got = in_final_phase(
        started_at=0,
        paused_total_ms=0,
        paused_at=None if paused_s is None else paused_s * 1000,
        now=now_s * 1000,
        phases=PHASES,
    )
    assert got is expected


def test_final_phase_excludes_completed_pauses() -> None:
    got = in_final_phase(started_at=0, paused_total_ms=600_000, paused_at=None, now=2_800_000, phases=PHASES)
    assert not got
