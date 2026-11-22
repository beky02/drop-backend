"""Daily settlement reconcile (TDD §2.2 step 6, §10.2; plan D20; review X3): telebirr's report against our
records.

Every mismatch becomes a finance case, and so does one payment or refund that moved more than once. The
report never credits or finishes anything: a payment it shows that we haven't credited makes the order due
for a query, and the query settles it. **Every refund row is a case:** DROP makes no refunds (ADR-016), so
telebirr made it from its side, and no balance moves for it.

Each run reads the last three Addis days (idempotent), so one missed run loses nothing. The signed report is
stored before it is matched. One bad row never hides the others or discards the day: it opens a case.
"Missing from the report" is judged only when every day's report was read and matched, and only for money
that moved before yesterday. A row that says REFUND and names an order holds it, readable or not.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter
from collections.abc import Mapping
from datetime import date, datetime, time
from functools import partial
from typing import Any

import sentry_sdk
from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.limits import ADDIS_ABABA
from app.core.payments import settlement_days
from app.modules.topups import evidence, repo
from app.modules.topups.cases import CaseKind, Cases
from app.modules.topups.payments import hold_refunded
from app.modules.topups.retry import retry_busy
from app.shared.db import db_now_ms, tx
from app.shared.errors import safe_error_fields
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import SettlementRow, TelebirrError, TelebirrPort, TelebirrReportUnreadable

log = get_logger(__name__)

SWEEP_LIMIT = 500


def _other_trade(ours: str | None, theirs: str | None) -> bool:
    return ours is not None and theirs is not None and ours != theirs


async def _match_payment(
    conn: AsyncConnection, row: SettlementRow
) -> tuple[CaseKind | None, Row[Any] | None]:
    order = await repo.find_and_lock_order(conn, row.subject_id)
    if order is None:
        return CaseKind.SETTLEMENT_UNKNOWN, None
    if int(order.amount_santim) != row.amount_santim:
        return CaseKind.SETTLEMENT_AMOUNT_MISMATCH, order
    if order.status != "PAID":
        await repo.check_now(conn, order.id, await db_now_ms(conn))
        return CaseKind.SETTLEMENT_NOT_CREDITED, order
    if _other_trade(order.telebirr_trade_no, row.trade_no):
        return CaseKind.SETTLEMENT_TRADE_NO_MISMATCH, order
    return None, order


async def _match(engine: AsyncEngine, day: date, row: SettlementRow, *, repeated: bool) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        kind: CaseKind | None
        user_id: uuid.UUID | None
        if row.kind == "PAYMENT":
            kind, order = await _match_payment(conn, row)
            user_id = None if order is None else order.user_id
        else:
            kind = None
            user_id = await hold_refunded(
                conn, cases, CaseKind.SETTLEMENT_REFUND_UNEXPECTED, row.subject_id, row.amount_santim
            )
        await repo.insert_settlement_item(
            conn,
            item_id=uuid7(),
            kind=row.kind,
            subject_id=row.subject_id,
            amount=row.amount_santim,
            trade_no=row.trade_no,
            settled_on=day,
        )
        found = [] if kind is None else [kind]
        if repeated or await repo.movements(conn, row.kind, row.subject_id) > 1:
            found.append(CaseKind.SETTLEMENT_DOUBLE_MOVEMENT)
        for each in found:
            await cases.open(
                conn,
                each,
                row.subject_id,
                user_id=user_id,
                amount_santim=row.amount_santim,
            )
    cases.alert()


async def _hold_bad_refund(engine: AsyncEngine, subject_id: uuid.UUID) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        await hold_refunded(conn, cases, CaseKind.SETTLEMENT_REFUND_UNEXPECTED, subject_id)
    cases.alert()


async def _flag_missing(engine: AsyncEngine, before: datetime) -> None:
    kind = CaseKind.SETTLEMENT_MISSING
    while True:
        cases = Cases()
        async with tx(engine) as conn:
            rows = await repo.payments_unsettled(conn, before, kind.value, SWEEP_LIMIT)
            for row in rows:
                await cases.open(
                    conn, kind, row.id, user_id=row.user_id, amount_santim=int(row.amount_santim)
                )
        cases.alert()
        if len(rows) < SWEEP_LIMIT:
            break


async def _flag_malformed(engine: AsyncEngine, day: date, where: str, rows_digest: str) -> None:
    cases = Cases()
    derived = hashlib.sha256(f"{day.isoformat()}|{where}|{rows_digest}".encode()).digest()[:16]
    async with tx(engine) as conn:
        await cases.open(conn, CaseKind.SETTLEMENT_MALFORMED, uuid.UUID(bytes=derived))
    cases.alert()


def _rows_digest(signed: Mapping[str, str]) -> str:
    return hashlib.sha256(signed.get("rows", "").encode("utf-8", "surrogatepass")).hexdigest()


async def _read_day(engine: AsyncEngine, telebirr: TelebirrPort, day: date) -> bool:
    """False if any of it couldn't be read or matched."""
    try:
        try:
            report = await telebirr.fetch_settlement(day)
        except TelebirrReportUnreadable as exc:
            await evidence.store_answer(engine, evidence.SETTLEMENT, exc.evidence, None)
            await _flag_malformed(engine, day, "report", _rows_digest(exc.evidence))
            return False
        await evidence.store_answer(engine, evidence.SETTLEMENT, report.evidence, None)
    except TelebirrError as exc:
        log.error("topups.settlement_unavailable", day=day.isoformat(), error=type(exc).__name__)
        return False
    except Exception as exc:  # a bad day never hides the others
        log.error("topups.settlement_failed", day=day.isoformat(), **safe_error_fields(exc))
        return False
    times = Counter((row.kind, row.subject_id) for row in report.rows)
    complete = not report.bad_rows
    digest = _rows_digest(report.evidence) if report.bad_rows else ""
    for index in report.bad_rows:
        try:
            await _flag_malformed(engine, day, str(index), digest)
        except Exception as exc:  # a bad row never hides the others
            log.error("topups.settlement_row_failed", day=day.isoformat(), **safe_error_fields(exc))
    for subject_id in dict.fromkeys(report.bad_refunds):
        try:
            await retry_busy(partial(_hold_bad_refund, engine, subject_id))
        except Exception as exc:  # a bad row never hides the others
            log.error("topups.settlement_row_failed", day=day.isoformat(), **safe_error_fields(exc))
    for row in report.rows:
        repeated = times[(row.kind, row.subject_id)] > 1
        try:
            await retry_busy(partial(_match, engine, day, row, repeated=repeated))
        except Exception as exc:  # a bad row never hides the others
            complete = False
            log.error("topups.settlement_row_failed", day=day.isoformat(), **safe_error_fields(exc))
    return complete


async def settle_accounts(engine: AsyncEngine, telebirr: TelebirrPort) -> bool:
    """One run. True when every day's report was read and matched."""
    async with engine.connect() as conn:
        days = settlement_days(await db_now_ms(conn))
    complete = True
    for day in days:
        complete = await _read_day(engine, telebirr, day) and complete
    if complete:
        await _flag_missing(engine, datetime.combine(days[-1], time(0), ADDIS_ABABA))
    else:
        sentry_sdk.capture_message("settlement reconcile incomplete", level="error")
    return complete
