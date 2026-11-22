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
    WINDOW_EXPIRED,
    decide_payment,
    expires,
    first_check_at,
    fits_under_cap,
    in_final_phase,
    next_check_at,
    notify_is_fresh,
    refund_outcome,
    refund_retry_delay_ms,
    refundable,
    return_status,
    settlement_days,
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


# ---------------------------------------------------------------- refund_outcome (plan D4, D5)
KNOWN, OTHER = "NOT_PAID", "DUPLICATE_REQUEST"


@pytest.mark.parametrize(
    ("state", "code", "attempts", "from_notify", "expected"),
    [
        ("SUCCEEDED", None, 1, False, "SUCCEEDED"),
        ("SUCCEEDED", None, 7, False, "SUCCEEDED"),
        ("SUCCEEDED", None, 2, True, "SUCCEEDED"),
        ("PENDING", None, 1, False, "RETRY"),
        ("PENDING", None, 3, True, "RETRY"),
        ("FAILED", KNOWN, 1, False, "FAILED"),
        ("FAILED", "EXCEEDS_REFUNDABLE", 1, False, "FAILED"),
        ("FAILED", KNOWN, 2, False, "REVIEW"),  # an earlier attempt may have gone through
        ("FAILED", OTHER, 1, False, "REVIEW"),
        ("FAILED", None, 1, False, "REVIEW"),
        ("FAILED", WINDOW_EXPIRED, 1, False, "REVIEW"),
        ("FAILED", WINDOW_EXPIRED, 1, True, "REVIEW"),  # D5 wins over a signed FAILED
        ("FAILED", KNOWN, 5, True, "FAILED"),  # telebirr's signed last word
        ("FAILED", OTHER, 5, True, "FAILED"),
        ("FAILED", None, 5, True, "FAILED"),
    ],
)
def test_refund_outcome(
    state: Any, code: str | None, attempts: int, from_notify: bool, expected: str
) -> None:
    got = refund_outcome(state, code, attempts=attempts, from_notify=from_notify, reversible=True)
    assert got == expected


@pytest.mark.parametrize("from_notify", [True, False])
def test_over_cap_refund_never_fails_into_a_reversal(from_notify: bool) -> None:
    """There is no debit to reverse: finance settles it."""
    failed = refund_outcome("FAILED", KNOWN, attempts=1, from_notify=from_notify, reversible=False)
    assert failed == "REVIEW"
    ok = refund_outcome("SUCCEEDED", None, attempts=1, from_notify=from_notify, reversible=False)
    assert ok == "SUCCEEDED"


def test_window_is_not_a_final_refusal() -> None:
    assert WINDOW_EXPIRED not in FINAL_REFUSALS


def test_refund_outcome_needs_an_attempt() -> None:
    with pytest.raises(ValueError):
        refund_outcome("FAILED", KNOWN, attempts=0, from_notify=False, reversible=True)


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


# ---------------------------------------------------------------- when to ask telebirr (plan D1)
def _query_times(delay_into_tick: int, tick_offset: int) -> list[int]:
    """The worker as it runs: a cron tick each minute, the claim `delay_into_tick` ms into it."""
    due, times = first_check_at(0), []
    for tick in range(tick_offset, EXPIRE_AFTER_MS + 10 * MIN, MIN):
        now = tick + delay_into_tick
        if due <= now:
            times.append(now)
            due = next_check_at(0, now)
    return times


@pytest.mark.parametrize("delay", [0, 1000, 10_000, 29_000])
def test_worst_wait_after_payment_at_most_300_s(delay: int) -> None:
    """Criterion 3: whatever instant of the 24 h the payment lands on, a query follows within 300 s. The wait
    is longest for a payment just after a query, so it is the longest gap between two queries (the first one
    counted from the creation)."""
    for offset in range(0, MIN, 1000):  # where the order's creation falls inside the cron minute
        times = _query_times(delay, offset)
        assert times[0] >= 2 * MIN  # the spec: PENDING for more than 2 minutes
        assert times[-1] >= EXPIRE_AFTER_MS
        assert max(b - a for a, b in pairwise([0, *times])) <= 300_000, (offset, delay)


def test_queries_each_minute_for_15_min_then_every_4() -> None:
    steps = list(pairwise(_query_times(1000, 0)))
    assert {b - a for a, b in steps if a < 15 * MIN} == {MIN}
    assert {b - a for a, b in steps if a >= 15 * MIN} == {4 * MIN}


def test_next_check_is_a_lease() -> None:
    """Two overlapping runs never query the same order: the claim always moves it into the future."""
    for age in (0, 2 * MIN, 15 * MIN, 30 * HOUR):
        assert next_check_at(0, age) > age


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
