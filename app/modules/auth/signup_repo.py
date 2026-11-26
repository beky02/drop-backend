"""SQL for sign-up's side of `signup_tokens` (migration 0014; B16c). Only modules/auth touches the table.

verify (`otp_repo.py`) inserts a token and voids one; sign-up finds it by its HMAC, locks it, uses it once and
keeps its replay state on the row. The sweep (`otp_repo.sweep`) deletes a row once both `expires_at` and
`replay_until` have passed. Every time compared or stored is the caller's DB-clock `now`. Fixed statements
only.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

_LOCK_NOWAIT_SQL: Final = text(
    "SELECT id, phone_hash, msisdn, expires_at, used_at, voided_at, user_id, replay_key_hash, "
    "replay_body_hash, replay_until, replay_session_id FROM signup_tokens WHERE token_hash = :h "
    "FOR UPDATE NOWAIT"
)
_PEEK_SQL: Final = text(
    "SELECT id, used_at IS NULL AND voided_at IS NULL AND expires_at > clock_timestamp() AS live "
    "FROM signup_tokens WHERE token_hash = :h"
)


@dataclass(frozen=True, slots=True)
class SignupToken:
    id: uuid.UUID
    phone_hash: bytes
    msisdn: str | None = field(repr=False)  # NULL once used or voided
    expires_at: datetime
    used_at: datetime | None
    voided_at: datetime | None
    user_id: uuid.UUID | None
    replay_key_hash: bytes | None
    replay_body_hash: bytes | None
    replay_until: datetime | None
    replay_session_id: uuid.UUID | None

    def usable(self, now: datetime) -> bool:
        return self.used_at is None and self.voided_at is None and self.expires_at > now

    def replay_open(self, now: datetime) -> bool:
        return self.used_at is not None and self.replay_until is not None and self.replay_until > now


def _bytes(value: Any) -> bytes | None:
    return None if value is None else bytes(value)


def _row(r: Row[Any]) -> SignupToken:
    return SignupToken(
        id=r.id,
        phone_hash=bytes(r.phone_hash),
        msisdn=r.msisdn,
        expires_at=r.expires_at,
        used_at=r.used_at,
        voided_at=r.voided_at,
        user_id=r.user_id,
        replay_key_hash=_bytes(r.replay_key_hash),
        replay_body_hash=_bytes(r.replay_body_hash),
        replay_until=r.replay_until,
        replay_session_id=r.replay_session_id,
    )


async def lock_by_hash(conn: AsyncConnection, token_hash: bytes) -> SignupToken | None:
    """The token's row `FOR UPDATE NOWAIT`: a second sign-up with this token while one runs fails at once
    (lock_not_available, the shared handler's 503 with Retry-After)."""
    found = (await conn.execute(_LOCK_NOWAIT_SQL, {"h": token_hash})).first()
    return None if found is None else _row(found)


async def peek_live(conn: AsyncConnection, token_hash: bytes) -> uuid.UUID | None:
    """`/handles/*`: the token's id if it is live and unused on the DB clock, else None. No lock; using it
    here doesn't use it up."""
    found = (await conn.execute(_PEEK_SQL, {"h": token_hash})).first()
    return found.id if found is not None and found.live else None


async def use(
    conn: AsyncConnection,
    token_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
    now: datetime,
    key_hash: bytes,
    body_hash: bytes,
    replay_until: datetime,
    session_id: uuid.UUID,
) -> None:
    """Used once: the account it made, its number dropped (ADR-018 "As built" 4), the replay state."""
    await conn.execute(
        text(
            "UPDATE signup_tokens SET used_at = :now, user_id = :u, msisdn = NULL, replay_key_hash = :k, "
            "replay_body_hash = :b, replay_until = :until, replay_session_id = :s "
            "WHERE id = :id AND used_at IS NULL AND voided_at IS NULL"
        ),
        {
            "now": now,
            "u": user_id,
            "k": key_hash,
            "b": body_hash,
            "until": replay_until,
            "s": session_id,
            "id": token_id,
        },
    )


async def void_others(conn: AsyncConnection, token_id: uuid.UUID, phone_hash: bytes, now: datetime) -> None:
    """The number's other live tokens (a second verify minutes later leaves two) can only answer 400 once it
    holds an account: void them and drop their numbers now (security review M2). `SKIP LOCKED`: one held by
    another sign-up or a verify replay is left alone (that one fails on the number, or is voided itself), so
    this never waits on another token's row."""
    await conn.execute(
        text(
            "UPDATE signup_tokens SET voided_at = :now, msisdn = NULL WHERE id IN ("
            "SELECT id FROM signup_tokens WHERE phone_hash = :p AND id <> :id AND used_at IS NULL "
            "AND voided_at IS NULL FOR UPDATE SKIP LOCKED)"
        ),
        {"now": now, "p": phone_hash, "id": token_id},
    )


async def retarget_replay(conn: AsyncConnection, token_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """A replay minted a new session: the next replay (same window) revokes that one."""
    await conn.execute(
        text("UPDATE signup_tokens SET replay_session_id = :s WHERE id = :id"),
        {"s": session_id, "id": token_id},
    )
