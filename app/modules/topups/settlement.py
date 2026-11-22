"""Daily settlement reconcile (TDD §2.2 step 6, §10.2; plan D20; review X3): telebirr's report against our
records.

Every mismatch becomes a finance case, and so does one payment or refund that moved more than once. The
report never credits, refunds or finishes anything: a payment it shows that we haven't credited makes the
order due for a query, and the query settles it. A refund it shows is telebirr's word of success, so that
refund can never be reversed any more (`refunds.report_paid`).

Each run reads the last three Addis days (idempotent), so one missed run loses nothing. One bad row never
hides the others. "Missing from the report" is judged only when every day's report was read and matched, and
only for money that moved before yesterday.
"""

from __future__ import annotations

import uuid
from collections import Counter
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
from app.modules.topups.refunds import report_paid
from app.modules.topups.retry import retry_busy
from app.shared.db import db_now_ms, tx
from app.shared.errors import safe_error_fields
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import SettlementRow, TelebirrError, TelebirrPort

log = get_logger(__name__)

SWEEP_LIMIT = 500


def _other_trade(ours: str | None, theirs: str | None) -> bool:
    return ours is not None and theirs is not None and ours != theirs


async def _match_payment(
    conn: AsyncConnection, row: SettlementRow, cases: Cases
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


async def _match_refund(
    conn: AsyncConnection, row: SettlementRow, event_id: uuid.UUID, cases: Cases
) -> tuple[CaseKind | None, Row[Any] | None]:
    found = await repo.refund(conn, row.subject_id)
    if found is None:
        return CaseKind.SETTLEMENT_UNKNOWN, None
    refund = await report_paid(conn, found, event_id, cases)  # under the locks, whatever else is wrong
    if int(refund.amount_santim) != row.amount_santim:
        return CaseKind.SETTLEMENT_AMOUNT_MISMATCH, refund
    if refund.status != "SUCCEEDED":
        return CaseKind.SETTLEMENT_REFUND_STATE, refund
    if _other_trade(refund.telebirr_refund_no, row.trade_no):
        return CaseKind.SETTLEMENT_TRADE_NO_MISMATCH, refund
    return None, refund


async def _match(
    engine: AsyncEngine, day: date, row: SettlementRow, event_id: uuid.UUID, *, repeated: bool
) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        if row.kind == "PAYMENT":
            kind, ours = await _match_payment(conn, row, cases)
        else:
            kind, ours = await _match_refund(conn, row, event_id, cases)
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
                user_id=None if ours is None else ours.user_id,
                amount_santim=row.amount_santim,
            )
    cases.alert()


async def _flag_missing(engine: AsyncEngine, before: datetime) -> None:
    kind = CaseKind.SETTLEMENT_MISSING
    for unsettled in (repo.payments_unsettled, repo.refunds_unsettled):
        while True:
            cases = Cases()
            async with tx(engine) as conn:
                rows = await unsettled(conn, before, kind.value, SWEEP_LIMIT)
                for row in rows:
                    await cases.open(
                        conn, kind, row.id, user_id=row.user_id, amount_santim=int(row.amount_santim)
                    )
            cases.alert()
            if len(rows) < SWEEP_LIMIT:
                break


async def _read_day(engine: AsyncEngine, telebirr: TelebirrPort, day: date) -> bool:
    """False if any of it couldn't be read or matched."""
    try:
        report = await telebirr.fetch_settlement(day)
        event_id = await evidence.store_answer(engine, evidence.SETTLEMENT, report.evidence, None)
    except TelebirrError as exc:
        log.error("topups.settlement_unavailable", day=day.isoformat(), error=type(exc).__name__)
        return False
    except Exception as exc:  # a bad day never hides the others
        log.error("topups.settlement_failed", day=day.isoformat(), **safe_error_fields(exc))
        return False
    times = Counter((row.kind, row.subject_id) for row in report.rows)
    complete = True
    for row in report.rows:
        repeated = times[(row.kind, row.subject_id)] > 1
        try:
            await retry_busy(partial(_match, engine, day, row, event_id, repeated=repeated))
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
