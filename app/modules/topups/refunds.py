"""Refunds at telebirr: the worker that sends them and the one place their answers are applied (plan §3.4;
review R1, X2, X4).

A refund is claimed in a short transaction (the attempt is counted **before** the call, so a crash in the
middle counts as an attempt whose outcome is unknown) and sent with no transaction open. The answer is stored
with the row first, so a crash or a busy wallet means applying it again, never asking again. It is applied
under wallet → order → refund locks:

- SUCCEEDED: `topup_orders.refunded_santim` grows.
- FAILED (only as `core.payments.refund_outcome` allows): `RETURN_REVERSAL` of that refund's debit, at once.
- processing: wait for telebirr's notify. Never sent again.
- unknown (timeout, 5xx, unreadable): retried with the same refund id, with backoff.
- anything else: REVIEW and a finance case; the debit stands. Only a success moves it on from there.
- no end after 24 h: a sent one goes to REVIEW, so finance can settle it by hand without a retry racing them.

`reported_paid_at` is the one "maybe paid" fact: any signed word of success, from any source, sets it for
good. Such a refund is never sent, never reversed, and keeps its order's room used.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.money import Santim
from app.core.payments import (
    ORDER_NOT_FOUND,
    REFUND_OVERDUE_MS,
    RefundAnswer,
    known_refund_code,
    refund_outcome,
    refund_retry_delay_ms,
)
from app.modules.topups import evidence, repo
from app.modules.topups.cases import CaseKind, Cases
from app.modules.topups.retry import retry_busy
from app.modules.topups.returns import RETURN, debit_key
from app.modules.wallet.interface import LedgerType, RefType, credit, entry_for_key, lock_for_update
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError, safe_error_fields
from app.shared.logging import get_logger
from app.shared.ports import RefundRequest, TelebirrError, TelebirrOrderNotFound, TelebirrPort

log = get_logger(__name__)

BATCH: Final = 8  # claimed and sent at once, so every call starts well inside its lease
BUDGET_S: Final = 25.0
SWEEP_LIMIT: Final = 200
REFUND_REASON: Final = "DROP balance returned"


def reversal_key(refund_id: uuid.UUID) -> str:
    return f"return-reversal:{refund_id}"


@dataclass(frozen=True, slots=True)
class Answer:
    refund_id: uuid.UUID
    order_id: uuid.UUID
    amount_santim: int
    state: RefundAnswer
    code: str | None
    refund_no: str | None
    event_id: uuid.UUID  # the committed `payment_events` row that says so


async def _lock(conn: AsyncConnection, found: Row[Any]) -> Row[Any]:
    await lock_for_update(conn, found.user_id)  # wallet → order → refund (ADR-015)
    await repo.lock_order(conn, found.order_id)
    return await repo.lock_refund(conn, found.id)


async def report_paid(
    conn: AsyncConnection, found: Row[Any], event_id: uuid.UUID | None, cases: Cases
) -> Row[Any]:
    """A word of success that can't decide by itself (an old notify, another amount, the settlement report,
    the wrong webhook): it blocks a reversal for good, and a refund that is out goes to finance. Returns the
    refund as it was. The caller opens the case that says what arrived."""
    refund = await _lock(conn, found)
    if refund.reported_paid_at is None:
        await repo.report_paid(conn, refund.id, await db_now_ms(conn), event_id)
    if refund.status == "SENT":
        await repo.hold_for_review(conn, refund.id)
    elif refund.status == "FAILED":
        await cases.open(
            conn,
            CaseKind.REFUND_AFTER_FAILURE,
            refund.id,
            user_id=refund.user_id,
            amount_santim=int(refund.amount_santim),
        )
    return refund


async def _reverse(conn: AsyncConnection, refund: Row[Any], cases: Cases) -> None:
    """Give a FAILED refund's debit back. Caller holds the wallet and refund locks."""
    if refund.reported_paid_at is not None:
        return  # telebirr may have paid it after all (the 0007 trigger is the backstop)
    debited = await entry_for_key(conn, refund.user_id, debit_key(refund.id))
    if debited is None:  # impossible: the debit commits with the refund (0007)
        raise RuntimeError("a return refund without its debit (return_debit_link)")
    amount = Santim(int(refund.amount_santim))
    try:
        entry = await credit(
            conn,
            refund.user_id,
            amount,
            LedgerType.RETURN_REVERSAL,
            RefType.RETURN,
            refund.id,
            reversal_key(refund.id),
            reverses=debited.id,
        )
    except ProblemError as exc:
        if exc.code is not ErrorCode.BALANCE_CAP:
            raise
        # nothing was written (the ceiling is checked before the insert): retried until it fits (plan D23)
        await cases.open(
            conn,
            CaseKind.REVERSAL_BLOCKED,
            refund.id,
            user_id=refund.user_id,
            amount_santim=int(amount),
        )
        return
    await repo.set_reversal(conn, refund.id, entry.id)


