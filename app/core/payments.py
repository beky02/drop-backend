"""telebirr payment rules (B09; TDD §2.2, §2.3; ADR-007; ADR-015). Pure: the callers read the DB clock, lock,
and write. All times are integer epoch milliseconds, as in `core.clock`.

- **A payment** (`decide_payment`): one settle rule for the notify and for reconciliation's query answer.
  PAID is final; a PAID order is never credited twice and FAILED never overrides it. A payment that no longer
  fits under the cap is never credited: it is refunded to telebirr in full (plan D2).
- **A refund answer** (`refund_outcome`): a reversal pays the user back in DROP balance, so it only follows
  a refusal that is surely final (plan D4): a known code on the first attempt (no earlier attempt can have
  gone through unseen), or telebirr's signed notify. An order past the refund window goes to finance with
  the debit standing (plan D5, TDD §2.3).
- **When to ask telebirr again** (`first_check_at`, `next_check_at`; plan D1): from 2 minutes old, every
  minute until 15 minutes old, then every 4 minutes, so a payment is seen within 5 minutes even when its
  notify is lost.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from typing import Final, Literal

from app.core.clock import Phase, elapsed_since_start_ms, phase_index, require_aware
from app.core.limits import ADDIS_ABABA
from app.core.money import BALANCE_CAP_SANTIM, Santim, require_int
from app.core.refunds import RefundableTopup

OrderState = Literal["PENDING", "PAID", "FAILED", "EXPIRED"]
PaymentAction = Literal["CREDIT", "OVER_CAP", "MARK_FAILED", "MARK_EXPIRED", "MISMATCH", "NOOP"]
RefundAnswer = Literal["SUCCEEDED", "FAILED", "PENDING"]
RefundOutcome = Literal["SUCCEEDED", "FAILED", "RETRY", "REVIEW"]
RefundStatus = Literal["QUEUED", "SENT", "SUCCEEDED", "FAILED", "REVIEW"]
ReturnStatus = Literal["PENDING", "DONE", "FAILED"]

MIN_AMOUNT_SANTIM: Final = Santim(100)  # contract: top-ups and returns start at ETB 1
MAX_TOPUP_SANTIM: Final = Santim(100_000)
MAX_RETURN_SANTIM: Final = Santim(200_000)

_S: Final = 1000
_MIN: Final = 60 * _S
_HOUR: Final = 60 * _MIN

CHECK_AFTER_MS: Final = 2 * _MIN  # TDD §2.2: PENDING for more than 2 minutes
CHECK_OFTEN_UNTIL_MS: Final = 15 * _MIN
# The worker ticks each minute and claims a little into the tick. These put the next query on the next
# tick and on the 4th one; the first also keeps an overlapping run from taking the order again.
CHECK_GAP_OFTEN_MS: Final = 30 * _S
CHECK_GAP_MS: Final = 3 * _MIN + 30 * _S
EXPIRE_AFTER_MS: Final = 24 * _HOUR

NOTIFY_MAX_AGE_MS: Final = 24 * _HOUR  # plan D16
NOTIFY_MAX_AHEAD_MS: Final = 5 * _MIN

REFUND_RETRY_FIRST_MS: Final = 60 * _S  # also the lease of an attempt that is out
REFUND_RETRY_MAX_MS: Final = 30 * _MIN
REFUND_OVERDUE_MS: Final = 24 * _HOUR  # PRD §6: processed within 24 h
_MAX_DOUBLINGS: Final = 10

# Codes that are final on a first attempt (docs/telebirr.md Q4 will give the real ones).
FINAL_REFUSALS: Final = frozenset({"NOT_PAID", "EXCEEDS_REFUNDABLE"})
WINDOW_EXPIRED: Final = "REFUND_WINDOW_EXPIRED"

SETTLEMENT_LOOKBACK_DAYS: Final = 3  # each run re-reads the last days, so one missed run loses nothing


def fits_under_cap(balance: Santim, amount: Santim) -> bool:
    """New money may take a balance up to the ETB 1,000 cap, never past it."""
    return require_int(balance, "balance") + require_int(amount, "amount") <= BALANCE_CAP_SANTIM


def decide_payment(
    status: OrderState,
    order_amount: Santim,
    reported: OrderState,
    reported_amount: Santim,
    balance: Santim,
) -> PaymentAction:
    """What a verified notify or query answer does to an order, under the wallet and order locks."""
    require_int(order_amount, "order_amount")
    require_int(reported_amount, "reported_amount")
    require_int(balance, "balance")
    if reported_amount != order_amount:
        return "MISMATCH"
    if status == "PAID" or reported == "PENDING":
        return "NOOP"
    if reported == "PAID":
        return "CREDIT" if fits_under_cap(balance, order_amount) else "OVER_CAP"
    if status != "PENDING":
        return "NOOP"
    return "MARK_FAILED" if reported == "FAILED" else "MARK_EXPIRED"


def refund_outcome(
    answer: RefundAnswer, code: str | None, *, attempts: int, from_notify: bool, reversible: bool
) -> RefundOutcome:
    """What telebirr's answer does to a refund. `attempts` is the refund's count **now**, under its lock (not
    when this call went out). `reversible` is False for an over-cap refund: it has no debit to give back."""
    if require_int(attempts, "attempts") < 1:
        raise ValueError("a refund has an answer only after an attempt")
    if answer == "SUCCEEDED":
        return "SUCCEEDED"
    if answer == "PENDING":
        return "RETRY"
    if not reversible or code == WINDOW_EXPIRED:
        return "REVIEW"
    if from_notify or (attempts == 1 and code in FINAL_REFUSALS):
        return "FAILED"
    return "REVIEW"


def refund_retry_delay_ms(attempts: int) -> int:
    """After attempt n: 1, 2, 4 … minutes, at most 30."""
    if require_int(attempts, "attempts") < 1:
        raise ValueError("attempts must be >= 1")
    doublings = min(attempts - 1, _MAX_DOUBLINGS)
    return min(REFUND_RETRY_FIRST_MS * (1 << doublings), REFUND_RETRY_MAX_MS)


def return_status(refunds: Sequence[RefundStatus]) -> ReturnStatus:
    """DONE: all succeeded. FAILED: all final and at least one failed. Anything else: PENDING."""
    if not refunds:
        raise ValueError("a return has at least one refund")
    if all(s == "SUCCEEDED" for s in refunds):
        return "DONE"
    if all(s in ("SUCCEEDED", "FAILED") for s in refunds):
        return "FAILED"
    return "PENDING"


def refundable(balance: Santim, topups: Iterable[RefundableTopup]) -> Santim:
    """The most a return can take now: the balance, or less if the top-ups have less room."""
    room = sum(
        require_int(t.paid_santim, "paid_santim") - require_int(t.refunded_santim, "refunded_santim")
        for t in topups
    )
    return Santim(min(require_int(balance, "balance"), room))


def first_check_at(created_at: int) -> int:
    return require_int(created_at, "created_at") + CHECK_AFTER_MS


def next_check_at(created_at: int, now: int) -> int:
    """Set when an order is claimed for a query at `now`: the next query, and the claim's lease."""
    age = require_int(now, "now") - require_int(created_at, "created_at")
    return now + (CHECK_GAP_OFTEN_MS if age < CHECK_OFTEN_UNTIL_MS else CHECK_GAP_MS)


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
