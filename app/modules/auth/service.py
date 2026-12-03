"""Login with a telebirr auth code, and refresh-token rotation with reuse detection (TDD §2.1, §8.2).

- **Login:** the telebirr exchange runs **before** the transaction (no network inside a tx, rule 3). Then
  one tx: upsert the user (age gate, status), create a session (= refresh family) and its first token.
- **Refresh:** lock the session, then the token. A token presented a second time is **reuse**: the whole
  session is revoked, an audit row is written, the transaction **commits**, and only then is 401 raised (so
  the revocation sticks). Every access token of the session dies with it: `current_user` checks the session.
- **Lost-answer retry** (B16g, `core.refresh`): a used token sent again within `REFRESH_RETRY_WINDOW_S` of its
  rotation, while the token that rotation issued is unused, replaces that token and gets a fresh pair from the
  same session, once per rotation; `auth.refresh_retried` is audited after the commit. Otherwise: reuse.
- **Logout** (B16): an unused token's session is revoked (`LOGOUT`); a used one ends its family as reuse
  detection does, except inside the retry window (B16g: `LOGOUT`); an unknown or revoked one is a no-op. Same
  lock order as a refresh: session, then token, then (a used token) its retry candidates.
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

from app.core.refresh import retry_successor
from app.modules.audit.interface import write as audit_write
from app.modules.auth import repo
from app.modules.auth.tokens import JwtKeys, issue_access_token, new_refresh_token, refresh_token_hash
from app.modules.users.interface import AuthState, auth_state, upsert_from_telebirr
from app.shared.config import Settings
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError, safe_error_fields
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import TelebirrAuthError, TelebirrError, TelebirrPort

log = get_logger(__name__)

REUSE_DETECTED: Final = "REUSE_DETECTED"
LOGOUT: Final = "LOGOUT"
RETRIED: Final = (
    "LOST_ANSWER_RETRY"  # B16g: the outcome of a lost-answer retry (logs, its audit row's reason)
)
LOGOUT_IN_RETRY_WINDOW: Final = "LOGOUT_IN_RETRY_WINDOW"  # B16g: an old copy's logout inside the window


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


@dataclass(frozen=True, slots=True)
class _Retried:
    """B16g: a lost-answer retry, for its audit row after the commit (ids only)."""

    user_id: uuid.UUID
    session_id: uuid.UUID
    replaced: uuid.UUID
    issued: uuid.UUID


async def _locked(
    conn: AsyncConnection, session_id: uuid.UUID, token_hash: bytes
) -> tuple[repo.SessionRow, repo.TokenRow, list[repo.CandidateRow], datetime]:
    """Lock order: the session, the token, then (B16g) a used token's retry candidates; `now` after them
    all, so a lock wait can't stretch a token's life or the retry window (rule 2)."""
    session = await repo.lock_session(conn, session_id)
    current = await repo.lock_token(conn, token_hash)
    candidates: list[repo.CandidateRow] = []
    if session.revoked_at is None and current.used_at is not None:
        candidates = await repo.lock_retry_candidates(conn, session_id, current.id, current.used_at)
    return session, current, candidates, await db_now_ms(conn)


def _active(
    settings: Settings, session: repo.SessionRow, state: AuthState | None, now: datetime
) -> AuthState | str:
    """The ACTIVE user's state, or why this session can't refresh (401 without revoking)."""
    if session.created_at + timedelta(seconds=settings.session_max_age_s) <= now:
        return "SESSION_TOO_OLD"  # absolute lifetime: log in again
    if state is None or state.status != "ACTIVE":
        return "USER_INACTIVE"
    return state


async def _new_token(
    conn: AsyncConnection, settings: Settings, session_id: uuid.UUID, now: datetime
) -> tuple[uuid.UUID, str]:
    token_id, token = uuid7(), new_refresh_token()
    await repo.insert_refresh_token(
        conn,
        token_id=token_id,
        session_id=session_id,
        token_hash=refresh_token_hash(token),
        issued_at=now,
        expires_at=now + timedelta(seconds=settings.refresh_token_ttl_s),
    )
    return token_id, token


async def refresh(engine: AsyncEngine, keys: JwtKeys, settings: Settings, token: str) -> IssuedSession:
    token_hash = refresh_token_hash(token)
    issued: tuple[uuid.UUID, uuid.UUID, str, str | None] | None = None
    outcome = "UNKNOWN_TOKEN"
    session_id: uuid.UUID | None = None
    reused_by: uuid.UUID | None = None
    retried: _Retried | None = None
    async with tx(engine) as conn:
        session_id = await repo.session_id_for_token(conn, token_hash)
        if session_id is not None:
            session, current, candidates, now = await _locked(conn, session_id, token_hash)
            state = await auth_state(conn, session.user_id)
            if session.revoked_at is not None:
                outcome = "SESSION_REVOKED"
            elif current.used_at is not None:
                successor = retry_successor(
                    rotated_at=current.used_at,
                    others=candidates,
                    now=now,
                    window_s=settings.refresh_retry_window_s,
                )
                active = _active(settings, session, state, now)
                if successor is None:
                    outcome = REUSE_DETECTED
                    await repo.revoke_session(conn, session_id, REUSE_DETECTED, now)
                    reused_by = session.user_id
                elif isinstance(active, str):
                    outcome = active  # 401 without revoking; the successor is left as it is
                else:  # B16g: the lost-answer retry, once per rotation (`core.refresh`)
                    outcome = RETRIED
                    await repo.mark_token_replaced(conn, successor.id)
                    new_id, new = await _new_token(conn, settings, session_id, now)
                    issued = (session.user_id, session_id, new, active.consent_version)
                    retried = _Retried(session.user_id, session_id, successor.id, new_id)
            elif current.expires_at <= now:
                outcome = "EXPIRED"
            elif isinstance(active := _active(settings, session, state, now), str):
                outcome = active
            else:
                await repo.mark_token_used(conn, current.id, now)
                _, new = await _new_token(conn, settings, session_id, now)
                issued = (session.user_id, session_id, new, active.consent_version)
    # committed: a reuse revocation sticks even though the caller gets 401. Its audit row goes in a separate
    # transaction, so a busy global audit lock can never roll the revocation back (concurrency review #2).
    # B16g: the same for a retry's row, so a busy audit lock can never fail or undo the retry's 200.
    if reused_by is not None and session_id is not None:
        await _audit_reuse(engine, reused_by, session_id)
    if retried is not None:
        # ids only (rule 11): logged before the audit write, so a crash between the commit and the row leaves
        # this line (security review NIT 1); `used_at = issued_at` on the replaced token is the durable trace
        log.info(
            "auth.refresh_retried",
            user_id=str(retried.user_id),
            session_id=str(retried.session_id),
            replaced=str(retried.replaced),
            issued=str(retried.issued),
        )
        await _audit_retry(engine, retried)
    if issued is None:
        level = log.warning if outcome == REUSE_DETECTED else log.info
        level(
            "auth.refresh_rejected",
            outcome=outcome,
            session_id=None if session_id is None else str(session_id),
        )
        raise ProblemError(ErrorCode.UNAUTHENTICATED, 401, "refresh token is not valid")
    user_id, sid, new_token, consent = issued
    if retried is None:
        log.info("auth.refresh", user_id=str(user_id), session_id=str(sid))
    return issue(keys, settings, user_id, sid, new_token, consent)


async def logout(engine: AsyncEngine, token: str, settings: Settings) -> None:
    """B16: end this token's session. Idempotent; never raises for an unknown, used or revoked token. B16g: an
    old copy sent where a refresh would accept a lost-answer retry ends the session as a plain `LOGOUT`."""
    token_hash = refresh_token_hash(token)
    outcome = "UNKNOWN_TOKEN"
    session_id: uuid.UUID | None = None
    reused_by: uuid.UUID | None = None
    async with tx(engine) as conn:
        session_id = await repo.session_id_for_token(conn, token_hash)
        if session_id is not None:
            session, current, candidates, now = await _locked(conn, session_id, token_hash)
            if session.revoked_at is not None:
                outcome = "SESSION_REVOKED"
            elif current.used_at is None:
                outcome = LOGOUT
                await repo.revoke_session(conn, session_id, LOGOUT, now)
            elif (
                retry_successor(
                    rotated_at=current.used_at,
                    others=candidates,
                    now=now,
                    window_s=settings.refresh_retry_window_s,
                )
                is not None
            ):
                outcome = LOGOUT_IN_RETRY_WINDOW  # the client lost a refresh answer and means to leave
                await repo.revoke_session(conn, session_id, LOGOUT, now)
            else:  # an old copy: end the family, as reuse detection does
                outcome = REUSE_DETECTED
                await repo.revoke_session(conn, session_id, REUSE_DETECTED, now)
                reused_by = session.user_id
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


async def _audit_retry(engine: AsyncEngine, retried: _Retried) -> None:
    """B16g: one row per lost-answer retry (ids only, rule 11), so a pattern of retries is visible. After the
    commit, in its own transaction: a failure is logged, and `auth.refresh_retried` (the log line) remains."""
    try:
        async with tx(engine) as conn:
            await audit_write(
                conn,
                actor_type="USER",
                actor_id=retried.user_id,
                action="auth.refresh_retried",
                entity="auth_session",
                entity_id=retried.session_id,
                data={"reason": RETRIED, "replaced": str(retried.replaced), "issued": str(retried.issued)},
            )
    except Exception as exc:  # the retry has committed; never turn it into a 500
        log.error("auth.retry_audit_failed", session_id=str(retried.session_id), **safe_error_fields(exc))