async def apply_answer(engine: AsyncEngine, answer: Answer) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        found = await repo.refund(conn, answer.refund_id)
        if found is None:
            await cases.open(
                conn, CaseKind.REFUND_UNKNOWN, answer.refund_id, amount_santim=answer.amount_santim
            )
        elif found.order_id != answer.order_id or int(found.amount_santim) != answer.amount_santim:
            if answer.state == "SUCCEEDED":
                await report_paid(conn, found, answer.event_id, cases)
            await cases.open(
                conn,
                CaseKind.REFUND_MISMATCH,
                found.id,
                user_id=found.user_id,
                amount_santim=answer.amount_santim,
            )
        else:
            await _apply_locked(conn, await _lock(conn, found), answer, cases)
    cases.alert()


async def _apply_locked(conn: AsyncConnection, refund: Row[Any], answer: Answer, cases: Cases) -> None:
    code = known_refund_code(answer.code) if answer.state == "FAILED" else None

    async def case(kind: CaseKind) -> None:
        await cases.open(
            conn,
            kind,
            refund.id,
            user_id=refund.user_id,
            amount_santim=int(refund.amount_santim),
            code=code,
        )

    now = await db_now_ms(conn)
    if answer.state == "SUCCEEDED" and refund.reported_paid_at is None:
        await repo.report_paid(conn, refund.id, now, answer.event_id)
    status = refund.status
    if status == "QUEUED":
        await case(CaseKind.REFUND_UNEXPECTED)
        return
    if status == "SUCCEEDED":
        if answer.state == "FAILED":
            await case(CaseKind.REFUND_CONFLICT)
        return
    if status == "FAILED":
        if answer.state == "SUCCEEDED":
            await case(CaseKind.REFUND_AFTER_FAILURE)
        return

    reversible = refund.kind == RETURN
    outcome = refund_outcome(
        answer.state,
        code,
        status=status,
        attempts=int(refund.attempts),  # as it is now: a later attempt makes a refusal ambiguous
        reversible=reversible,
        # also a success that was stored and not applied yet (the worker died in between)
        success_seen=refund.reported_paid_at is not None or refund.answer_state == "SUCCEEDED",
    )
    if answer.state == "FAILED" and reversible:
        # refused: out of the pool until finance clears it, so it can't block the older orders (review R1)
        await repo.block_refunds(conn, refund.order_id, now)
    if outcome == "NOOP":
        return
    if outcome == "WAIT":
        if refund.answer_state in (None, "PENDING"):  # never over a final answer still to be applied
            await repo.wait_for_notify(
                conn, refund.id, now=now, event_id=answer.event_id, refund_no=answer.refund_no
            )
        return
    await repo.finish_refund(
        conn,
        refund.id,
        outcome,
        event_id=answer.event_id,
        state=answer.state,
        refund_no=answer.refund_no,
        code=code,
        finished_at=None if outcome == "REVIEW" else now,
    )
    if outcome == "SUCCEEDED":
        await repo.add_refunded(conn, refund.order_id, int(refund.amount_santim))
    elif outcome == "FAILED":
        await case(CaseKind.REFUND_REFUSED)
        await _reverse(conn, refund, cases)
    else:
        await case(CaseKind.REFUND_REVIEW)


async def _claim(engine: AsyncEngine, due: datetime) -> list[Row[Any]]:
    async with tx(engine) as conn:
        rows = await repo.due_refunds(conn, due, BATCH)
        if rows:
            now = await db_now_ms(conn)
            for row in rows:
                stored = row.answer_state is not None  # only to be applied again: not another attempt
                attempts = int(row.attempts) + (0 if stored else 1)
                later = now + timedelta(milliseconds=refund_retry_delay_ms(attempts))
                if stored:
                    await repo.postpone_refund(conn, row.id, later)
                else:
                    await repo.claim_refund(conn, row.id, attempts, later)
    return rows


