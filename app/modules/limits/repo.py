"""SQL for user_limits and spend_counters."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def read_limits(
    conn: AsyncConnection, user_id: uuid.UUID
) -> tuple[int, int, int | None, int | None, datetime | None] | None:
    row = (
        await conn.execute(
            text(
                "SELECT daily_limit_santim, monthly_limit_santim, pending_daily_limit_santim, "
                "pending_monthly_limit_santim, pending_effective_at FROM user_limits WHERE user_id = :u"
            ),
            {"u": user_id},
        )
    ).first()
    if row is None:
        return None
    daily, monthly, p_daily, p_monthly, effective = row
    return (
        int(daily),
        int(monthly),
        None if p_daily is None else int(p_daily),
        None if p_monthly is None else int(p_monthly),
        effective,
    )


async def lock_counters(conn: AsyncConnection, user_id: uuid.UUID, day: str, month: str) -> dict[str, int]:
    """Create the day and month rows if missing, then lock both (`ORDER BY period`: D:… before M:…)."""
    await conn.execute(
        text(
            "INSERT INTO spend_counters (user_id, period) VALUES (:u, :d), (:u, :m) "
            "ON CONFLICT (user_id, period) DO NOTHING"
        ),
        {"u": user_id, "d": day, "m": month},
    )
    rows = await conn.execute(
        text(
            "SELECT period, spent_santim FROM spend_counters WHERE user_id = :u AND period IN (:d, :m) "
            "ORDER BY period FOR UPDATE"
        ),
        {"u": user_id, "d": day, "m": month},
    )
    return {str(p): int(s) for p, s in rows}


async def add_spent(conn: AsyncConnection, user_id: uuid.UUID, day: str, month: str, amount: int) -> None:
    await conn.execute(
        text(
            "UPDATE spend_counters SET spent_santim = spent_santim + :a "
            "WHERE user_id = :u AND period IN (:d, :m)"
        ),
        {"a": amount, "u": user_id, "d": day, "m": month},
    )
