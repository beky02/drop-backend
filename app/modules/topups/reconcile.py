"""Reconciliation (TDD §2.2 step 6; plan D1, §3.3; review R4, X1; B09b): ask telebirr about orders whose
notify hasn't arrived.

An order telebirr called FAILED or EXPIRED is asked about too until it is 24 h old (plan D30): it can still
be paid, and that notify can be lost as well.

Run every minute by the worker. Each run stands for one minute of the DB clock (`core.payments.check_tick`):

- **The queue is built once per run** (one statement, no join, no lock) and claimed by primary key, every
  condition checked again on the locked row, `SKIP LOCKED`. **Payable orders first** (R12 = A: under 20
  minutes old), then the rest, **fair per user** inside each group: everyone's oldest due order before
  anyone's second.
- **A rolling pool** of calls: a slow answer holds its own slot, never the others'. No claim after 45 s into
  the tick, so every call ends before its lease.
- **The claim writes only a lease** (its own column), which ends 5 s before the next tick. A query that
  failed, or a worker that died, is asked again there, in the place it had. An answer that was applied
  schedules the next one from the tick, with a compare-and-set on the claim, so a notify that made the order
  due in between always wins.
- **An order expires only on telebirr's word**, judged as of when it was asked: a payment made after the
  question is never expired by its answer. Past 24 h, one that can't be answered opens one case and moves to
  the slow gap.
- **A failed claim doesn't end the run**: its ids go back to the front, and the run goes on after a pause.
- **A cancelled run** (a deploy: arq cancels at SIGTERM) ends the leases of the calls it killed, so the
  startup run of the same tick asks them again.

Alerts (Sentry messages, kinds and counts only): an order still unanswered more than a minute after its time
(it has lost two chances: one more and a lost notify waits over 5 minutes), a run whose queries mostly failed,
failed claims, and a run that failed or was cancelled.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Final

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import from_ms, to_ms
from app.core.payments import (
    CHECK_SLOW_TICKS,
    RESERVE_FOR_MS,
    OrderState,
    check_late,
    check_lease_until,
    check_tick,
    claims_until,
    expires,
    mostly_failed,
    next_check_at,
    unanswered_check_at,
)
from app.modules.topups import evidence, repo
from app.modules.topups.cases import CaseKind, Cases
from app.modules.topups.payments import Payment, settle
from app.modules.topups.retry import retry_busy
from app.shared.db import db_now_ms, tx
from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger
from app.shared.ports import OrderStatus, TelebirrError, TelebirrOrderNotFound, TelebirrPort

log = get_logger(__name__)

QUEUE_MAX: Final = 20_000  # more than one run can ask; a full queue that runs out is built again
PAUSE_S: Final = 1.0  # after a failed claim

LATE_ALERT: Final = "reconciliation late"
FAILING_ALERT: Final = "reconciliation queries failing"
CLAIM_FAILED_ALERT: Final = "reconciliation claim failed"
RUN_FAILED_ALERT: Final = "reconciliation run failed"
RUN_CANCELLED_ALERT: Final = "reconciliation run cancelled"


def spread_of(order_id: uuid.UUID) -> int:
    """Which of the slow gap's three ticks this order is asked on."""
    return order_id.int % CHECK_SLOW_TICKS


@dataclass(frozen=True, slots=True)
class _Claimed:
    order_id: uuid.UUID
    status: OrderState  # as it was when claimed
    created_at: int
    asked_at: int
    count: int  # check_count after this claim: with the lease, what makes the claim ours


