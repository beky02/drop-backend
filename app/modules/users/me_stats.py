"""B22e: `Me.stats` and `Me.onboarding.dropJoined` (contract 0.13.29; plan P6–P9).

One read-only statement in `/me`'s REPEATABLE READ snapshot: no lock, no write, no clock read of its own (the
month's bounds come from the snapshot's `db_now_ms`, rule 2).

- **`dropsJoined`**: the caller's registrations, ACTIVE or REFUNDED (a refunded one: you joined and the drop
  was cancelled or postponed); a left one is deleted. Counted on `registrations_user_drop_idx` (0021): an
  index-only scan where the visibility map allows (every bid's UPDATE clears it for its page until vacuum).
- **`wins`**: the caller's awards, every fulfilment status (a forfeited prize included, as `GET /winners`). An
  award exists only for an AWARDED, FULFILLED or FORFEITED drop and is never deleted.
- **`monthWins`**: of those, the ones whose `closed_at` is in [start, end) of the Addis month holding `now`
  (`core.reports.addis_month_bounds_at`). Both bounds, so a row stamped after a clock step back never counts
  as this month's.
- `awards` has no index by winner (plan P5: about one row per awarded drop at launch, a page or two to scan).

The SQL reads `registrations` and `awards` read-only, as `my_drops.py` and `claims.interface.pending_claim`
read other modules' tables, so the bid path (`app/modules/registrations`) and the close (`app/modules/awards`)
stay as they are. Privacy (rule 11): only the caller's rows, and counts only.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.reports import addis_month_bounds_at

# An aggregate without GROUP BY answers one row, with zeros for a caller who has none.
_STATS: Final = text(
    "SELECT (SELECT count(*) FROM registrations WHERE user_id = :u) AS drops_joined, count(*) AS wins, "
    "count(*) FILTER (WHERE closed_at >= :start AND closed_at < :end) AS month_wins "
    "FROM awards WHERE winner_user_id = :u"
)


@dataclass(frozen=True, slots=True)
class MeStats:
    drops_joined: int
    wins: int
    month_wins: int

    @property
    def drop_joined(self) -> bool:
        """`Me.onboarding.dropJoined` (O42): the same rows as `dropsJoined` (plan P6)."""
        return self.drops_joined > 0


async def read(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> MeStats:
    """The caller's counts at `now` (the snapshot's DB clock), in the caller's snapshot."""
    start, end = addis_month_bounds_at(now)
    row = (await conn.execute(_STATS, {"u": user_id, "start": start, "end": end})).one()
    return MeStats(int(row.drops_joined), int(row.wins), int(row.month_wins))
