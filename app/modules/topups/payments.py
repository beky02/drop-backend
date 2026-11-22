"""The one path that settles a top-up payment (TDD §2.2; ADR-015): notify and reconciliation both end here.

In one transaction: wallet lock → order lock → `core.payments.decide_payment` → PAID with its evidence, and
the credit or (over the cap, plan D2) the queued refund to telebirr. Both or neither. A repeat finds the
order PAID and changes nothing; the ledger key `topup:<order id>` and the unique index on the credit's ref
are the backstops.

`TOPUP_ENABLED` is never checked here: an order paid while it was ON must still be credited (ADR-009).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final

from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.core.money import Santim
from app.core.payments import OrderState, PaymentAction, decide_payment, expires
from app.modules.topups import repo
from app.modules.topups.cases import CaseKind, Cases
from app.modules.wallet.interface import LedgerType, RefType, credit, lock_for_update
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from app.shared.logging import get_logger

log = get_logger(__name__)

CREDITED: Final = "CREDITED"
OVER_CAP: Final = "OVER_CAP"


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
            amount = Santim(int(order.amount_santim))
            action = decide_payment(
                order.status, amount, payment.state, Santim(payment.amount_santim), balance
            )
            trade_no = payment.trade_no
            if action in ("CREDIT", "OVER_CAP"):
                if trade_no is not None and await repo.trade_no_used(conn, order.id, trade_no):
                    await cases.open(
                        conn,
                        CaseKind.PAYMENT_TRADE_NO_REUSED,
                        order.id,
                        user_id=user_id,
                        amount_santim=int(amount),
                    )
                    await repo.stop_checking(conn, order.id)
                    action = "NOOP"
                else:
                    now = await db_now_ms(conn)  # after the locks: also the "newest first" order of returns
                    await repo.mark_paid(
                        conn,
                        order.id,
                        now=now,
                        event_id=payment.event_id,
                        outcome=CREDITED if action == "CREDIT" else OVER_CAP,
                        trade_no=trade_no,
                    )
                    if action == "CREDIT":
                        await credit(
                            conn,
                            user_id,
                            amount,
                            LedgerType.TOPUP_CREDIT,
                            RefType.TOPUP_ORDER,
                            order.id,
                            credit_key(order.id),
                        )
                    else:
                        await repo.insert_refund(
                            conn,
                            refund_id=uuid7(),
                            kind=OVER_CAP,
                            return_id=None,
                            order_id=order.id,
                            user_id=user_id,
                            amount=int(amount),
                            now=now,
                        )
                        await cases.open(
                            conn,
                            CaseKind.PAYMENT_OVER_CAP,
                            order.id,
                            user_id=user_id,
                            amount_santim=int(amount),
                        )
            elif action in ("MARK_FAILED", "MARK_EXPIRED"):
                await repo.mark_unpaid(conn, order.id, "FAILED" if action == "MARK_FAILED" else "EXPIRED")
                # closed isn't final: telebirr can still take the money and lose that notify (plan D30)
                if expires(to_ms(order.created_at), to_ms(await db_now_ms(conn))):
                    await repo.stop_checking(conn, order.id)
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
                if order.status != "PAID" and (payment.state == "PAID" or payment.from_query):
                    await repo.stop_checking(conn, order.id)
            elif order.status == "PAID":
                stored = order.telebirr_trade_no
                if payment.state == "PAID" and stored and trade_no and stored != trade_no:
                    await cases.open(
                        conn,
                        CaseKind.PAYMENT_CONFLICT,
                        order.id,
                        user_id=user_id,
                        amount_santim=payment.amount_santim,
                    )
            elif (
                order.status != "PENDING"
                and payment.from_query
                and expires(to_ms(order.created_at), to_ms(await db_now_ms(conn)))
            ):
                await repo.stop_checking(conn, order.id)
    cases.alert()
    log.info("topups.settled", action=action or "UNKNOWN_ORDER", from_query=payment.from_query)
    return action
