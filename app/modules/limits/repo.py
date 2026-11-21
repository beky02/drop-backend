"""SQL for user_limits and spend_counters."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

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


async def charge(
    conn: AsyncConnection, user_id: uuid.UUID, day: str, month: str, amount: int
) -> dict[str, int]:
    """B06: create-or-lock the day and month rows **and** add `amount`, in one statement (the day row before
    the month row, in VALUES order). Returns the counters after the charge. The caller checks the limits on
    the values before it and, on a breach, gives the charge back (`uncharge`) before raising."""
    rows = await conn.execute(
        text(
            "INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :d, :a), (:u, :m, :a) "
            "ON CONFLICT (user_id, period) DO UPDATE SET spent_santim = spend_counters.spent_santim + :a "
            "RETURNING period, spent_santim"
        ),
        {"u": user_id, "d": day, "m": month, "a": amount},
    )
    return {str(p): int(s) for p, s in rows}


async def uncharge(conn: AsyncConnection, user_id: uuid.UUID, day: str, month: str, amount: int) -> None:
    """Give back a charge `charge` just made in this transaction (the limits refused it), under the same row
    locks. Rows it created stay, at 0."""
    await conn.execute(
        text(
            "UPDATE spend_counters SET spent_santim = spent_santim - :a "
            "WHERE user_id = :u AND period IN (:d, :m)"
        ),
        {"a": amount, "u": user_id, "d": day, "m": month},
    )


async def give_back(
    conn: AsyncConnection, user_id: uuid.UUID, day: str, month: str, amount: int
) -> list[tuple[str, int]]:
    """B07 plan D4: a refund takes its charge back off the day and month it was charged to (the caller holds
    the user's wallet lock, so nothing else changes these rows). Floored at 0: a refund never fails on
    bookkeeping. Returns each row found with its value before, so the caller can tell a clipped give-back."""
    rows = await conn.execute(
        text(
            "WITH old AS (SELECT period, spent_santim FROM spend_counters "
            "WHERE user_id = :u AND period IN (:d, :m)) "
            "UPDATE spend_counters s SET spent_santim = greatest(s.spent_santim - :a, 0) FROM old "
            "WHERE s.user_id = :u AND s.period = old.period RETURNING s.period, old.spent_santim AS before"
        ),
        {"a": amount, "u": user_id, "d": day, "m": month},
    )
    return [(str(r.period), int(r.before)) for r in rows]


async def read_for_bid(conn: AsyncConnection, user_id: uuid.UUID) -> Any:
    """B06: every `user_limits` column the bid path needs (limits and restrictions), in one read, no lock."""
    return (
        await conn.execute(
            text(
                "SELECT daily_limit_santim, monthly_limit_santim, pending_daily_limit_santim, "
                "pending_monthly_limit_santim, pending_effective_at, break_until, excluded_until "
                "FROM user_limits WHERE user_id = :u"
            ),
            {"u": user_id},
        )
    ).first()


async def lock_user_limits(conn: AsyncConnection, user_id: uuid.UUID) -> Any:
    """Create the user's `user_limits` row (defaults) if missing, then `SELECT … FOR UPDATE` it.

    The only row lock B04's limit / break writers take (plan D9), so they can't deadlock with join/bid.
    """
    await conn.execute(
        text("INSERT INTO user_limits (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING"), {"u": user_id}
    )
    return (
        await conn.execute(
            text(
                "SELECT daily_limit_santim, monthly_limit_santim, pending_daily_limit_santim, "
                "pending_monthly_limit_santim, pending_effective_at, break_until, excluded_until "
                "FROM user_limits WHERE user_id = :u FOR UPDATE"
            ),
            {"u": user_id},
        )
    ).one()


async def write_limits(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    *,
    daily: int,
    monthly: int,
    pending_daily: int | None,
    pending_monthly: int | None,
    pending_effective_at: datetime | None,
) -> None:
    await conn.execute(
        text(
            "UPDATE user_limits SET daily_limit_santim = :d, monthly_limit_santim = :m, "
            "pending_daily_limit_santim = :pd, pending_monthly_limit_santim = :pm, "
            "pending_effective_at = :at "
            "WHERE user_id = :u"
        ),
        {
            "d": daily,
            "m": monthly,
            "pd": pending_daily,
            "pm": pending_monthly,
            "at": pending_effective_at,
            "u": user_id,
        },
    )


async def write_break(conn: AsyncConnection, user_id: uuid.UUID, break_until: datetime) -> None:
    await conn.execute(
        text("UPDATE user_limits SET break_until = :b WHERE user_id = :u"), {"b": break_until, "u": user_id}
    )


async def read_restrictions(
    conn: AsyncConnection, user_id: uuid.UUID
) -> tuple[datetime | None, datetime | None]:
    row = (
        await conn.execute(
            text("SELECT break_until, excluded_until FROM user_limits WHERE user_id = :u"), {"u": user_id}
        )
    ).first()
    return (None, None) if row is None else (row.break_until, row.excluded_until)


async def read_counters(conn: AsyncConnection, user_id: uuid.UUID, day: str, month: str) -> dict[str, int]:
    rows = await conn.execute(
        text("SELECT period, spent_santim FROM spend_counters WHERE user_id = :u AND period IN (:d, :m)"),
        {"u": user_id, "d": day, "m": month},
    )
    return {str(p): int(s) for p, s in rows}


async def restricted_among(conn: AsyncConnection, user_ids: list[uuid.UUID], now: datetime) -> set[uuid.UUID]:
    rows = await conn.execute(
        text(
            "SELECT user_id FROM user_limits WHERE user_id = ANY(:ids) "
            "AND (break_until > :now OR excluded_until > :now)"
        ),
        {"ids": user_ids, "now": now},
    )
    return {uuid.UUID(str(r[0])) for r in rows}
