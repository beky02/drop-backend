"""SQL for `otp_numbers`, `otp_sends` and `signup_tokens` (migration 0014). Only modules/auth touches them.

Lock order (concurrency review M2): the number's `otp_numbers` row first, then the first session or the
sign-up token, then `users` (a read, and the new session's foreign-key KEY SHARE), then the new
`auth_sessions` and `refresh_tokens` (`otp.py`). A verify takes the number's row `FOR UPDATE NOWAIT`: a
second check of the same number while one runs answers 503 at once (lock_not_available, the shared
handler's 503 with Retry-After), so parallel guesses can't each see the same count. Every time compared or
stored is the caller's DB-clock `now`. Fixed statements only.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

_LOCK_SQL: Final = text(
    "SELECT phone_hash, code_hash, code_expires_at, code_used_at, resend_at, wrong_tries, locked_until, "
    "replay_key_hash, replay_body_hash, replay_until, replay_session_id, replay_signup_token_id "
    "FROM otp_numbers WHERE phone_hash = :p FOR UPDATE"
)
_LOCK_NOWAIT_SQL: Final = text(
    "SELECT phone_hash, code_hash, code_expires_at, code_used_at, resend_at, wrong_tries, locked_until, "
    "replay_key_hash, replay_body_hash, replay_until, replay_session_id, replay_signup_token_id "
    "FROM otp_numbers WHERE phone_hash = :p FOR UPDATE NOWAIT"
)


@dataclass(frozen=True, slots=True)
class NumberRow:
    phone_hash: bytes
    code_hash: bytes | None
    code_expires_at: datetime | None
    code_used_at: datetime | None
    resend_at: datetime | None
    wrong_tries: int
    locked_until: datetime | None
    replay_key_hash: bytes | None
    replay_body_hash: bytes | None
    replay_until: datetime | None
    replay_session_id: uuid.UUID | None
    replay_signup_token_id: uuid.UUID | None

    def live_code(self, now: datetime) -> bool:
        return (
            self.code_hash is not None
            and self.code_used_at is None
            and self.code_expires_at is not None
            and self.code_expires_at > now
        )

    def locked(self, now: datetime) -> bool:
        return self.locked_until is not None and self.locked_until > now

    def replay_open(self, now: datetime) -> bool:
        return self.replay_until is not None and self.replay_until > now


def _row(r: Row[Any]) -> NumberRow:
    return NumberRow(
        phone_hash=bytes(r.phone_hash),
        code_hash=None if r.code_hash is None else bytes(r.code_hash),
        code_expires_at=r.code_expires_at,
        code_used_at=r.code_used_at,
        resend_at=r.resend_at,
        wrong_tries=int(r.wrong_tries),
        locked_until=r.locked_until,
        replay_key_hash=None if r.replay_key_hash is None else bytes(r.replay_key_hash),
        replay_body_hash=None if r.replay_body_hash is None else bytes(r.replay_body_hash),
        replay_until=r.replay_until,
        replay_session_id=r.replay_session_id,
        replay_signup_token_id=r.replay_signup_token_id,
    )


async def lock_number(conn: AsyncConnection, phone_hash: bytes, *, nowait: bool = False) -> NumberRow | None:
    sql = _LOCK_NOWAIT_SQL if nowait else _LOCK_SQL
    found = (await conn.execute(sql, {"p": phone_hash})).first()
    return None if found is None else _row(found)


async def lock_or_create_number(conn: AsyncConnection, phone_hash: bytes) -> NumberRow:
    """The number's row, created if missing, locked. A row the sweep deletes between the insert (a conflict:
    it existed) and the lock is created again, so a request never fails on that race."""
    for _ in range(3):
        await conn.execute(
            text("INSERT INTO otp_numbers (phone_hash) VALUES (:p) ON CONFLICT (phone_hash) DO NOTHING"),
            {"p": phone_hash},
        )
        row = await lock_number(conn, phone_hash)
        if row is not None:
            return row
    raise RuntimeError("otp_numbers row vanished three times")  # pragma: no cover - the sweep: once a minute


async def set_code(
    conn: AsyncConnection,
    phone_hash: bytes,
    *,
    code_hash: bytes,
    expires_at: datetime,
    resend_at: datetime,
    now: datetime,
) -> None:
    """A new code: it voids the last one and that one's replay state (wrong tries carry over, O10)."""
    await conn.execute(
        text(
            "UPDATE otp_numbers SET code_hash = :c, code_expires_at = :e, code_used_at = NULL, "
            "resend_at = :r, replay_key_hash = NULL, replay_body_hash = NULL, replay_until = NULL, "
            "replay_session_id = NULL, replay_signup_token_id = NULL, updated_at = :now WHERE phone_hash = :p"
        ),
        {"c": code_hash, "e": expires_at, "r": resend_at, "now": now, "p": phone_hash},
    )


