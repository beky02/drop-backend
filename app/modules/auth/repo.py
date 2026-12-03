"""SQL for `auth_sessions` and `refresh_tokens` (migration 0002). Only modules/auth touches them.

Lock order for a refresh: the session row first, then the token row (`lock_session` → `lock_token`), so
two refreshes in one family serialise on the session and can't deadlock. Both use `FOR NO KEY UPDATE`, which
doesn't block other transactions' foreign-key checks on these rows. B16g: a used token's refresh or logout
then locks its retry candidates (`lock_retry_candidates`, id order), still under the session row.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True, slots=True)
class SessionRow:
    id: uuid.UUID
    user_id: uuid.UUID
    created_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True, slots=True)
class TokenRow:
    id: uuid.UUID
    session_id: uuid.UUID
    expires_at: datetime
    used_at: datetime | None


@dataclass(frozen=True, slots=True)
class CandidateRow:
    """B16g: a token of the session that a used token's lost-answer retry might replace (`core.refresh`)."""

    id: uuid.UUID
    issued_at: datetime
    used_at: datetime | None


async def create_session(
    conn: AsyncConnection, session_id: uuid.UUID, user_id: uuid.UUID, now: datetime
) -> None:
    await conn.execute(
        text("INSERT INTO auth_sessions (id, user_id, created_at) VALUES (:id, :u, :now)"),
        {"id": session_id, "u": user_id, "now": now},
    )


async def insert_refresh_token(
    conn: AsyncConnection,
    *,
    token_id: uuid.UUID,
    session_id: uuid.UUID,
    token_hash: bytes,
    issued_at: datetime,
    expires_at: datetime,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO refresh_tokens (id, session_id, token_hash, issued_at, expires_at) "
            "VALUES (:id, :s, :h, :i, :e)"
        ),
        {"id": token_id, "s": session_id, "h": token_hash, "i": issued_at, "e": expires_at},
    )


async def session_id_for_token(conn: AsyncConnection, token_hash: bytes) -> uuid.UUID | None:
    value = (
        await conn.execute(
            text("SELECT session_id FROM refresh_tokens WHERE token_hash = :h"), {"h": token_hash}
        )
    ).scalar_one_or_none()
    return None if value is None else uuid.UUID(str(value))


async def token_state(conn: AsyncConnection, token_hash: bytes) -> tuple[uuid.UUID, bool] | None:
    """B06: (session id, usable) of a refresh token, no lock. Usable = unused, session not revoked."""
    row = (
        await conn.execute(
            text(
                "SELECT t.session_id, t.used_at IS NULL AND s.revoked_at IS NULL AS usable "
                "FROM refresh_tokens t JOIN auth_sessions s ON s.id = t.session_id WHERE t.token_hash = :h"
            ),
            {"h": token_hash},
        )
    ).first()
    return None if row is None else (uuid.UUID(str(row.session_id)), bool(row.usable))


async def lock_session(conn: AsyncConnection, session_id: uuid.UUID) -> SessionRow:
    row = (
        await conn.execute(
            # NO KEY UPDATE: serialises refreshes of this family without blocking FK checks on the row
            text(
                "SELECT id, user_id, created_at, revoked_at FROM auth_sessions "
                "WHERE id = :id FOR NO KEY UPDATE"
            ),
            {"id": session_id},
        )
    ).one()
    return SessionRow(row.id, row.user_id, row.created_at, row.revoked_at)


async def lock_token(conn: AsyncConnection, token_hash: bytes) -> TokenRow:
    row = (
        await conn.execute(
            text(
                "SELECT id, session_id, expires_at, used_at FROM refresh_tokens "
                "WHERE token_hash = :h FOR NO KEY UPDATE"
            ),
            {"h": token_hash},
        )
    ).one()
    return TokenRow(row.id, row.session_id, row.expires_at, row.used_at)


async def mark_token_used(conn: AsyncConnection, token_id: uuid.UUID, now: datetime) -> None:
    await conn.execute(
        text("UPDATE refresh_tokens SET used_at = :now WHERE id = :id"), {"now": now, "id": token_id}
    )


