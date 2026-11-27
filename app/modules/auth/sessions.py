"""Whether sessions are still live, for connections that outlive their access token (B08: the live gateway),
and support's revoke of every session of a user (B16d).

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

from app.modules.auth import repo
from app.modules.users.interface import active_user_ids
from app.shared.db import db_now_ms

ADMIN: Final = "ADMIN"  # 0002's revoke_reason for support's revoke (B16d)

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


async def revoke_user_sessions(conn: AsyncConnection, user_id: uuid.UUID) -> int:
    """B16d (`POST /admin/users/{userId}/sessions/revoke`): end every session of `user_id` not ended yet
    (`ADMIN`), in the caller's transaction; returns how many (an expired session not revoked yet counts too:
    it was dead already). The caller holds the user's row `FOR NO KEY UPDATE` first
    (`users.interface.lock_account`). Then the user's sessions `FOR NO KEY UPDATE` (a refresh, logout or
    replay holding one finishes first), `now` from the DB clock after those locks (so `revoked_at` is never
    before a rotation they made), and the UPDATE in a statement of its own, whose fresh snapshot also takes a
    session committed while the lock waited. Each session's refresh tokens die with it (a refresh checks
    `revoked_at` under the session lock); access tokens fail at the next request (`deps.current_user`),
    sockets at the gateway's next check (`live_sessions`). A session committed after the UPDATE's snapshot (a
    sign-in that completes while the revoke finishes, or after it) is not ended: support revokes again."""
    await repo.lock_user_sessions(conn, user_id)
    now = await db_now_ms(conn)
    return await repo.revoke_user_sessions(conn, user_id, ADMIN, now)
