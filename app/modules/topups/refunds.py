"""Refunds at telebirr: the worker that sends them and the one place their answers are applied (plan §3.4).

A refund is claimed in a short transaction (the attempt is counted **before** the call, so a crash in the
middle counts as an attempt whose outcome is unknown), sent with no transaction open, and applied under
wallet → order → refund locks:

- SUCCEEDED: `topup_orders.refunded_santim` grows.
- FAILED (only as `core.payments.refund_outcome` allows): `RETURN_REVERSAL` of that refund's debit, at once.
- unknown (timeout, 5xx, processing, unreadable): retried with the same refund id, with backoff.
- anything else: REVIEW and a finance case; the debit stands.

An answer that arrives after the end never moves money: it opens a case. A success reported after a failure
also stops a reversal that hasn't been booked yet.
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
    REFUND_OVERDUE_MS,
    RefundAnswer,
    refund_outcome,
    refund_retry_delay_ms,
)
from app.modules.topups import evidence, repo
from app.modules.topups.cases import CaseKind, Cases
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
ORDER_NOT_FOUND: Final = "ORDER_NOT_FOUND"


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
    from_notify: bool


async def _reverse(conn: AsyncConnection, refund: Row[Any], cases: Cases) -> None:
    """Give a FAILED refund's debit back. Caller holds the wallet and refund locks."""
    if await repo.case_exists(conn, CaseKind.REFUND_AFTER_FAILURE.value, refund.id):
        return  # telebirr may have paid it after all
    debited = await entry_for_key(conn, refund.user_id, debit_key(refund.id))
    if debited is None:  # impossible: the debit is booked in the transaction that queues the refund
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
            await cases.open(
                conn,
                CaseKind.REFUND_MISMATCH,
                found.id,
                user_id=found.user_id,
                amount_santim=answer.amount_santim,
            )
        else:
            await lock_for_update(conn, found.user_id)  # wallet → order → refund (ADR-015)
            await repo.lock_order(conn, found.order_id)
            refund = await repo.lock_refund(conn, found.id)
            await _apply_locked(conn, refund, answer, cases)
    cases.alert()


async def _apply_locked(conn: AsyncConnection, refund: Row[Any], answer: Answer, cases: Cases) -> None:
    async def case(kind: CaseKind) -> None:
        await cases.open(
            conn,
            kind,
            refund.id,
            user_id=refund.user_id,
            amount_santim=int(refund.amount_santim),
            code=answer.code,
        )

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
    outcome = refund_outcome(
        answer.state,
        answer.code,
        attempts=int(refund.attempts),  # as it is now: a later attempt makes a refusal ambiguous
        from_notify=answer.from_notify,
        reversible=refund.kind == RETURN,
    )
    if outcome == "RETRY" or (outcome == "REVIEW" and status == "REVIEW"):
        return
    now = await db_now_ms(conn)
    await repo.finish_refund(
        conn,
        refund.id,
        outcome,
        refund_no=answer.refund_no,
        code=answer.code,
        finished_at=None if outcome == "REVIEW" else now,
    )
    if outcome == "SUCCEEDED":
        await repo.add_refunded(conn, refund.order_id, int(refund.amount_santim))
    elif outcome == "FAILED":
        await _reverse(conn, refund, cases)
    else:
        await case(CaseKind.REFUND_REVIEW)


async def _claim(engine: AsyncEngine, due: datetime) -> list[Row[Any]]:
    async with tx(engine) as conn:
        rows = await repo.due_refunds(conn, due, BATCH)
        if rows:
            now = await db_now_ms(conn)
            for row in rows:
                attempts = int(row.attempts) + 1
                later = now + timedelta(milliseconds=refund_retry_delay_ms(attempts))
                await repo.claim_refund(conn, row.id, attempts, later)
    return rows


async def _send(engine: AsyncEngine, telebirr: TelebirrPort, notify_url: str, refund: Row[Any]) -> None:
    amount = int(refund.amount_santim)
    request = RefundRequest(refund.order_id, refund.id, amount, REFUND_REASON, notify_url)
    try:
        try:
            result = await telebirr.refund(request)
        except TelebirrOrderNotFound:
            answer = Answer(refund.id, refund.order_id, amount, "FAILED", ORDER_NOT_FOUND, None, False)
        except TelebirrError as exc:
            log.warning("topups.refund_unknown_outcome", error=type(exc).__name__)
            return  # never a failure: the claim already scheduled the retry
        else:
            await evidence.store_answer(engine, evidence.REFUND, result.evidence, refund.order_id)
            answer = Answer(
                refund.id,
                refund.order_id,
                amount,
                result.state,
                result.failure_code,
                result.refund_no,
                False,
            )
        await apply_answer(engine, answer)
    except Exception as exc:  # one refund never stops the others; its retry is scheduled
        log.error("topups.refund_failed_to_apply", **safe_error_fields(exc))


async def _open_overdue(engine: AsyncEngine) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        before = await db_now_ms(conn) - timedelta(milliseconds=REFUND_OVERDUE_MS)
        kind = CaseKind.REFUND_OVERDUE
        for row in await repo.overdue_refunds(conn, before, kind.value, SWEEP_LIMIT):
            await cases.open(conn, kind, row.id, user_id=row.user_id, amount_santim=int(row.amount_santim))
    cases.alert()


async def _retry_reversals(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        waiting = await repo.unreversed(conn, CaseKind.REFUND_AFTER_FAILURE.value, SWEEP_LIMIT)
    for refund_id in waiting:
        cases = Cases()
        try:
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
    """One worker run: send what is due, retry waiting reversals, flag what is overdue. Returns calls made."""
    async with engine.connect() as conn:
        due = await db_now_ms(conn)  # a refund claimed in this run is never due again within it
    stop_at = time.monotonic() + BUDGET_S
    sent = 0
    while time.monotonic() < stop_at:
        batch = await _claim(engine, due)
        if not batch:
            break
        await asyncio.gather(*(_send(engine, telebirr, notify_url, refund) for refund in batch))
        sent += len(batch)
    await _retry_reversals(engine)
    await _open_overdue(engine)
    return sent