# B16g: the session's other tokens that are unused, or were used at the presented token's rotation (its
# successor, a successor it already replaced: `used_at = issued_at`, or a rotation in the same millisecond).
# `core.refresh.retry_successor` decides from them. Locked, in id order, after the session and the token.
_LOCK_RETRY_CANDIDATES: Final = text(
    "SELECT id, issued_at, used_at FROM refresh_tokens "
    "WHERE session_id = :s AND id <> :p AND (used_at IS NULL OR used_at = :u) "
    "ORDER BY id FOR NO KEY UPDATE"
)
# B16g: a replaced successor is marked used at its own issue time: a second candidate if the old token
# comes again. Sent itself, it doesn't link: the retry's token is issued later, or, in the rotation's own
# millisecond, the old token (used at that time too) is a second candidate. Keep the `used_at = :u` arm.
_MARK_TOKEN_REPLACED: Final = text(
    "UPDATE refresh_tokens SET used_at = issued_at WHERE id = :id AND used_at IS NULL"
)


async def lock_retry_candidates(
    conn: AsyncConnection, session_id: uuid.UUID, token_id: uuid.UUID, rotated_at: datetime
) -> list[CandidateRow]:
    """B16g: the candidates for a used token's lost-answer retry (see `_LOCK_RETRY_CANDIDATES`)."""
    rows = await conn.execute(_LOCK_RETRY_CANDIDATES, {"s": session_id, "p": token_id, "u": rotated_at})
    return [CandidateRow(r.id, r.issued_at, r.used_at) for r in rows]


async def mark_token_replaced(conn: AsyncConnection, token_id: uuid.UUID) -> None:
    """B16g: the unused successor a lost-answer retry replaces; sent later, it is reuse."""
    result = await conn.execute(_MARK_TOKEN_REPLACED, {"id": token_id})
    if result.rowcount != 1:  # pragma: no cover - the row is locked unused by `lock_retry_candidates`
        raise RuntimeError("the replaced refresh token was not unused")


async def revoke_session(conn: AsyncConnection, session_id: uuid.UUID, reason: str, now: datetime) -> None:
    await conn.execute(
        text(
            "UPDATE auth_sessions SET revoked_at = :now, revoke_reason = :r "
            "WHERE id = :id AND revoked_at IS NULL"
        ),
        {"now": now, "r": reason, "id": session_id},
    )


# B16d: support's revoke. The lock first (in id order), so `now` is read after any refresh, logout or replay
# holding one of the rows has committed; then the UPDATE, a statement of its own with a fresh READ COMMITTED
# snapshot, which also sees a session committed while the lock waited (a replay's or a sign-in's).
_LOCK_USER_SESSIONS: Final = text(
    "SELECT id FROM auth_sessions WHERE user_id = :u AND revoked_at IS NULL ORDER BY id FOR NO KEY UPDATE"
)
_REVOKE_USER_SESSIONS: Final = text(
    "UPDATE auth_sessions SET revoked_at = :now, revoke_reason = :r WHERE user_id = :u AND revoked_at IS NULL"
)


async def lock_user_sessions(conn: AsyncConnection, user_id: uuid.UUID) -> None:
    """B16d: the user's sessions not revoked yet, `FOR NO KEY UPDATE` in id order."""
    await conn.execute(_LOCK_USER_SESSIONS, {"u": user_id})


async def revoke_user_sessions(conn: AsyncConnection, user_id: uuid.UUID, reason: str, now: datetime) -> int:
    """B16d: revoke every session of the user not revoked yet; how many."""
    result = await conn.execute(_REVOKE_USER_SESSIONS, {"u": user_id, "r": reason, "now": now})
    return int(result.rowcount)


async def session_is_live(conn: AsyncConnection, session_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    row = (
        await conn.execute(
            text("SELECT revoked_at FROM auth_sessions WHERE id = :id AND user_id = :u"),
            {"id": session_id, "u": user_id},
        )
    ).first()
    return row is not None and row.revoked_at is None
