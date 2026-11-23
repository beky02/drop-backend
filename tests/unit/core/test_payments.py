"""core/payments.py (B09, B09g): what a payment does to an order, what fills the cap, when to ask again."""

from __future__ import annotations

from datetime import UTC, date, datetime
from itertools import pairwise
from typing import Any

import pytest

from app.core.clock import Phase
from app.core.money import Santim
from app.core.payments import (
    CHECK_CLAIMS_FOR_MS,
    CHECK_SKEW_MS,
    EXPIRE_AFTER_MS,
    NOTIFY_MAX_AGE_MS,
    NOTIFY_MAX_AHEAD_MS,
    PAYABLE_FOR_MS,
    RESERVE_FOR_MS,
    cap_used,
    check_late,
    check_lease_until,
    check_tick,
    claims_until,
    contradicts_paid,
    credits_that_fit,
    decide_payment,
    expires,
    first_check_at,
    fits_under_cap,
    in_final_phase,
    mostly_failed,
    new_order_wait_ms,
    new_orders_since,
    next_check_at,
    notify_is_fresh,
    paid_late,
    payable,
    payable_until,
    reserves_since,
    settlement_days,
    topup_room,
    unanswered_check_at,
)

S = Santim
MIN = 60_000
HOUR = 60 * MIN


