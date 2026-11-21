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
from app.core.lifecycle import RESTORED_TOKEN_VALIDITY_MS
from app.core.limits import addis_date
from app.modules.flags.interface import FlagKey, is_enabled
from app.modules.limits.interface import restricted_user_ids
from app.modules.users.interface import active_consented_user_ids
from app.shared.ids import uuid7

TOKEN_VALIDITY: Final = timedelta(days=30)
RESTORED_TOKEN_VALIDITY: Final = timedelta(milliseconds=RESTORED_TOKEN_VALIDITY_MS)  # TDD §5.3: 30 days
MAX_HELD: Final = 3
GRANT_BATCH: Final = 1000

# Usable = unused, not voided, not expired. Fixed statements only (bandit B608).
_COUNT_USABLE_SQL: Final = text(
    "SELECT count(*) FROM free_tokens WHERE user_id = :u "
    "AND used_at IS NULL AND voided_reason IS NULL AND expires_at > :now"
)
_COUNT_USABLE_NOW_SQL: Final = text(
    "SELECT count(*) FROM free_tokens WHERE user_id = :u "
    "AND used_at IS NULL AND voided_reason IS NULL AND expires_at > clock_timestamp()"
)
_GRANTED_ON_SQL: Final = text(
    "SELECT user_id FROM free_tokens WHERE user_id = ANY(:ids) AND grant_day = :day"
)
# B06 (TDD §5.2): take the usable token that expires first, skipping one a concurrent bid holds. The caller
# checks FREE_TOKENS_ENABLED first; the 0004 trigger refuses the FREE_TOKEN bid if it went OFF since.
_USE_ONE_SQL: Final = text(
    "UPDATE free_tokens SET used_at = :now, used_bid_id = :bid "
    "WHERE id = (SELECT id FROM free_tokens WHERE user_id = :u AND used_at IS NULL AND voided_reason IS NULL "
    "AND expires_at > :now ORDER BY expires_at, id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id"
)
# B07 (plan D5): the token given back for a FREE_TOKEN bid of a cancelled drop. One per bid (UNIQUE
# `restores_bid_id`); the 0005 trigger checks it is the bidder's token bid in a CANCELLED drop.
_RESTORE_SQL: Final = text(
    "INSERT INTO free_tokens (id, user_id, granted_at, expires_at, restores_bid_id) "
    "VALUES (:id, :u, :now, :exp, :bid) ON CONFLICT (restores_bid_id) DO NOTHING RETURNING id"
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


async def count_usable_now(conn: AsyncConnection, user_id: uuid.UUID) -> int:
    """`count_usable` on the DB clock of this statement (B06: read before the bid, for its `you` event)."""
    return int((await conn.execute(_COUNT_USABLE_NOW_SQL, {"u": user_id})).scalar_one())


async def use_one(
    conn: AsyncConnection, user_id: uuid.UUID, bid_id: uuid.UUID, now: datetime
) -> uuid.UUID | None:
    """Mark the user's usable token that expires first as used by `bid_id` (B06, inside the bid transaction,
    after the registration lock: lock order drop → registration → free token). None when there is no usable
    token (or the only one is held by a concurrent bid: `SKIP LOCKED`): the caller then pays from the balance.
    Check `FREE_TOKENS_ENABLED` (uncached) before calling. `now` = the DB clock read after the drop lock."""
    require_aware(now)
    row = (await conn.execute(_USE_ONE_SQL, {"u": user_id, "bid": bid_id, "now": now})).first()
    return None if row is None else uuid.UUID(str(row.id))


async def restore_for_bid(
    conn: AsyncConnection, user_id: uuid.UUID, bid_id: uuid.UUID, now: datetime
) -> uuid.UUID | None:
    """Give back the token a cancelled drop's FREE_TOKEN bid used (TDD §5.3, B07 plan D5): a new token,
    valid 30 days from `now` (the DB clock), with no `grant_day` (so it never blocks the daily grant). It
    ignores the 3-held cap and `FREE_TOKENS_ENABLED`: it gives back what the user had, like a refund, and
    while the flag is OFF it simply can't be used. Returns the new token id, or None if this bid's token was
    already given back."""
    require_aware(now)
    params = {"id": uuid7(), "u": user_id, "now": now, "exp": now + RESTORED_TOKEN_VALIDITY, "bid": bid_id}
    row = (await conn.execute(_RESTORE_SQL, params)).first()
    return None if row is None else uuid.UUID(str(row.id))


async def grant_daily_batch(
    conn: AsyncConnection,
    now: datetime,
    *,
    consent_version: str,
    after: uuid.UUID | None = None,
    limit: int = GRANT_BATCH,
) -> GrantBatch:
    """Grant today's token to the next `limit` eligible users after `after` (by id). `now` = DB clock (ms).

    Eligible = ACTIVE, accepted `consent_version` (the current one), not on a break or excluded, fewer than
    3 usable tokens and no grant yet for today. Returns 0 granted (and no cursor) while
    `FREE_TOKENS_ENABLED` is OFF. Callers run one batch at a time (the worker job holds an advisory lock).
    """
    require_aware(now)
    if not await is_enabled(conn, FlagKey.FREE_TOKENS_ENABLED):
        return GrantBatch(0, None)
    candidates = await active_consented_user_ids(
        conn, consent_version=consent_version, after=after, limit=limit
    )
    if not candidates:
        return GrantBatch(0, None)
    blocked = await restricted_user_ids(conn, candidates, now)
    day = addis_date(now)
    held = {
        uuid.UUID(str(u)): int(n)
        for u, n in await conn.execute(_HELD_BY_SQL, {"ids": candidates, "now": now})
    }
    granted_today = {
        uuid.UUID(str(r[0])) for r in await conn.execute(_GRANTED_ON_SQL, {"ids": candidates, "day": day})
    }
    rows = [
        {"id": uuid7(), "u": u, "at": now, "exp": now + TOKEN_VALIDITY, "day": day}
        for u in candidates
        if u not in blocked and u not in granted_today and held.get(u, 0) < MAX_HELD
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
