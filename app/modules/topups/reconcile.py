"""Reconciliation (TDD §2.2 step 6; plan D1, §3.3; review R4, X1): ask telebirr about orders whose notify
hasn't arrived.

An order telebirr called FAILED or EXPIRED is asked about too until it is 24 h old (plan D30): it can still
be paid, and that notify can be lost as well.

Run every minute by the worker:

- **Claims are fair per user**: everyone's oldest due order comes before anyone's second one.
- **A rolling pool** of calls: a slow answer holds its own slot, never the others'. No claim after the run's
  budget, so every lease ends before the next tick.
- **The claim writes only a lease.** A query that failed, or a worker that died, is therefore asked again on
  the next tick. An answer that was applied schedules the next one from the start of this run, with a
  compare-and-set on the lease, so a notify that made the order due in between always wins.
- **An order expires only on telebirr's word**, judged as of when it was asked: a payment made after the
  question is never expired by its answer.

An order still due 2 minutes after its time means we are over capacity: that alerts.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Final

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import from_ms, to_ms
from app.core.payments import (
    CHECK_BACKLOG_MS,
    OrderState,
    check_claim_budget_ms,
    check_lease_until,
    expires,
    next_check_at,
)
from app.modules.topups import evidence, repo
from app.modules.topups.payments import Payment, settle
from app.modules.topups.retry import retry_busy
from app.shared.db import db_now_ms, tx
from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger
from app.shared.ports import OrderStatus, TelebirrError, TelebirrOrderNotFound, TelebirrPort

log = get_logger(__name__)

BACKLOG_ALERT: Final = "reconciliation backlog"


@dataclass(frozen=True, slots=True)
class _Claimed:
    order_id: uuid.UUID
    status: OrderState  # as it was when claimed
    created_at: int
    asked_at: int
    lease: datetime


async def _claim(engine: AsyncEngine, due: datetime, limit: int, timeout_ms: int) -> list[_Claimed]:
    async with tx(engine) as conn:
        rows = await repo.due_orders(conn, due, limit)
        if not rows:
            return []
        now = to_ms(await db_now_ms(conn))
        lease = from_ms(check_lease_until(to_ms(due), now, timeout_ms))
        await repo.lease_orders(conn, [row.id for row in rows], lease)
    return [_Claimed(row.id, row.status, to_ms(row.created_at), now, lease) for row in rows]


async def _move_on(engine: AsyncEngine, claimed: _Claimed, due: datetime) -> None:
    """The answer was applied: when to ask again, or never. Both only if nobody moved the order since."""
    async with tx(engine) as conn:
        if expires(claimed.created_at, claimed.asked_at):
            await repo.give_up(conn, claimed.order_id, claimed.lease)  # only a PENDING one changes status
        else:
            later = from_ms(next_check_at(claimed.created_at, to_ms(due)))
            await repo.schedule_check(conn, claimed.order_id, claimed.lease, later)


async def _check(engine: AsyncEngine, telebirr: TelebirrPort, claimed: _Claimed, due: datetime) -> None:
    try:
        answer: OrderStatus | None = None
        signed: Mapping[str, str]
        try:
            answer = await telebirr.query_order(claimed.order_id)
        except TelebirrOrderNotFound as exc:
            signed = exc.evidence
        except TelebirrError as exc:
            log.warning("topups.query_failed", error=type(exc).__name__)
            return  # the lease runs out before the next tick
        else:
            signed = answer.evidence

        was_open = claimed.status == "PENDING"
        changes = answer is not None and (answer.state == "PAID" or (was_open and answer.state != "PENDING"))
        # only an answer that can change something is evidence (hundreds of checks a day per order)
        if changes or (was_open and expires(claimed.created_at, claimed.asked_at)):
            reported = None if answer is None else (answer.state, answer.amount_santim)
            event_id = await evidence.store_answer(engine, evidence.QUERY, signed, claimed.order_id, reported)
            if changes and answer is not None:
                payment = Payment(
                    order_id=claimed.order_id,
                    state=answer.state,
                    amount_santim=answer.amount_santim,
                    trade_no=answer.trade_no,
                    event_id=event_id,
                    from_query=True,
                    paid_at=answer.paid_at,
                )
                await retry_busy(partial(settle, engine, payment))
        await retry_busy(partial(_move_on, engine, claimed, due))
    except Exception as exc:  # one order never stops the others; the next tick asks again
        log.error("topups.reconcile_failed", **safe_error_fields(exc))


async def _alert_backlog(engine: AsyncEngine, due: datetime) -> None:
    async with engine.connect() as conn:
        oldest = await repo.oldest_due(conn, due)
    if oldest is None:
        return
    behind_ms = to_ms(due) - to_ms(oldest)
    if behind_ms > CHECK_BACKLOG_MS:
        log.error("topups.reconcile_backlog", oldest_due_s=behind_ms // 1000)
        sentry_sdk.capture_message(BACKLOG_ALERT, level="error")


async def reconcile(engine: AsyncEngine, telebirr: TelebirrPort, *, timeout_ms: int, concurrency: int) -> int:
    """One worker run. Returns how many orders were asked about. `timeout_ms` is the adapter's, per call."""
    began = time.monotonic()
    async with engine.connect() as conn:
        due = await db_now_ms(conn)  # what is claimed in this run is never due again within it
    stop_at = began + check_claim_budget_ms(timeout_ms) / 1000
    running: set[asyncio.Task[None]] = set()
    asked, more = 0, True
    try:
        while True:
            free = concurrency - len(running)
            if more and free and time.monotonic() < stop_at:
                batch = await _claim(engine, due, free, timeout_ms)
                more = len(batch) == free
                asked += len(batch)
                running |= {asyncio.create_task(_check(engine, telebirr, each, due)) for each in batch}
            if not running:
                break
            _, running = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
    except Exception:
        await asyncio.gather(*running)  # a failed claim doesn't throw away the answers on their way
        raise
    finally:
        for task in running:  # only left when this run was cancelled: their leases bring them back
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
    await _alert_backlog(engine, due)
    return asked
