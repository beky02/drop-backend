"""telebirr payment rules (B09, B09g; TDD §2.2, §2.3; ADR-015, ADR-016). Pure: the callers read the DB clock,
lock, and write. All times are integer epoch milliseconds, as in `core.clock`.

Money only comes in: DROP never sends any to telebirr.

- **A payment** (`decide_payment`): one settle rule for the notify and for reconciliation's query answer.
  PAID is final; a PAID order is never credited twice and FAILED never overrides it. A payment that doesn't
  fit under the cap waits (WAIT), and `credits_that_fit` says which waiting payments a balance has room for.
- **The room for a new top-up** (`cap_used`, `reserves_since`): the balance, what waits and what is still
  open (PENDING and under 20 minutes old) all fill the cap, so a payment rarely has to wait.
- **When to ask telebirr again** (`first_check_at`, `next_check_at`, `check_lease_until`; plan D1, review R4
  and X1): from 2 minutes old, every minute until 15 minutes old, then every 3 minutes, and a query that
  failed is asked again on the next tick, so a payment is seen within 5 minutes even when its notify is lost.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from typing import Final, Literal

from app.core.clock import Phase, elapsed_since_start_ms, from_ms, phase_index, require_aware, to_ms
from app.core.limits import ADDIS_ABABA
from app.core.money import BALANCE_CAP_SANTIM, Santim, require_int

OrderState = Literal["PENDING", "PAID", "FAILED", "EXPIRED"]
PaymentAction = Literal["CREDIT", "WAIT", "MARK_FAILED", "MARK_EXPIRED", "MISMATCH", "NOOP"]

MIN_AMOUNT_SANTIM: Final = Santim(100)  # contract: top-ups start at ETB 1
MAX_TOPUP_SANTIM: Final = Santim(100_000)

_S: Final = 1000
_MIN: Final = 60 * _S
_HOUR: Final = 60 * _MIN

CHECK_AFTER_MS: Final = 2 * _MIN  # TDD §2.2: PENDING for more than 2 minutes
CHECK_OFTEN_UNTIL_MS: Final = 15 * _MIN
# The worker ticks each minute. From the time a run began, these put the next query on the next tick and on
# the 3rd one, so one failed query still leaves at most 4 minutes between two answers.
CHECK_GAP_OFTEN_MS: Final = 30 * _S
CHECK_GAP_MS: Final = 2 * _MIN + 30 * _S
CHECK_TICK_MS: Final = _MIN
CHECK_CLAIMS_FOR_MS: Final = 45 * _S  # a run takes on no more orders after this
CHECK_LEASE_SLACK_MS: Final = 5 * _S  # beyond the call's own timeout
CHECK_BACKLOG_MS: Final = 2 * _MIN  # an order still due this long means we are over capacity
EXPIRE_AFTER_MS: Final = 24 * _HOUR

PAYABLE_FOR_MS: Final = 15 * _MIN  # review R5: the expiry every order carries to telebirr
RESERVE_FOR_MS: Final = PAYABLE_FOR_MS + 5 * _MIN  # ADR-016: payable, then time for a lost notify
NEW_ORDERS_WINDOW_MS: Final = 15 * _MIN  # review R4

NOTIFY_MAX_AGE_MS: Final = 24 * _HOUR  # plan D16
NOTIFY_MAX_AHEAD_MS: Final = 5 * _MIN

SETTLEMENT_LOOKBACK_DAYS: Final = 3  # each run re-reads the last days, so one missed run loses nothing


def cap_used(balance: Santim, committed: Santim) -> Santim:
    """What fills the cap for a new top-up: the balance, and what is committed to it already (payments
    waiting for room and open top-ups; ADR-016)."""
    if require_int(committed, "committed") < 0:
        raise ValueError("committed must be >= 0")
    return Santim(require_int(balance, "balance") + committed)


def topup_room(occupied: Santim) -> Santim:
    """`Wallet.topupRoomSantim`: the most a new top-up may be."""
    return Santim(max(0, BALANCE_CAP_SANTIM - require_int(occupied, "occupied")))


def fits_under_cap(occupied: Santim, amount: Santim) -> bool:
    """New money may take what `cap_used` counts up to the ETB 1,000 cap, never past it."""
    return require_int(occupied, "occupied") + require_int(amount, "amount") <= BALANCE_CAP_SANTIM


def decide_payment(
    status: OrderState,
    order_amount: Santim,
    reported: OrderState,
    reported_amount: Santim,
    balance: Santim,
) -> PaymentAction:
    """What a verified notify or query answer does to an order, under the wallet and order locks.
    `balance` is read under the wallet lock. Reservations don't count here: this is the reserved money."""
    require_int(order_amount, "order_amount")
    require_int(reported_amount, "reported_amount")
    require_int(balance, "balance")
    if reported_amount != order_amount:
        return "MISMATCH"
    if status == "PAID" or reported == "PENDING":
        return "NOOP"
    if reported == "PAID":
        return "CREDIT" if fits_under_cap(balance, order_amount) else "WAIT"
    if status != "PENDING":
        return "NOOP"
    return "MARK_FAILED" if reported == "FAILED" else "MARK_EXPIRED"


def contradicts_paid(stored_trade: str | None, reported: OrderState, trade: str | None) -> bool:
    """Whether a message about a PAID order needs a person: it says unpaid, or names another payment."""
    if reported == "PAID":
        return trade is not None and trade != stored_trade
    return reported != "PENDING"  # "pending" is only an older message arriving late