async def _ask(
    engine: AsyncEngine, telebirr: TelebirrPort, notify_url: str, refund: Row[Any]
) -> Answer | None:
    """Send it and store what telebirr said. None: we don't know what happened."""
    amount = int(refund.amount_santim)
    request = RefundRequest(refund.order_id, refund.id, amount, REFUND_REASON, notify_url)
    state: RefundAnswer
    code: str | None
    refund_no: str | None
    try:
        result = await telebirr.refund(request)
    except TelebirrOrderNotFound as exc:
        state, code, refund_no, signed = "FAILED", ORDER_NOT_FOUND, None, exc.evidence
    except TelebirrError as exc:
        log.warning("topups.refund_unknown_outcome", error=type(exc).__name__)
        return None  # never a failure: the claim already scheduled the retry
    else:
        state, code, refund_no = result.state, known_refund_code(result.failure_code), result.refund_no
        signed = dict(result.evidence)
    event_id = await evidence.store_answer(engine, evidence.REFUND, signed, refund.order_id, (state, amount))

    async def keep() -> None:
        async with tx(engine) as conn:
            await repo.store_answer(
                conn, refund.id, event_id=event_id, state=state, code=code, refund_no=refund_no
            )

    await retry_busy(keep)
    return Answer(refund.id, refund.order_id, amount, state, code, refund_no, event_id)


async def _send(engine: AsyncEngine, telebirr: TelebirrPort, notify_url: str, refund: Row[Any]) -> None:
    try:
        if refund.answer_state is not None:
            answer: Answer | None = Answer(
                refund.id,
                refund.order_id,
                int(refund.amount_santim),
                refund.answer_state,
                refund.answer_code,
                refund.telebirr_refund_no,
                refund.answer_event_id,
            )
        else:
            answer = await _ask(engine, telebirr, notify_url, refund)
        if answer is not None:
            await retry_busy(lambda: apply_answer(engine, answer))
    except Exception as exc:  # one refund never stops the others; the claim scheduled its next turn
        log.error("topups.refund_failed_to_apply", **safe_error_fields(exc))


async def _settle_overdue(engine: AsyncEngine) -> None:
    kind = CaseKind.REFUND_OVERDUE
    async with engine.connect() as conn:
        before = await db_now_ms(conn) - timedelta(milliseconds=REFUND_OVERDUE_MS)
        overdue = await repo.overdue_refunds(conn, before, kind.value, SWEEP_LIMIT)
    for found in overdue:
        cases = Cases()
        try:
            async with tx(engine) as conn:
                refund = await _lock(conn, found)
                if refund.status not in ("QUEUED", "SENT"):
                    continue
                await cases.open(
                    conn, kind, refund.id, user_id=refund.user_id, amount_santim=int(refund.amount_santim)
                )
                to_apply = refund.answer_state is not None and refund.waiting_since is None
                if refund.status == "SENT" and not to_apply:
                    await repo.hold_for_review(conn, refund.id)
        except Exception as exc:  # one refund never stops the others
            log.error("topups.overdue_failed", **safe_error_fields(exc))
            continue
        cases.alert()


async def _retry_reversals(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        waiting = await repo.unreversed(conn, SWEEP_LIMIT)
    for refund_id in waiting:
        cases = Cases()
        try:
            async with tx(engine) as conn:  # to the back of the line first, whatever happens to it next
                await repo.postpone_refund(conn, refund_id, await db_now_ms(conn))
            async with tx(engine) as conn:
                found = await repo.refund(conn, refund_id)
                if found is None:  # pragma: no cover - refunds are never deleted
                    continue
                await lock_for_update(conn, found.user_id)
                refund = await repo.lock_refund(conn, refund_id)
                if refund.status == "FAILED" and refund.reversal_entry_id is None:
                    await _reverse(conn, refund, cases)
        except Exception as exc:  # one reversal never stops the others
            log.error("topups.reversal_failed", **safe_error_fields(exc))
            continue
        cases.alert()


async def send_refunds(engine: AsyncEngine, telebirr: TelebirrPort, notify_url: str) -> int:
    """One worker run: send or apply what is due, retry waiting reversals, hand over what is overdue.
    Returns how many refunds it worked on."""
    async with engine.connect() as conn:
        due = await db_now_ms(conn)  # a refund claimed in this run is never due again within it
    stop_at = time.monotonic() + BUDGET_S
    handled = 0
    while time.monotonic() < stop_at:
        batch = await _claim(engine, due)
        if not batch:
            break
        await asyncio.gather(*(_send(engine, telebirr, notify_url, refund) for refund in batch))
        handled += len(batch)
    await _retry_reversals(engine)
    await _settle_overdue(engine)
    return handled
