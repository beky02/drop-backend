"""B07 money review: `wallet.refund_spend` and `limits.give_back_counters`, called directly.

- A replayed refund (the same debit under the same key) books nothing and gives no room back twice.
- The room comes back on the Addis day and month of the charge: 23:59:59.999 on the last day of a month is
  that day and month; a millisecond later is the next day and month.
- A counter that holds less than the refund is floored at 0, with a warning (the user id and periods only).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import Santim
from app.modules.limits.interface import give_back_counters
from app.modules.wallet.interface import LedgerType, RefType, credit, get_balance, refund_spend, spend
from app.shared.db import db_now_ms, tx
from tests._db import DbUrls, insert_user
from tests._drops import cancelled_drop

pytestmark = pytest.mark.slow

FEE = 300


@pytest.fixture(autouse=True)
def _paid_flags(paid_flags_on: DbUrls) -> None:
    """ADR-009: an ENTRY_FEE_DEBIT needs the paid flags ON (its refund never does)."""


async def _counters(engine: AsyncEngine, user: uuid.UUID) -> dict[str, int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT period, spent_santim FROM spend_counters WHERE user_id = :u"), {"u": user}
        )
        return {r.period: int(r.spent_santim) for r in rows}


async def test_replayed_refund_books_nothing_and_gives_no_room_back_twice(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        user = uuid.UUID(await insert_user(conn))
        await credit(conn, user, Santim(5_000), LedgerType.TEST_CREDIT, RefType.TEST, uuid.uuid4(), "fund")
        now = await db_now_ms(conn)
        drop = await cancelled_drop(conn)  # B25d (0024): a refund is booked only for a cancelled drop
        charged = await spend(
            conn,
            user,
            Santim(FEE),
            LedgerType.ENTRY_FEE_DEBIT,
            RefType.REGISTRATION,
            drop,
            f"entry:{drop}",
            now,
        )
    charged_counters = await _counters(app_engine, user)
    assert sorted(charged_counters.values()) == [FEE, FEE]  # the day and the month
    entries = []
    for _ in range(2):  # the same refund twice (an engine retry, a second engine)
        async with tx(app_engine) as conn:
            entries.append(
                await refund_spend(
                    conn,
                    user,
                    Santim(FEE),
                    LedgerType.ENTRY_FEE_REFUND,
                    RefType.REGISTRATION,
                    drop,
                    f"refund:{charged.entry.id}",
                    reverses=charged.entry.id,
                    charged_at=now,
                )
            )
    assert [e.replayed for e in entries] == [False, True]
    assert entries[0].id == entries[1].id
    assert await _counters(app_engine, user) == dict.fromkeys(charged_counters, 0)  # given back once
    async with app_engine.connect() as conn:
        refunds = (
            await conn.execute(
                text("SELECT count(*) FROM ledger_entries WHERE user_id = :u AND type = 'ENTRY_FEE_REFUND'"),
                {"u": user},
            )
        ).scalar_one()
        assert (refunds, await get_balance(conn, user)) == (1, 5_000)


async def test_give_back_on_the_addis_day_and_month_of_the_charge(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        user = uuid.UUID(await insert_user(conn))
        for period in ("D:2026-11-30", "M:2026-11", "D:2026-12-01", "M:2026-12"):
            await conn.execute(
                text("INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :p, 500)"),
                {"u": user, "p": period},
            )
    last_ms_of_november = datetime(2026, 11, 30, 20, 59, 59, 999_000, tzinfo=UTC)  # 23:59:59.999 in Addis
    async with tx(app_engine) as conn:
        await give_back_counters(conn, user, Santim(FEE), last_ms_of_november)
    assert await _counters(app_engine, user) == {
        "D:2026-11-30": 200,
        "M:2026-11": 200,
        "D:2026-12-01": 500,
        "M:2026-12": 500,
    }
    async with tx(app_engine) as conn:  # one millisecond later: 00:00 on 1 December in Addis
        await give_back_counters(conn, user, Santim(FEE), last_ms_of_november + timedelta(milliseconds=1))
    assert await _counters(app_engine, user) == {
        "D:2026-11-30": 200,
        "M:2026-11": 200,
        "D:2026-12-01": 200,
        "M:2026-12": 200,
    }
    with structlog.testing.capture_logs() as logs:  # more than is left: floored at 0, and said so
        async with tx(app_engine) as conn:
            await give_back_counters(conn, user, Santim(FEE), last_ms_of_november)
    assert (await _counters(app_engine, user))["D:2026-11-30"] == 0
    (warning,) = [e for e in logs if e["event"] == "limits.give_back_clipped"]
    assert warning["periods"] == ["D:2026-11-30", "M:2026-11"]
    assert warning["user_id"] == str(user)