async def free_resend(conn: AsyncConnection, phone_hash: bytes, code_hash: bytes, now: datetime) -> None:
    """The SMS couldn't be handed over: a new code may be asked at once (if this code is still live)."""
    await conn.execute(
        text(
            "UPDATE otp_numbers SET resend_at = :now, updated_at = :now "
            "WHERE phone_hash = :p AND code_hash = :c AND resend_at > :now"
        ),
        {"now": now, "p": phone_hash, "c": code_hash},
    )


async def void_code(conn: AsyncConnection, phone_hash: bytes, code_hash: bytes, now: datetime) -> None:
    """The SMS surely wasn't sent: the code is void (nothing undeliverable stays live to guess) and a new one
    may be asked at once (only if this code is still the live one)."""
    await conn.execute(
        text(
            "UPDATE otp_numbers SET code_hash = NULL, code_expires_at = NULL, code_used_at = NULL, "
            "resend_at = :now, updated_at = :now WHERE phone_hash = :p AND code_hash = :c"
        ),
        {"now": now, "p": phone_hash, "c": code_hash},
    )


async def record_wrong_try(
    conn: AsyncConnection, phone_hash: bytes, *, tries: int, locked_until: datetime | None, now: datetime
) -> None:
    """The new count; a lock voids the live code (a new one is needed after it)."""
    if locked_until is None:
        await conn.execute(
            text("UPDATE otp_numbers SET wrong_tries = :t, updated_at = :now WHERE phone_hash = :p"),
            {"t": tries, "now": now, "p": phone_hash},
        )
        return
    await conn.execute(
        text(
            "UPDATE otp_numbers SET wrong_tries = :t, locked_until = :l, code_hash = NULL, "
            "code_expires_at = NULL, code_used_at = NULL, replay_key_hash = NULL, replay_body_hash = NULL, "
            "replay_until = NULL, replay_session_id = NULL, replay_signup_token_id = NULL, updated_at = :now "
            "WHERE phone_hash = :p"
        ),
        {"t": tries, "l": locked_until, "now": now, "p": phone_hash},
    )


async def use_code(
    conn: AsyncConnection,
    phone_hash: bytes,
    *,
    now: datetime,
    replay_key_hash: bytes | None = None,
    replay_body_hash: bytes | None = None,
    replay_until: datetime | None = None,
    session_id: uuid.UUID | None = None,
    signup_token_id: uuid.UUID | None = None,
) -> None:
    """A right code: used once, the tries reset, and (it signed in or issued a token) its replay state."""
    await conn.execute(
        text(
            "UPDATE otp_numbers SET code_used_at = :now, wrong_tries = 0, replay_key_hash = :k, "
            "replay_body_hash = :b, replay_until = :u, replay_session_id = :s, replay_signup_token_id = :t, "
            "updated_at = :now WHERE phone_hash = :p"
        ),
        {
            "now": now,
            "k": replay_key_hash,
            "b": replay_body_hash,
            "u": replay_until,
            "s": session_id,
            "t": signup_token_id,
            "p": phone_hash,
        },
    )


async def retarget_replay(
    conn: AsyncConnection,
    phone_hash: bytes,
    *,
    now: datetime,
    session_id: uuid.UUID | None = None,
    signup_token_id: uuid.UUID | None = None,
) -> None:
    """A replay minted a new session or token: the next replay (same window) revokes or voids that one."""
    await conn.execute(
        text(
            "UPDATE otp_numbers SET replay_session_id = :s, replay_signup_token_id = :t, updated_at = :now "
            "WHERE phone_hash = :p"
        ),
        {"s": session_id, "t": signup_token_id, "now": now, "p": phone_hash},
    )


# ---------------------------------------------------------------- sends (the caps)
async def sends_since(
    conn: AsyncConnection, phone_hash: bytes, since: datetime
) -> list[tuple[datetime, bytes]]:
    rows = await conn.execute(
        text("SELECT sent_at, net_hash FROM otp_sends WHERE phone_hash = :p AND sent_at > :since"),
        {"p": phone_hash, "since": since},
    )
    return [(r.sent_at, bytes(r.net_hash)) for r in rows]