class _Run:
    """One run: its tick, its lease, its claim window, and what happened, for the alerts."""

    def __init__(
        self, engine: AsyncEngine, telebirr: TelebirrPort, due: datetime, *, tick: int, timeout_ms: int
    ):
        self.engine, self.telebirr, self.due = engine, telebirr, due
        self.tick = tick
        self.lease = from_ms(check_lease_until(tick))
        self.stop_ms = claims_until(tick, timeout_ms)
        self.young_since = from_ms(to_ms(due) - RESERVE_FOR_MS)
        self._began, self._due_ms = time.monotonic(), to_ms(due)
        self.closed = False
        self.asked = self.failed = self.claim_failures = 0

    def open(self) -> bool:
        """The DB clock as read at the start, moved on by the monotonic clock: cheap, and it never steps."""
        return not self.closed and self._due_ms + (time.monotonic() - self._began) * 1000 < self.stop_ms

    async def queue(self) -> list[uuid.UUID] | None:
        """None: the statement failed."""
        try:
            async with self.engine.connect() as conn:
                return await repo.due_queue(conn, self.due, self.young_since, QUEUE_MAX)
        except Exception as exc:
            self._claim_failed(exc)
            return None

    async def claim(self, ids: list[uuid.UUID]) -> list[_Claimed] | None:
        """None: the claim failed. Nothing once the window has closed on the DB clock."""
        try:
            async with tx(self.engine) as conn:
                now = to_ms(await db_now_ms(conn))
                if now >= self.stop_ms:
                    self.closed = True
                    return []
                rows = await repo.claim(conn, ids, self.due, self.lease)
        except Exception as exc:
            self._claim_failed(exc)
            return None
        self.asked += len(rows)
        place = {order_id: n for n, order_id in enumerate(ids)}
        rows.sort(key=lambda row: place[row.id])  # asked in the queue's order, not the update's
        return [
            _Claimed(row.id, row.status, to_ms(row.created_at), now, int(row.check_count)) for row in rows
        ]

    def _claim_failed(self, exc: Exception) -> None:
        self.claim_failures += 1
        log.error("topups.reconcile_claim_failed", **safe_error_fields(exc))

    async def release(self, killed: list[_Claimed]) -> None:
        """End the leases of calls this run killed, only while the claims are still ours. Best effort: if it
        fails, they end 5 s before the next tick, as a failed query's do."""
        try:
            async with tx(self.engine) as conn:
                await repo.release(conn, [c.order_id for c in killed], [c.count for c in killed], self.lease)
        except Exception as exc:
            log.warning("topups.reconcile_release_failed", **safe_error_fields(exc))

    async def pause(self) -> None:
        await asyncio.sleep(PAUSE_S)

    # ------------------------------------------------------------ one order
    async def check(self, claimed: _Claimed) -> None:
        try:
            answer: OrderStatus | None = None
            signed: Mapping[str, str]
            try:
                answer = await self.telebirr.query_order(claimed.order_id)
            except TelebirrOrderNotFound as exc:
                signed = exc.evidence
            except TelebirrError as exc:
                self.failed += 1
                log.warning("topups.query_failed", error=type(exc).__name__)
                if expires(claimed.created_at, claimed.asked_at):
                    await retry_busy(partial(self._unanswered, claimed))
                return  # the lease ends before the next tick, and the order keeps its place
            else:
                signed = answer.evidence

            was_open = claimed.status == "PENDING"
            changes = answer is not None and (
                answer.state == "PAID" or (was_open and answer.state != "PENDING")
            )
            # only an answer that can change something is evidence (hundreds of checks a day per order)
            if changes or (was_open and expires(claimed.created_at, claimed.asked_at)):
                reported = None if answer is None else (answer.state, answer.amount_santim)
                event_id = await evidence.store_answer(
                    self.engine, evidence.QUERY, signed, claimed.order_id, reported
                )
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
                    await retry_busy(partial(settle, self.engine, payment))
            await retry_busy(partial(self._move_on, claimed))
        except Exception as exc:  # one order never stops the others; the next tick asks again
            log.error("topups.reconcile_failed", **safe_error_fields(exc))

    async def _move_on(self, claimed: _Claimed) -> None:
        """The answer was applied: when to ask again, or never. Both only if the claim is still ours."""
        async with tx(self.engine) as conn:
            if expires(claimed.created_at, claimed.asked_at):
                await repo.give_up(conn, claimed.order_id, self.lease, claimed.count)  # a PENDING one expires
            else:
                later = from_ms(next_check_at(claimed.created_at, self.tick, spread_of(claimed.order_id)))
                await repo.schedule_check(conn, claimed.order_id, self.lease, claimed.count, later)

    async def _unanswered(self, claimed: _Claimed) -> None:
        """Past 24 h with no answer (K2-10, M2-L8): it can't expire without telebirr's word, so a person
        looks, and it is asked on the slow gap. No evidence row: there is nothing signed to keep."""
        cases = Cases()
        async with tx(self.engine) as conn:
            later = from_ms(unanswered_check_at(self.tick))
            if await repo.defer_check(conn, claimed.order_id, self.lease, claimed.count, later):
                user_id = await repo.order_owner(conn, claimed.order_id)
                await cases.open(conn, CaseKind.QUERY_UNANSWERED, claimed.order_id, user_id=user_id)
        cases.alert()

    # ------------------------------------------------------------ the end of a run
    async def alert(self) -> None:
        if self.claim_failures:
            log.error("topups.reconcile_claims_failed", count=self.claim_failures)
            sentry_sdk.capture_message(CLAIM_FAILED_ALERT, level="error")
        if mostly_failed(self.asked, self.failed):
            log.error("topups.reconcile_queries_failing", asked=self.asked, failed=self.failed)
            sentry_sdk.capture_message(FAILING_ALERT, level="error")
        async with self.engine.connect() as conn:
            oldest = await repo.oldest_due(conn, self.due)
        if oldest is not None and check_late(to_ms(self.due), to_ms(oldest)):
            log.error("topups.reconcile_late", late_s=(to_ms(self.due) - to_ms(oldest)) // 1000)
            sentry_sdk.capture_message(LATE_ALERT, level="error")


async def _run(run: _Run, concurrency: int) -> None:
    queue: deque[uuid.UUID] = deque()
    refill, claiming = True, True  # refill: build the queue (again) when it runs out
    running: dict[asyncio.Task[None], _Claimed] = {}
    try:
        while True:
            free = concurrency - len(running)
            if claiming and free:
                claiming = run.open()
            if claiming and free:
                if not queue and refill:
                    built = await run.queue()
                    if built is None:
                        await run.pause()
                        continue
                    queue.extend(built)
                    refill = len(built) == QUEUE_MAX
                if not queue:
                    claiming = False
                    continue
                batch = [queue.popleft() for _ in range(min(free, len(queue)))]
                claimed = await run.claim(batch)
                if claimed is None:
                    queue.extendleft(reversed(batch))  # they keep their place
                    await run.pause()
                    continue
                for each in claimed:
                    running[asyncio.create_task(run.check(each))] = each
                continue
            if not running:
                break
            done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                del running[task]
    except Exception:
        await asyncio.gather(*running)  # an unexpected error doesn't throw away the answers on their way
        raise
    finally:
        killed = [claimed for task, claimed in running.items() if not task.done()]  # only when cancelled
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        if killed:  # a deploy: the startup run of this tick asks them again (review finding 1)
            await asyncio.shield(run.release(killed))


async def reconcile(
    engine: AsyncEngine, telebirr: TelebirrPort, *, timeout_ms: int, concurrency: int, aligned: bool = True
) -> int:
    """One worker run. Returns how many orders were asked about. `timeout_ms` is the adapter's, per call.

    `aligned=False` is for tests only: the run's own start counts as its tick, so that any second of the
    minute acts like the first (an aligned run that starts 45-55 s into a minute claims nothing)."""
    try:
        async with engine.connect() as conn:
            due = await db_now_ms(conn)  # what is claimed in this run is never due again within it
        tick = check_tick(to_ms(due)) if aligned else to_ms(due)
        run = _Run(engine, telebirr, due, tick=tick, timeout_ms=timeout_ms)
        await _run(run, concurrency)
        await run.alert()
    except asyncio.CancelledError:
        log.warning("topups.reconcile_cancelled")
        sentry_sdk.capture_message(RUN_CANCELLED_ALERT, level="warning")
        raise
    except Exception as exc:
        log.error("topups.reconcile_run_failed", **safe_error_fields(exc))
        sentry_sdk.capture_message(RUN_FAILED_ALERT, level="error")
        raise
    return run.asked