def credits_that_fit(balance: Santim, waiting: Sequence[Santim]) -> list[int]:
    """Which waiting payments (oldest first) to credit now, as indices: each that still fits under the cap
    after the ones before it. Whole payments only, and one that doesn't fit doesn't block a smaller one."""
    filled = Santim(require_int(balance, "balance"))
    picked: list[int] = []
    for index, amount in enumerate(waiting):
        if require_int(amount, "waiting") <= 0:
            raise ValueError("a waiting payment must be > 0")
        if fits_under_cap(filled, amount):
            filled = Santim(filled + amount)
            picked.append(index)
    return picked


def payable_until(created_at: int) -> int:
    return require_int(created_at, "created_at") + PAYABLE_FOR_MS


def payable(created_at: int, now: int) -> bool:
    """Whether a payment sheet may still be handed out for this order."""
    return require_int(now, "now") < payable_until(created_at)


def paid_late(created_at: int, paid_at: int) -> bool:
    """Whether a payment was made after the sheet's expiry, by telebirr's own time (M2-L7). It changes no
    money: a late payment is still credited, or waits, and a person looks (R5)."""
    return require_int(paid_at, "paid_at") > payable_until(created_at)


def reserves_since(now: int) -> int:
    """A PENDING order created after this still holds room under the cap (ADR-016)."""
    return require_int(now, "now") - RESERVE_FOR_MS


def _addis_day_start(now: int) -> datetime:
    local = from_ms(require_int(now, "now")).astimezone(ADDIS_ABABA)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def new_orders_since(now: int) -> int:
    """How far back `new_order_wait_ms` needs the user's orders."""
    return min(to_ms(_addis_day_start(now)), now - NEW_ORDERS_WINDOW_MS)


def new_order_wait_ms(recent: Iterable[int], now: int, *, window_max: int, day_max: int) -> int:
    """Review R4: how long until this user may create another order (0: now), from when they created their
    recent ones: at most `window_max` in 15 minutes and `day_max` in an Addis day."""
    if require_int(window_max, "window_max") < 1 or require_int(day_max, "day_max") < 1:
        raise ValueError("the limits must be >= 1")
    newest = sorted((require_int(at, "recent") for at in recent), reverse=True)
    day_start = _addis_day_start(now)
    wait = 0
    if sum(at >= to_ms(day_start) for at in newest) >= day_max:
        wait = to_ms(day_start + timedelta(days=1)) - now
    if len(newest) >= window_max:
        wait = max(wait, newest[window_max - 1] + NEW_ORDERS_WINDOW_MS - now)
    return wait


def first_check_at(created_at: int) -> int:
    return require_int(created_at, "created_at") + CHECK_AFTER_MS


def next_check_at(created_at: int, run_due: int) -> int:
    """The next query after an **answered** one, counted from the start of the run that asked (however late
    in the run that was)."""
    age = require_int(run_due, "run_due") - require_int(created_at, "created_at")
    return run_due + (CHECK_GAP_OFTEN_MS if age < CHECK_OFTEN_UNTIL_MS else CHECK_GAP_MS)


def check_lease_until(run_due: int, claimed_at: int, timeout_ms: int) -> int:
    """Written at the claim: all that moves an order whose query failed, so it is over by the next tick."""
    call_over = require_int(claimed_at, "claimed_at") + require_int(timeout_ms, "timeout_ms")
    return max(require_int(run_due, "run_due") + CHECK_GAP_OFTEN_MS, call_over + CHECK_LEASE_SLACK_MS)


def check_claim_budget_ms(timeout_ms: int) -> int:
    """How long a run may keep claiming: every lease it writes ends before the next tick."""
    latest = CHECK_TICK_MS - require_int(timeout_ms, "timeout_ms") - CHECK_LEASE_SLACK_MS - _S
    return min(CHECK_CLAIMS_FOR_MS, latest)


def expires(created_at: int, now: int) -> bool:
    """Whether an order telebirr says is unpaid can be given up on."""
    return require_int(now, "now") - require_int(created_at, "created_at") >= EXPIRE_AFTER_MS


def notify_is_fresh(notified_at: int | None, now: int) -> bool:
    """Plan D16: an old, future or undated notify doesn't decide by itself."""
    if notified_at is None:
        return False
    age = require_int(now, "now") - require_int(notified_at, "notified_at")
    return -NOTIFY_MAX_AHEAD_MS <= age <= NOTIFY_MAX_AGE_MS


def in_final_phase(
    *, started_at: int, paused_total_ms: int, paused_at: int | None, now: int, phases: Sequence[Phase]
) -> bool:
    """Whether a LIVE or PAUSED drop is in its last phase (PRD §7.2). A pause freezes the phase."""
    at = now if paused_at is None else paused_at
    return phase_index(elapsed_since_start_ms(started_at, paused_total_ms, at), phases) == len(phases) - 1


def settlement_days(now: datetime) -> list[date]:
    """The closed Addis days a settlement run reads, oldest first; the last one is yesterday."""
    require_aware(now)
    today = now.astimezone(ADDIS_ABABA).date()
    return [today - timedelta(days=n) for n in range(SETTLEMENT_LOOKBACK_DAYS, 0, -1)]