async def insert_send(
    conn: AsyncConnection, send_id: uuid.UUID, phone_hash: bytes, net_hash: bytes, now: datetime
) -> None:
    await conn.execute(
        text("INSERT INTO otp_sends (id, phone_hash, net_hash, sent_at) VALUES (:id, :p, :n, :now)"),
        {"id": send_id, "p": phone_hash, "n": net_hash, "now": now},
    )


async def delete_send(conn: AsyncConnection, send_id: uuid.UUID) -> None:
    await conn.execute(text("DELETE FROM otp_sends WHERE id = :id"), {"id": send_id})


# ---------------------------------------------------------------- sign-up tokens
@dataclass(frozen=True, slots=True)
class SignupTokenRow:
    id: uuid.UUID
    expires_at: datetime
    used_at: datetime | None
    voided_at: datetime | None

    def usable(self, now: datetime) -> bool:
        return self.used_at is None and self.voided_at is None and self.expires_at > now


async def insert_signup_token(
    conn: AsyncConnection,
    *,
    token_id: uuid.UUID,
    token_hash: bytes,
    phone_hash: bytes,
    msisdn: str,
    now: datetime,
    expires_at: datetime,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO signup_tokens (id, token_hash, phone_hash, msisdn, created_at, expires_at) "
            "VALUES (:id, :h, :p, :m, :now, :e)"
        ),
        {"id": token_id, "h": token_hash, "p": phone_hash, "m": msisdn, "now": now, "e": expires_at},
    )


async def lock_signup_token(conn: AsyncConnection, token_id: uuid.UUID) -> SignupTokenRow | None:
    found = (
        await conn.execute(
            text("SELECT id, expires_at, used_at, voided_at FROM signup_tokens WHERE id = :id FOR UPDATE"),
            {"id": token_id},
        )
    ).first()
    return (
        None if found is None else SignupTokenRow(found.id, found.expires_at, found.used_at, found.voided_at)
    )


async def void_signup_token(conn: AsyncConnection, token_id: uuid.UUID, now: datetime) -> None:
    await conn.execute(
        text(
            "UPDATE signup_tokens SET voided_at = :now, msisdn = NULL "
            "WHERE id = :id AND used_at IS NULL AND voided_at IS NULL"
        ),
        {"now": now, "id": token_id},
    )


# ---------------------------------------------------------------- the sweep (ADR-018 D5: deleted at expiry)
SEND_WINDOW: Final = timedelta(hours=24)
IDLE_TRIES_KEPT: Final = timedelta(hours=24)  # wrong tries in a row are forgotten a day after the last one


@dataclass(frozen=True, slots=True)
class Swept:
    replays: int
    codes: int
    numbers: int
    sends: int
    signup_tokens: int

    @property
    def total(self) -> int:
        return self.replays + self.codes + self.numbers + self.sends + self.signup_tokens


async def sweep(conn: AsyncConnection, now: datetime) -> Swept:
    replays = await conn.execute(
        text(
            "UPDATE otp_numbers SET replay_key_hash = NULL, replay_body_hash = NULL, replay_until = NULL, "
            "replay_session_id = NULL, replay_signup_token_id = NULL WHERE replay_until <= :now"
        ),
        {"now": now},
    )
    codes = await conn.execute(
        text(
            # updated_at untouched: it says when the number last asked or checked (wrong tries are kept a day)
            "UPDATE otp_numbers SET code_hash = NULL, code_expires_at = NULL, code_used_at = NULL "
            "WHERE code_expires_at <= :now"
        ),
        {"now": now},
    )
    numbers = await conn.execute(
        text(
            "DELETE FROM otp_numbers WHERE code_hash IS NULL AND replay_until IS NULL "
            "AND (locked_until IS NULL OR locked_until <= :now) "
            "AND (wrong_tries = 0 OR updated_at <= :idle)"
        ),
        {"now": now, "idle": now - IDLE_TRIES_KEPT},
    )
    sends = await conn.execute(
        text("DELETE FROM otp_sends WHERE sent_at <= :since"), {"since": now - SEND_WINDOW}
    )
    tokens = await conn.execute(
        text(
            "DELETE FROM signup_tokens WHERE expires_at <= :now "
            "AND (replay_until IS NULL OR replay_until <= :now)"
        ),
        {"now": now},
    )
    return Swept(replays.rowcount, codes.rowcount, numbers.rowcount, sends.rowcount, tokens.rowcount)
