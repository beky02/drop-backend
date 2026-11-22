"""Return unused balance to telebirr by refunding the user's own top-ups, newest first (ADR-007, TDD §2.3)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from app.core.money import Santim, require_int


class RefundableTopup(NamedTuple):
    """A PAID top-up order (the caller filters by status) and how much of it was already refunded.

    `refunded_santim` must include refunds still in flight, or two returns before telebirr confirms the
    first could allocate the same room twice. (B09: pass the sum of the refunds of the order that are not
    FAILED, read under the order lock. The `refunded_santim` column only grows, on success, so it can't hold
    a reservation.)
    """

    order_id: str
    paid_santim: Santim
    refunded_santim: Santim


class InsufficientRefundable(ValueError):  # noqa: N818 — name from spec.md, mirrors the error code
    """The user's refundable top-ups don't cover the amount (maps to INSUFFICIENT_REFUNDABLE)."""

    def __init__(self, amount_santim: Santim, refundable_santim: Santim) -> None:
        self.amount_santim = amount_santim
        self.refundable_santim = refundable_santim
        self.shortfall_santim = Santim(amount_santim - refundable_santim)
        super().__init__(f"refundable {refundable_santim} santim < requested {amount_santim} santim")


def allocate_return(
    topups_newest_first: Iterable[RefundableTopup], amount: Santim
) -> list[tuple[str, Santim]]:
    """Split `amount` over the top-ups in the order given (newest first), draining each before the next.

    Returns `[(order_id, refund_santim), …]` summing exactly to `amount`, or raises `InsufficientRefundable`.
    Corrupt input (non-positive amount, non-int or negative values, refunded > paid, a repeated order)
    raises `ValueError`/`TypeError` instead of being skipped: these are money invariants, so fail loudly.
    """
    topups = tuple(topups_newest_first)  # may be a one-shot iterator (e.g. a DB result)
    if require_int(amount, "amount") <= 0:
        raise ValueError("amount must be > 0")
    seen: set[str] = set()
    for t in topups:
        if type(t.order_id) is not str or not t.order_id:
            raise ValueError("order_id must be a non-empty str")
        if t.order_id in seen:
            raise ValueError(f"duplicate top-up order {t.order_id}")
        seen.add(t.order_id)
        paid = require_int(t.paid_santim, "paid_santim")
        refunded = require_int(t.refunded_santim, "refunded_santim")
        if paid < 0 or refunded < 0 or refunded > paid:
            raise ValueError(f"top-up order {t.order_id} has inconsistent paid/refunded amounts")

    allocations: list[tuple[str, Santim]] = []
    left = amount
    for t in topups:
        if left == 0:
            break
        room = t.paid_santim - t.refunded_santim
        if room == 0:
            continue
        take = min(room, left)
        allocations.append((t.order_id, Santim(take)))
        left = Santim(left - take)
    if left > 0:
        raise InsufficientRefundable(amount, Santim(amount - left))
    return allocations
