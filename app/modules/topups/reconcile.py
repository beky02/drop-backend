"""Reconciliation (TDD §2.2 step 6; plan D1, §3.3): ask telebirr about orders whose notify hasn't arrived.

Run every minute by the worker. Due orders are claimed in a short transaction (the claim is the next check
time, so overlapping runs never ask twice), queried with no transaction open, and settled by the same
`payments.settle` as a notify. An order expires only on telebirr's word that it is unpaid, never because we
couldn't ask.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime
from typing import Final

from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import from_ms, to_ms
from app.core.payments import expires, next_check_at
from app.modules.topups import evidence, repo
from app.modules.topups.payments import Payment, settle
from app.shared.db import db_now_ms, tx
from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger
from app.shared.ports import TelebirrError, TelebirrOrderNotFound, TelebirrPort

log = get_logger(__name__)

BATCH: Final = 8
BUDGET_S: Final = 50.0  # under the cron's minute


async def _claim(engine: AsyncEngine, due: datetime) -> list[uuid.UUID]:
    async with tx(engine) as conn:
        rows = await repo.due_orders(conn, due, BATCH)
        if rows:
            now = to_ms(await db_now_ms(conn))
            for row in rows:
                await repo.claim_order(conn, row.id, from_ms(next_check_at(to_ms(row.created_at), now)))
    return [row.id for row in rows]


async def _not_paid(engine: AsyncEngine, order_id: uuid.UUID) -> None:
    """telebirr says nothing was paid (PENDING, or it has no such order)."""
    async with tx(engine) as conn:
        order = await repo.lock_order(conn, order_id)
        now = await db_now_ms(conn)
        if order.status == "PENDING":
            if expires(to_ms(order.created_at), to_ms(now)):
                await repo.mark_unpaid(conn, order_id, "EXPIRED")
        elif order.status != "PAID":
            await repo.stop_checking(conn, order_id)


async def _check(engine: AsyncEngine, telebirr: TelebirrPort, order_id: uuid.UUID) -> None:
    try:
        try:
            answer = await telebirr.query_order(order_id)
        except TelebirrOrderNotFound:
            await _not_paid(engine, order_id)
            return
        except TelebirrError as exc:
            log.warning("topups.query_failed", error=type(exc).__name__)
            return
        if answer.state == "PENDING":
            await _not_paid(engine, order_id)
            return
        event_id = await evidence.store_answer(engine, evidence.QUERY, answer.evidence, order_id)
        payment = Payment(
            order_id=order_id,
            state=answer.state,
            amount_santim=answer.amount_santim,
            trade_no=answer.trade_no,
            event_id=event_id,
            from_query=True,
        )
        await settle(engine, payment)
    except Exception as exc:  # one order never stops the others; its next check is scheduled
        log.error("topups.reconcile_failed", **safe_error_fields(exc))


async def reconcile(engine: AsyncEngine, telebirr: TelebirrPort) -> int:
    """One worker run. Returns how many orders were asked about."""
    async with engine.connect() as conn:
        due = await db_now_ms(conn)  # what is claimed in this run is never due again within it
    stop_at = time.monotonic() + BUDGET_S
    asked = 0
    while time.monotonic() < stop_at:
        batch = await _claim(engine, due)
        if not batch:
            break
        await asyncio.gather(*(_check(engine, telebirr, order_id) for order_id in batch))
        asked += len(batch)
    return asked
