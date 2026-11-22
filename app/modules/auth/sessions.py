"""Whether sessions are still live, for connections that outlive their access token (B08: the live gateway).

A WebSocket lasts hours; its access token 15 minutes. The gateway binds each signed-in socket to its session
and asks here, at connect and then every `GATEWAY_SESSION_RECHECK_S`, whether the session is still live:
- not revoked (logout, refresh-token reuse, suspension: B04);
- within `SESSION_MAX_AGE_S` of its login, on the DB clock (the refresh rule);
- its user ACTIVE (`users.interface.active_user_ids`).
Reads only; one statement per batch. Fixed statements only (bandit B608).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.users.interface import active_user_ids

_LIVE: Final = text(
    "SELECT id, user_id FROM auth_sessions WHERE id = ANY(:ids) AND revoked_at IS NULL "
    "AND created_at + make_interval(secs => :age) > clock_timestamp()"
)


async def live_sessions(
    conn: AsyncConnection, pairs: Iterable[tuple[uuid.UUID, uuid.UUID]], *, max_age_s: int
) -> set[uuid.UUID]:
    """The session ids among `(session_id, user_id)` pairs that are still live and belong to that user."""
    wanted = set(pairs)
    if not wanted:
        return set()
    rows = (await conn.execute(_LIVE, {"ids": sorted({s for s, _ in wanted}), "age": max_age_s})).all()
    live = [(r.id, r.user_id) for r in rows if (r.id, r.user_id) in wanted]
    active = await active_user_ids(conn, [u for _, u in live])
    return {s for s, u in live if u in active}
