"""Daily settlement reconcile (TDD §2.2 step 6, §10.2; plan D20): telebirr's report against our records.

Every mismatch becomes a finance case. The report never credits or refunds: a payment it shows that we
haven't credited makes the order due for a query, and the query settles it.

Each run reads the last three Addis days (idempotent), so one missed run loses nothing. "Missing from the
report" is judged only when every day's report was read, and only for money that moved before yesterday.
"""

from __future__ import annotations

from datetime import date, datetime, time

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.limits import ADDIS_ABABA
from app.core.payments import settlement_days
from app.modules.topups import evidence, repo
from app.modules.topups.cases import CaseKind, Cases
from app.shared.db import db_now_ms, tx
from app.shared.errors import safe_error_fields
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import SettlementRow, TelebirrError, TelebirrPort

log = get_logger(__name__)

SWEEP_LIMIT = 500


async def _match_payment(conn: AsyncConnection, row: SettlementRow, now: datetime, cases: Cases) -> None:
    order = await repo.find_and_lock_order(conn, row.subject_id)
    if order is None:
        kind = CaseKind.SETTLEMENT_UNKNOWN
    elif int(order.amount_santim) != row.amount_santim:
        kind = CaseKind.SETTLEMENT_AMOUNT_MISMATCH
    elif order.status != "PAID":
        kind = CaseKind.SETTLEMENT_NOT_CREDITED
        await repo.check_now(conn, order.id, now)
    else:
        return
    await cases.open(
        conn,
        kind,
        row.subject_id,
        user_id=None if order is None else order.user_id,
        amount_santim=row.amount_santim,
    )


async def _match_refund(conn: AsyncConnection, row: SettlementRow, cases: Cases) -> None:
    refund = await repo.refund(conn, row.subject_id)
    if refund is None:
        kind = CaseKind.SETTLEMENT_UNKNOWN
    elif int(refund.amount_santim) != row.amount_santim:
        kind = CaseKind.SETTLEMENT_AMOUNT_MISMATCH
    elif refund.status != "SUCCEEDED":
        kind = CaseKind.SETTLEMENT_REFUND_STATE
    else:
        return
    await cases.open(
        conn,
        kind,
        row.subject_id,
        user_id=None if refund is None else refund.user_id,
        amount_santim=row.amount_santim,
    )


async def _match(engine: AsyncEngine, day: date, row: SettlementRow) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        if row.kind == "PAYMENT":
            await _match_payment(conn, row, await db_now_ms(conn), cases)
        else:
            await _match_refund(conn, row, cases)
        await repo.insert_settlement_item(
            conn,
            item_id=uuid7(),
            kind=row.kind,
            subject_id=row.subject_id,
            amount=row.amount_santim,
            trade_no=row.trade_no,
            settled_on=day,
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


async def settle_accounts(engine: AsyncEngine, telebirr: TelebirrPort) -> bool:
    """One run. True when every day's report was read and matched."""
    async with engine.connect() as conn:
        days = settlement_days(await db_now_ms(conn))
    complete = True
    for day in days:
        try:
            report = await telebirr.fetch_settlement(day)
            await evidence.store_answer(engine, evidence.SETTLEMENT, report.evidence, None)
            for row in report.rows:
                await _match(engine, day, row)
        except TelebirrError as exc:
            complete = False
            log.error("topups.settlement_unavailable", day=day.isoformat(), error=type(exc).__name__)
        except Exception as exc:  # a bad day never hides the others
            complete = False
            log.error("topups.settlement_failed", day=day.isoformat(), **safe_error_fields(exc))
    if complete:
        await _flag_missing(engine, datetime.combine(days[-1], time(0), ADDIS_ABABA))
    else:
        sentry_sdk.capture_message("settlement reconcile incomplete", level="error")
    return complete
