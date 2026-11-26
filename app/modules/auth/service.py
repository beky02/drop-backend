"""Login with a telebirr auth code, and refresh-token rotation with reuse detection (TDD §2.1, §8.2).

- **Login:** the telebirr exchange runs **before** the transaction (no network inside a tx, rule 3). Then
  one tx: upsert the user (age gate, status), create a session (= refresh family) and its first token.
- **Refresh:** lock the session, then the token. A token presented a second time is **reuse**: the whole
  session is revoked, an audit row is written, the transaction **commits**, and only then is 401 raised (so
  the revocation sticks). Every access token of the session dies with it: `current_user` checks the session.
- **Logout** (B16): an unused token's session is revoked (`LOGOUT`); a used one ends its family as reuse
  detection does; an unknown or revoked one is a no-op. Same lock order as a refresh: session, then token.
- `start_session` mints a session (= refresh family) and its first token inside the caller's transaction: the
  telebirr login and the phone login (`otp.py`) both use it.
- Logs carry ids and outcome codes only (rule 11): never the auth code, tokens, MSISDN or name.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.audit.interface import write as audit_write
from app.modules.auth import repo
from app.modules.auth.tokens import JwtKeys, issue_access_token, new_refresh_token, refresh_token_hash
from app.modules.users.interface import auth_state, upsert_from_telebirr
from app.shared.config import Settings
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError, safe_error_fields
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import TelebirrAuthError, TelebirrError, TelebirrPort

log = get_logger(__name__)

REUSE_DETECTED: Final = "REUSE_DETECTED"
LOGOUT: Final = "LOGOUT"


@dataclass(frozen=True, slots=True)
class IssuedSession:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_in: int
    consent_required: bool


async def start_session(
    conn: AsyncConnection, settings: Settings, user_id: uuid.UUID, now: datetime
) -> tuple[uuid.UUID, str]:
    """A new session (= refresh family) and its first refresh token, in the caller's transaction (lock order:
    the user before `auth_sessions`, before `refresh_tokens`). Returns (session id, the plain refresh
    token)."""
    session_id = uuid7()
    await repo.create_session(conn, session_id, user_id, now)
    refresh = new_refresh_token()
    await repo.insert_refresh_token(
        conn,
        token_id=uuid7(),
        session_id=session_id,
        token_hash=refresh_token_hash(refresh),
        issued_at=now,
        expires_at=now + timedelta(seconds=settings.refresh_token_ttl_s),
    )
    return session_id, refresh


def issue(
    keys: JwtKeys,
    settings: Settings,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    refresh: str,
    consent: str | None,
) -> IssuedSession:
    access = issue_access_token(
        keys,
        user_id=user_id,
        session_id=session_id,
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        ttl_s=settings.access_token_ttl_s,
    )
    return IssuedSession(access, refresh, settings.access_token_ttl_s, consent != settings.consent_version)


async def login(
    engine: AsyncEngine,
    telebirr: TelebirrPort,
    keys: JwtKeys,
    settings: Settings,
    auth_code: str,
    *,
    exchange_slot: Callable[[], AbstractAsyncContextManager[None]] | None = None,
) -> IssuedSession:
    """`exchange_slot` (B06): a per-process cap around the telebirr call only (503 before it when full)."""
    try:
        async with exchange_slot() if exchange_slot is not None else nullcontext():
            identity = await telebirr.exchange_auth_code(auth_code)
    except TelebirrAuthError:
        log.info("auth.login_refused", code="UNAUTHENTICATED")
        raise ProblemError(ErrorCode.UNAUTHENTICATED, 401, "telebirr did not accept the auth code") from None
    except TelebirrError as exc:
        log.warning("auth.telebirr_unavailable", error=type(exc).__name__)
        raise ProblemError(ErrorCode.INTERNAL, 502, "telebirr could not be reached") from None
    try:
        async with tx(engine) as conn:
            now = await db_now_ms(conn)
            user = await upsert_from_telebirr(conn, identity, now)
            session_id, refresh = await start_session(conn, settings, user.id, now)
    except ProblemError as exc:
        log.info("auth.login_refused", code=exc.code.value)
        raise
    log.info("auth.login", user_id=str(user.id), session_id=str(session_id), new_user=user.created)
    return issue(keys, settings, user.id, session_id, refresh, user.consent_version)


async def refresh_token_state(engine: AsyncEngine, token: str) -> tuple[uuid.UUID, bool] | None:
    """(session id, usable) of a refresh token, read without a lock and without using it (B06: which rate
    limit applies before `refresh`). None for an unknown token. Usable = not used yet and the session live."""
    async with engine.connect() as conn:
        return await repo.token_state(conn, refresh_token_hash(token))


async def refresh(engine: AsyncEngine, keys: JwtKeys, settings: Settings, token: str) -> IssuedSession:
    token_hash = refresh_token_hash(token)
    issued: tuple[uuid.UUID, uuid.UUID, str, str | None] | None = None
    outcome = "UNKNOWN_TOKEN"
    session_id: uuid.UUID | None = None
    reused_by: uuid.UUID | None = None
    async with tx(engine) as conn:
        session_id = await repo.session_id_for_token(conn, token_hash)
        if session_id is not None:
            session = await repo.lock_session(conn, session_id)  # lock order: session, then token
            current = await repo.lock_token(conn, token_hash)
            now = await db_now_ms(conn)  # after the locks: a wait can't stretch a token's life
            state = await auth_state(conn, session.user_id)
            if session.revoked_at is not None:
                outcome = "SESSION_REVOKED"
            elif current.used_at is not None:
                outcome = REUSE_DETECTED
                await repo.revoke_session(conn, session_id, REUSE_DETECTED, now)
                reused_by = session.user_id
            elif current.expires_at <= now:
                outcome = "EXPIRED"
            elif session.created_at + timedelta(seconds=settings.session_max_age_s) <= now:
                outcome = "SESSION_TOO_OLD"  # absolute lifetime: log in again with telebirr
            elif state is None or state.status != "ACTIVE":
                outcome = "USER_INACTIVE"
            else:
                await repo.mark_token_used(conn, current.id, now)
                new = new_refresh_token()
                await repo.insert_refresh_token(
                    conn,
                    token_id=uuid7(),
                    session_id=session_id,
                    token_hash=refresh_token_hash(new),
                    issued_at=now,
                    expires_at=now + timedelta(seconds=settings.refresh_token_ttl_s),
                )
                issued = (session.user_id, session_id, new, state.consent_version)
    # committed: a reuse revocation sticks even though the caller gets 401. Its audit row goes in a separate
    # transaction, so a busy global audit lock can never roll the revocation back (concurrency review #2).
    if reused_by is not None and session_id is not None:
        await _audit_reuse(engine, reused_by, session_id)
    if issued is None:
        level = log.warning if outcome == REUSE_DETECTED else log.info
        level(
            "auth.refresh_rejected",
            outcome=outcome,
            session_id=None if session_id is None else str(session_id),
        )
        raise ProblemError(ErrorCode.UNAUTHENTICATED, 401, "refresh token is not valid")
    user_id, sid, new_token, consent = issued
    log.info("auth.refresh", user_id=str(user_id), session_id=str(sid))
    return issue(keys, settings, user_id, sid, new_token, consent)


async def logout(engine: AsyncEngine, token: str) -> None:
    """B16: end this token's session. Idempotent; never raises for an unknown, used or revoked token."""
    token_hash = refresh_token_hash(token)
    outcome = "UNKNOWN_TOKEN"
    session_id: uuid.UUID | None = None
    reused_by: uuid.UUID | None = None
    async with tx(engine) as conn:
        session_id = await repo.session_id_for_token(conn, token_hash)
        if session_id is not None:
            session = await repo.lock_session(conn, session_id)  # lock order: session, then token
            current = await repo.lock_token(conn, token_hash)
            now = await db_now_ms(conn)
            if session.revoked_at is not None:
                outcome = "SESSION_REVOKED"
            elif current.used_at is not None:  # an old copy: end the family, as reuse detection does
                outcome = REUSE_DETECTED
                await repo.revoke_session(conn, session_id, REUSE_DETECTED, now)
                reused_by = session.user_id
            else:
                outcome = LOGOUT
                await repo.revoke_session(conn, session_id, LOGOUT, now)
    if reused_by is not None and session_id is not None:
        await _audit_reuse(engine, reused_by, session_id)
    log.info("auth.logout", outcome=outcome, session_id=None if session_id is None else str(session_id))


async def _audit_reuse(engine: AsyncEngine, user_id: uuid.UUID, session_id: uuid.UUID) -> None:
    try:
        async with tx(engine) as conn:
            await audit_write(
                conn,
                actor_type="USER",
                actor_id=user_id,
                action="auth.refresh_reuse_detected",
                entity="auth_session",
                entity_id=session_id,
                data={"reason": REUSE_DETECTED},
            )
    except Exception as exc:  # the revocation is what matters; never turn it into a 500
        log.error("auth.reuse_audit_failed", session_id=str(session_id), **safe_error_fields(exc))
