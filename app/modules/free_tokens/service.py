"""Free bid tokens (PRD §7.3, plan D8): 1 per Addis day, at most 3 held, valid 30 days, behind
`FREE_TOKENS_ENABLED` (app-enforced: tokens are not money, so no DB trigger — ADR-009 consequences).

Eligible: `ACTIVE`, consented, and not on a break or excluded (no incentives during a break, PRD §7.2).
The worker runs `grant_daily` hourly; `free_tokens (user_id, grant_day)` is unique, so a re-run, a second
worker or a catch-up after downtime never grants twice. Usable = unused, not voided, not expired.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import require_aware
from app.core.limits import addis_date
from app.modules.flags.interface import FlagKey, is_enabled
from app.modules.limits.interface import restricted_user_ids
from app.modules.users.interface import active_consented_user_ids
from app.shared.ids import uuid7

TOKEN_VALIDITY: Final = timedelta(days=30)
MAX_HELD: Final = 3
GRANT_BATCH: Final = 1000

# Usable = unused, not voided, not expired. Fixed statements only (bandit B608).
_COUNT_USABLE_SQL: Final = text(
    "SELECT count(*) FROM free_tokens WHERE user_id = :u "
    "AND used_at IS NULL AND voided_reason IS NULL AND expires_at > :now"
)
_HELD_BY_SQL: Final = text(
    "SELECT user_id, count(*) FROM free_tokens WHERE user_id = ANY(:ids) "
    "AND used_at IS NULL AND voided_reason IS NULL AND expires_at > :now GROUP BY user_id"
)


@dataclass(frozen=True, slots=True)
class GrantBatch:
    granted: int
    last_user_id: uuid.UUID | None  # keyset cursor; None when there are no more users


async def count_usable(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> int:
    require_aware(now)
    value = (await conn.execute(_COUNT_USABLE_SQL, {"u": user_id, "now": now})).scalar_one()
    return int(value)


async def grant_daily_batch(
    conn: AsyncConnection, now: datetime, *, after: uuid.UUID | None = None, limit: int = GRANT_BATCH
) -> GrantBatch:
    """Grant today's token to the next `limit` eligible users after `after` (by id). `now` = DB clock (ms).

    Returns 0 granted (and no cursor) while `FREE_TOKENS_ENABLED` is OFF.
    """
    require_aware(now)
    if not await is_enabled(conn, FlagKey.FREE_TOKENS_ENABLED):
        return GrantBatch(0, None)
    candidates = await active_consented_user_ids(conn, after=after, limit=limit)
    if not candidates:
        return GrantBatch(0, None)
    blocked = await restricted_user_ids(conn, candidates, now)
    day = addis_date(now)
    held = {
        uuid.UUID(str(u)): int(n)
        for u, n in await conn.execute(_HELD_BY_SQL, {"ids": candidates, "now": now})
    }
    rows = [
        {"id": uuid7(), "u": u, "at": now, "exp": now + TOKEN_VALIDITY, "day": day}
        for u in candidates
        if u not in blocked and held.get(u, 0) < MAX_HELD
    ]
    granted = 0
    for row in rows:  # one statement per row keeps ON CONFLICT accounting exact; ≤ 1000 per batch
        result = await conn.execute(
            text(
                "INSERT INTO free_tokens (id, user_id, granted_at, expires_at, grant_day) "
                "VALUES (:id, :u, :at, :exp, :day) "
                "ON CONFLICT (user_id, grant_day) WHERE grant_day IS NOT NULL DO NOTHING"
            ),
            row,
        )
        granted += result.rowcount
    return GrantBatch(granted, candidates[-1])