# ---------------------------------------------------------------- decide_payment
@pytest.mark.parametrize(
    ("status", "state", "amount", "balance", "expected"),
    [
        ("PENDING", "PAID", 5000, 0, "CREDIT"),
        ("PENDING", "PAID", 5000, 95_000, "CREDIT"),  # exactly to the cap
        ("PENDING", "PAID", 5000, 95_001, "WAIT"),  # plan D2
        ("PENDING", "PAID", 5000, 150_000, "WAIT"),  # already above it through refunds
        ("FAILED", "PAID", 5000, 0, "CREDIT"),  # a late payment still lands
        ("EXPIRED", "PAID", 5000, 0, "CREDIT"),
        ("FAILED", "PAID", 5000, 99_000, "WAIT"),
        ("PAID", "PAID", 5000, 0, "NOOP"),  # a repeat
        ("PAID", "PAID", 5000, 99_999, "NOOP"),  # a repeat never turns into a wait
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


# ---------------------------------------------------------------- the cap (ADR-016)
@pytest.mark.parametrize(
    ("balance", "committed", "used", "room"),
    [
        (0, 0, 0, 100_000),
        (40_000, 30_000, 70_000, 30_000),
        (0, 100_000, 100_000, 0),  # all of it waiting or open still fills the cap
        (99_999, 0, 99_999, 1),
        (150_000, 0, 150_000, 0),  # above the cap through refunds: no room, never negative
        (90_000, 20_000, 110_000, 0),
    ],
)
def test_cap_counts_what_is_committed(balance: int, committed: int, used: int, room: int) -> None:
    occupied = cap_used(S(balance), S(committed))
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


def test_cap_rejects_negative_committed() -> None:
    with pytest.raises(ValueError):
        cap_used(S(0), S(-1))


# ---------------------------------------------------------------- waiting payments (ADR-016)
@pytest.mark.parametrize(
    ("balance", "waiting", "picked"),
    [
        (0, [], []),
        (0, [100_000], [0]),
        (1, [100_000], []),  # whole payments only
        (95_000, [5000], [0]),  # exactly to the cap
        (95_001, [5000], []),
        (86_000, [30_000, 8000, 5000], [1, 2]),  # one too big doesn't block the smaller ones
        (70_000, [30_000, 8000, 5000], [0]),  # oldest first: it took the room
        (0, [40_000, 40_000, 40_000], [0, 1]),
        (150_000, [100], []),  # above the cap through refunds
    ],
)
def test_credits_that_fit(balance: int, waiting: list[int], picked: list[int]) -> None:
    assert credits_that_fit(S(balance), [S(amount) for amount in waiting]) == picked


@pytest.mark.parametrize(
    ("balance", "waiting", "error"),
    [(0, [0], ValueError), (0, [-5], ValueError), (0, [1.0], TypeError), (1.0, [], TypeError)],
)
def test_credits_that_fit_rejects_bad_input(balance: Any, waiting: list[Any], error: type[Exception]) -> None:
    with pytest.raises(error):
        credits_that_fit(balance, waiting)


def test_open_topup_reserves_for_20_minutes() -> None:
    assert RESERVE_FOR_MS == 20 * MIN == PAYABLE_FOR_MS + 5 * MIN
    assert reserves_since(50 * MIN) == 30 * MIN
    with pytest.raises(TypeError):
        reserves_since(1.0)  # type: ignore[arg-type]


# ---------------------------------------------------------------- when to ask telebirr (D1, R4, X1, B09b)
TIMEOUT = 5000  # telebirr_timeout_s's default
LATENCY = 300  # criterion 3's telebirr


def _asked(
    created: int,
    spread: int,
    *,
    fail: int | None = None,
    restart: tuple[int, int] | None = None,
    kill: tuple[int, int] | None = None,
    late_ms: int = 1000,
    minutes: int = 45,
) -> list[tuple[int, int]]:
    """The worker as it runs, on the DB clock: a cron run each minute that reads `due` `late_ms` after the
    tick (negative: the worker's clock is ahead). `fail`: the ordinal of the query that fails (its lease is
    then all that moves the order). `restart`: (m, r) the run of minute m never happens, and a startup run
    `r` ms into that minute stands for it. `kill`: (m, s) a deploy kills the call the run of minute m made,
    the cancelled run ends its lease, and a startup run `s` ms into that minute runs too. Returns, per
    answered query, (the run's due, the latest instant that run could have claimed it): the worst case is
    answered at the first and asked at the second."""
    next_at, lease, queries, answered = first_check_at(created), 0, 0, []
    for minute in range(created // MIN, created // MIN + minutes):
        dues = [minute * MIN + (restart[1] if restart and restart[0] == minute else late_ms)]
        if kill and kill[0] == minute:
            dues.append(minute * MIN + kill[1])
        for n, due in enumerate(dues):
            tick = check_tick(due)
            if next_at > due or lease > due or due >= claims_until(tick, TIMEOUT):
                continue
            if kill and kill[0] == minute and n == 0:
                continue  # claimed and killed: no answer, and no lease left behind (review finding 1)
            queries += 1
            if queries - 1 == fail:
                lease = check_lease_until(tick)
                continue
            answered.append((due, claims_until(tick, TIMEOUT)))
            next_at = next_check_at(created, tick, spread)
    return answered


def _worst_ms(created: int, answered: list[tuple[int, int]]) -> int:
    """The longest a payment waits for its query: paid just after one answer, asked as late as can be in the
    run of the next one. A payment before the first query counts from the order's creation."""
    points = [(created, created), *answered]
    return max(b_latest - a_due for (a_due, _), (_, b_latest) in pairwise(points)) + LATENCY


CREATED = [0, 1000, 13_000, 30_000, 47_000, 54_500, 59_000]


@pytest.mark.parametrize("late_ms", [0, 1000, -4000, 4000])  # the worker's clock may be up to 5 s off
def test_no_lost_chance_every_tick_then_every_third(late_ms: int) -> None:
    for spread in range(3):
        for created in CREATED:
            answered = _asked(created, spread, late_ms=late_ms)
            assert answered[0][0] - created >= 2 * MIN  # the spec: PENDING for more than 2 minutes
            gaps = [(b - a) // MIN for (a, _), (b, _) in pairwise(answered)]
            young = [g for (a, _), g in zip(answered, gaps, strict=False) if a - created < 14 * MIN]
            assert set(young) == {1}
            assert max(gaps) <= 3
            assert gaps[-6:] == [3] * 6  # steady: one tick in three
            assert _worst_ms(created, answered) <= 4 * MIN  # from creation: 2 min, a tick, 45 s at most


# the worst case: a run 5 s early (the worker's clock ahead) answers, the one 4 ticks on asks 45 s in
WORST_MS = 4 * MIN + CHECK_CLAIMS_FOR_MS + CHECK_SKEW_MS + LATENCY  # 290.3 s; two losses would be 350.3 s


def _near(clean: list[tuple[int, int]], minute: int) -> list[int | None]:
    """The queries around a restart: a failure far from it is one of the single-failure cases."""
    return [n for n, (t, _) in enumerate(clean) if abs(t // MIN - minute) <= 4]


@pytest.mark.parametrize("late_ms", [-5000, 1000, 5000])  # the worker's clock up to 5 s off (review 5)
def test_one_lost_chance_within_300_s(late_ms: int) -> None:
    """Criterion 3: one failed query anywhere, also one made by a startup run at any second standing in for a
    tick a restart missed. A restart that keeps the worker down past the tick's claims is itself the lost
    chance (plan §2.2)."""
    worst = 0
    for spread in range(3):
        for created in CREATED if late_ms == 1000 else CREATED[::3]:
            clean = _asked(created, spread, late_ms=late_ms)
            for fail in range(len(clean)):
                worst = max(worst, _worst_ms(created, _asked(created, spread, fail=fail, late_ms=late_ms)))
            if created not in (0, 30_000, 59_000):
                continue  # where the creation falls doesn't change how a restart lands; three are enough
            for minute in range(created // MIN + 2, created // MIN + 30):
                for r in range(0, MIN, 1000):
                    for lost in _near(clean, minute) if r < CHECK_CLAIMS_FOR_MS else [None]:
                        answered = _asked(
                            created, spread, fail=lost, restart=(minute, r), late_ms=late_ms, minutes=40
                        )
                        worst = max(worst, _worst_ms(created, answered))
    assert worst <= WORST_MS <= 300_000, worst


@pytest.mark.parametrize("late_ms", [-5000, 1000])
def test_a_deploy_that_kills_a_query_costs_no_chance(late_ms: int) -> None:
    """Review finding 1: a deploy kills the call in flight. Its lease ends with the run, so the new worker's
    startup run asks again in the same minute: one more failed query still stays within 300 s. It was about
    344 s while the lease stayed. A startup run after the tick's claims (down for most of a minute) is itself
    the lost chance."""
    worst = 0
    for spread in range(3):
        for created in (0, 30_000, 59_000):
            clean = _asked(created, spread, late_ms=late_ms)
            for minute in range(created // MIN + 2, created // MIN + 30):
                for s in range(late_ms + 2000, MIN - CHECK_SKEW_MS, 1000):
                    claims = s < CHECK_CLAIMS_FOR_MS
                    for lost in _near(clean, minute) if claims else [None]:
                        answered = _asked(
                            created, spread, fail=lost, kill=(minute, s), late_ms=late_ms, minutes=40
                        )
                        worst = max(worst, _worst_ms(created, answered))
    assert worst <= WORST_MS, worst


def test_k2_4_deploy_plus_one_failure() -> None:
    """The probe's N4: answered at the tick, the next tick missed by a deploy, a startup run 40 s into the
    minute whose query fails. It was asked again at +300.1 s. Now at the next tick."""
    tick = 10 * MIN
    answered_due = tick + 300
    again = next_check_at(0, check_tick(answered_due), 0)  # an order on the slow gap
    assert again < tick + 3 * MIN
    startup = tick + 3 * MIN + 40_000
    assert startup < claims_until(check_tick(startup), TIMEOUT)  # the startup run still claims
    lease = check_lease_until(check_tick(startup))
    assert lease < tick + 4 * MIN + 300  # due again at the next tick's run
    assert tick + 4 * MIN + 300 + CHECK_CLAIMS_FOR_MS - answered_due < 300_000


@pytest.mark.parametrize("timeout_ms", [1000, 5000, 20_000])  # telebirr_timeout_s is at most 20
def test_lease_outlasts_the_call_and_ends_before_the_next_tick(timeout_ms: int) -> None:
    for due in (10 * MIN - CHECK_SKEW_MS, 10 * MIN, 10 * MIN + 30_000, 10 * MIN + 54_999):
        tick = check_tick(due)
        assert tick == 10 * MIN
        lease = check_lease_until(tick)
        assert (
            claims_until(tick, timeout_ms) + timeout_ms <= lease
        )  # overlapping runs never ask twice at once
        assert claims_until(tick, timeout_ms) - tick >= 30_000
        assert lease <= tick + MIN - CHECK_SKEW_MS  # due at the next run, whosever clock is ahead
    assert check_tick(10 * MIN + 55_000) == 11 * MIN  # a run this late stands for the next minute


def test_next_check_is_never_due_again_within_its_tick() -> None:
    for created in (0, -20 * MIN, -30 * HOUR):
        for due in (10 * MIN - CHECK_SKEW_MS, 10 * MIN + 54_999):
            for spread in range(3):
                assert next_check_at(created, check_tick(due), spread) > due


def test_spread_puts_a_cohort_on_three_ticks() -> None:
    """K2-5: a thousand orders answered in one tick come back over three, not all at once."""
    tick = 100 * MIN
    landing = [next_check_at(0, tick, n % 3) for n in range(999)]
    assert sorted(set(landing)) == [tick + k * MIN - CHECK_SKEW_MS for k in (1, 2, 3)]
    assert {landing.count(t) for t in set(landing)} == {333}
    young = {next_check_at(tick - 5 * MIN, tick, n % 3) for n in range(9)}
    assert young == {tick + MIN - CHECK_SKEW_MS}


def test_unanswered_goes_on_the_slow_gap() -> None:
    tick = 30 * HOUR
    assert unanswered_check_at(tick) == tick + 3 * MIN - CHECK_SKEW_MS
    assert check_tick(unanswered_check_at(tick)) == tick + 3 * MIN
    with pytest.raises(ValueError):
        next_check_at(0, tick, 3)
    with pytest.raises(TypeError):
        next_check_at(0, tick, 1.0)  # type: ignore[arg-type]


def test_late_and_mostly_failed() -> None:
    assert not check_late(10 * MIN, 9 * MIN)
    assert check_late(10 * MIN, 9 * MIN - 1)
    assert not mostly_failed(10, 2)
    assert not mostly_failed(4, 2)
    assert mostly_failed(5, 3)
    assert mostly_failed(3, 3)
    assert not mostly_failed(1, 1)  # one order, one failure: the late alert covers it
    with pytest.raises(TypeError):
        mostly_failed(1.0, 1)  # type: ignore[arg-type]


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


@pytest.mark.parametrize(
    ("after_ms", "late"),
    [(-1, False), (0, False), (1, True), (30 * 24 * 3_600_000, True)],
)
def test_paid_late(after_ms: int, late: bool) -> None:
    """Strictly after `payableUntil`, as the mock refuses (B09e, M2-L7)."""
    created = 1_790_000_000_000
    assert paid_late(created, payable_until(created) + after_ms) is late
