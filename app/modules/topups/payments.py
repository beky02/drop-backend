"""The one path that settles a top-up payment (TDD §2.2; ADR-015): notify and reconciliation both end here.

In one transaction: wallet lock → order lock → `core.payments.decide_payment` → PAID with its evidence, and
the credit or (no room under the cap, ADR-016) WAITING. A credit commits with its order or not at all (0008).
A payment made after the sheet's expiry is settled the same way, plus one case (B09e).
A repeat finds the order PAID and changes nothing; the ledger key `topup:<order id>` and the unique index on
the credit's ref are the backstops.

At payment the cap counts the balance, read under the wallet lock. A **new** top-up also counts what waits and
what is still open (`occupied`), so that a payment rarely has to wait. `waiting.py` credits what waited.

`TOPUP_ENABLED` is never checked here: an order paid while it was ON must still be credited (ADR-009). When
to ask telebirr again is reconciliation's business; this only stops it where asking can't help.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import from_ms, to_ms
from app.core.money import Santim
from app.core.payments import (
    OrderState,
    PaymentAction,
    cap_used,
    contradicts_paid,
    decide_payment,
    paid_late,
    reserves_since,
    topup_room,
)
from app.modules.topups import repo
from app.modules.topups.cases import CaseKind, Cases
from app.modules.wallet.interface import LedgerType, RefType, credit, get_balance, lock_for_update
from app.shared.db import constraint_of, db_now_ms, tx
from app.shared.logging import get_logger

log = get_logger(__name__)

CREDITED: Final = "CREDITED"
WAITING: Final = "WAITING"
TRADE_NO_CONSTRAINT: Final = "topup_orders_telebirr_trade_no_key"


def credit_key(order_id: uuid.UUID) -> str:
    return f"topup:{order_id}"


@dataclass(frozen=True, slots=True)
class Payment:
    """What telebirr said about an order, and the committed `payment_events` row that says so."""

    order_id: uuid.UUID
    state: OrderState
    amount_santim: int
    trade_no: str | None
    event_id: uuid.UUID
    from_query: bool
    paid_at: datetime | None  # a query's `paidAt`; a notify has only its `notifyTime`


async def occupied(
    conn: AsyncConnection, user_id: uuid.UUID, now: datetime, exclude: uuid.UUID | None = None
) -> Santim:
    """What fills the cap for a new top-up (`exclude`: the order being retried). The committed sum is read
    before the balance: a payment credited between the two is then counted twice, never missed."""
    held = await repo.committed(conn, user_id, from_ms(reserves_since(to_ms(now))), exclude)
    committed = Santim(int(held.coming) + int(held.reserved))
    return cap_used(await get_balance(conn, user_id), committed)


@dataclass(frozen=True, slots=True)
class TopupsNow:
    room_santim: Santim  # `Wallet.topupRoomSantim`
    waiting_santim: Santim  # `Wallet.waitingTopupSantim`


async def topups_now(conn: AsyncConnection, user_id: uuid.UUID, balance: Santim, now: datetime) -> TopupsNow:
    """For display (unlocked; the caller's snapshot)."""
    held = await repo.committed(conn, user_id, from_ms(reserves_since(to_ms(now))), None)
    committed = Santim(int(held.coming) + int(held.reserved))
    return TopupsNow(topup_room(cap_used(balance, committed)), Santim(int(held.waiting)))


async def hold_refunded(
    conn: AsyncConnection,
    cases: Cases,
    kind: CaseKind,
    order_id: uuid.UUID,
    amount_santim: int | None = None,
) -> uuid.UUID | None:
    """telebirr says it refunded this from its side (ADR-016): a case, and an order that isn't credited yet
    never will be. The wallet first, as whoever credits takes it. Returns the order's owner, if it is ours."""
    user_id = await repo.order_owner(conn, order_id)
    if user_id is not None:
        await lock_for_update(conn, user_id)
    await cases.open(conn, kind, order_id, user_id=user_id, amount_santim=amount_santim)
    return user_id


async def note_paid_again(
    conn: AsyncConnection,
    order: Row[Any],
    state: OrderState,
    amount_santim: int,
    trade_no: str | None,
    cases: Cases,
) -> None:
    """A message about an order that is PAID already: one that contradicts it is maybe a second payment."""
    if int(order.amount_santim) != amount_santim:
        kind = CaseKind.PAYMENT_AMOUNT_MISMATCH
    elif contradicts_paid(order.telebirr_trade_no, state, trade_no):
        kind = CaseKind.PAYMENT_CONFLICT
    else:
        return
    await cases.open(conn, kind, order.id, user_id=order.user_id, amount_santim=amount_santim)


async def _mark_paid(
    conn: AsyncConnection, order_id: uuid.UUID, payment: Payment, outcome: str, now: datetime
) -> bool:
    """False: another order has this trade number, also one that took it a moment ago (review X12). The trade
    number's lock comes first, so a race never reaches the unique index (B09d: its violation logs the number);
    the catch below stays as a fallback."""
    if payment.trade_no is not None:
        await repo.lock_trade_no(conn, payment.trade_no)
        if await repo.trade_no_used(conn, order_id, payment.trade_no):
            return False
    try:
        async with conn.begin_nested():
            await repo.mark_paid(
                conn,
                order_id,
                now=now,
                event_id=payment.event_id,
                outcome=outcome,
                trade_no=payment.trade_no,
            )
    except IntegrityError as exc:
        if constraint_of(exc) != TRADE_NO_CONSTRAINT:
            raise
        return False
    return True


async def _flag_late(conn: AsyncConnection, order: Row[Any], payment: Payment, cases: Cases) -> None:
    """M2-L7: judged only on the message that made it PAID, so a resend about a payment in time isn't late."""
    if payment.paid_at is None or not paid_late(to_ms(order.created_at), to_ms(payment.paid_at)):
        return
    await cases.open(
        conn,
        CaseKind.PAYMENT_LATE,
        order.id,
        user_id=order.user_id,
        amount_santim=int(order.amount_santim),
        code="PAID_AT" if payment.from_query else "NOTIFY_TIME",
    )


async def _take_money(
    conn: AsyncConnection,
    order: Row[Any],
    payment: Payment,
    action: PaymentAction,
    cases: Cases,
) -> PaymentAction:
    amount = Santim(int(order.amount_santim))
    refunded = await repo.refund_reported(conn, order.id)
    if refunded:  # credited now, it would be paid twice: it waits, for finance
        action = "WAIT"
    outcome = CREDITED if action == "CREDIT" else WAITING
    now = await db_now_ms(conn)  # after the locks: waiting payments are credited oldest first by it
    if not await _mark_paid(conn, order.id, payment, outcome, now):
        await cases.open(
            conn,
            CaseKind.PAYMENT_TRADE_NO_REUSED,
            order.id,
            user_id=order.user_id,
            amount_santim=int(amount),
        )
        await repo.stop_checking(conn, order.id)
        return "NOOP"
    await _flag_late(conn, order, payment, cases)
    if action == "CREDIT":
        await credit(
            conn,
            order.user_id,
            amount,
            LedgerType.TOPUP_CREDIT,
            RefType.TOPUP_ORDER,
            order.id,
            credit_key(order.id),
        )
        return action
    if not refunded:  # else the refund's case says why it waits
        await cases.open(
            conn, CaseKind.PAYMENT_OVER_CAP, order.id, user_id=order.user_id, amount_santim=int(amount)
        )
    return action


async def settle(engine: AsyncEngine, payment: Payment) -> PaymentAction | None:
    """Apply it. None: we have no such order (a case is opened)."""
    cases = Cases()
    action: PaymentAction | None = None
    async with tx(engine) as conn:
        user_id = await repo.order_owner(conn, payment.order_id)
        if user_id is None:
            await cases.open(
                conn,
                CaseKind.PAYMENT_UNKNOWN_ORDER,
                payment.order_id,
                amount_santim=payment.amount_santim,
            )
        else:
            balance = await lock_for_update(conn, user_id)  # wallet before order (ADR-015)
            order = await repo.lock_order(conn, payment.order_id)
            action = decide_payment(
                order.status,
                Santim(int(order.amount_santim)),
                payment.state,
                Santim(payment.amount_santim),
                balance,
            )
            if order.status == "PAID":
                await note_paid_again(
                    conn, order, payment.state, payment.amount_santim, payment.trade_no, cases
                )
            elif action in ("CREDIT", "WAIT"):
                action = await _take_money(conn, order, payment, action, cases)
            elif action in ("MARK_FAILED", "MARK_EXPIRED"):
                # closed isn't final: telebirr can still take the money and lose that notify (plan D30)
                await repo.mark_unpaid(conn, order.id, "FAILED" if action == "MARK_FAILED" else "EXPIRED")
            elif action == "MISMATCH":
                await cases.open(
                    conn,
                    CaseKind.PAYMENT_AMOUNT_MISMATCH,
                    order.id,
                    user_id=user_id,
                    amount_santim=payment.amount_santim,
                )
                # money may have moved, or telebirr will keep saying this: asking again can't fix it, and
                # the order must not expire as if nobody had paid
                if payment.state == "PAID" or payment.from_query:
                    await repo.stop_checking(conn, order.id)
    cases.alert()
    log.info("topups.settled", action=action or "UNKNOWN_ORDER", from_query=payment.from_query)
    return action
