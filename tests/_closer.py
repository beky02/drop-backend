"""The B07 stub closer for B06's race tests: the close transaction of TDD §5.3, nothing else.

    BEGIN; SELECT … FROM drops WHERE id = $d FOR UPDATE;
    IF status = 'LIVE' AND clock_timestamp() >= deadline_at THEN status → CLOSED, closed_at = deadline_at
    ELSE (a bid moved the deadline) → reschedule to the new deadline_at
    COMMIT;

B07 replaces this with the engine's closer (awards, NO_WINNER, outbox events) and reruns
`tests/concurrency/test_bid_vs_closer.py` against it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.shared.db import tx


@dataclass(frozen=True)
class CloseResult:
    closed: bool
    deadline_at: datetime  # the deadline the closer saw under the lock
    decided_at: datetime  # the DB clock when it decided


async def close_if_due_in(conn: AsyncConnection, drop_id: uuid.UUID) -> CloseResult:
    row = (
        await conn.execute(
            text("SELECT status, deadline_at FROM drops WHERE id = :d FOR UPDATE"), {"d": drop_id}
        )
    ).one()
    now = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()  # after the lock (ADR-002)
    if row.status == "LIVE" and now >= row.deadline_at:
        await conn.execute(
            text(
                "UPDATE drops SET status = 'CLOSED', closed_at = deadline_at, version = version + 1 "
                "WHERE id = :d"
            ),
            {"d": drop_id},
        )
        return CloseResult(True, row.deadline_at, now)
    return CloseResult(False, row.deadline_at, now)


async def close_if_due(engine: AsyncEngine, drop_id: uuid.UUID) -> CloseResult:
    async with tx(engine) as conn:
        return await close_if_due_in(conn, drop_id)
