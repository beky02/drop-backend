"""The phone login (B16, ADR-018; plan §3.3–3.5): `POST /auth/otp/request` and `/auth/otp/verify`, the sweep.

- **Request:** one transaction on the number's `otp_numbers` row (DB clock): locked → 429 `OTP_LOCKED`; a live
  code inside its resend wait → the same 202, nothing sent or counted; the rolling caps (`core.otp`) → 429
  `RATE_LIMITED`; else a new code, which voids the last one. `users` is never read: the same answer and the
  same work for any number. After the commit the SMS goes through `SmsPort` (rule 3). If it can't be handed
  over, a second transaction lifts the resend wait and uncounts the send, then 503 (the code stays live: it
  may still arrive). **The plain code goes only from here to `SmsPort`**: never into a log, the outbox or a
  job (D3).
- **Verify:** the number's row `FOR UPDATE NOWAIT` (a parallel check answers 503 at once). The replay first
  (ADR-018 D5): the same key, number and code inside 2 minutes mints a fresh session and revokes the first
  family (`REPLAYED`), or issues a fresh sign-up token and voids the first, only while that one is live and
  unused; otherwise `CODE_EXPIRED`. The same key with another code counts as a wrong try (422). Then the code:
  wrong → counted (the 3rd in a row locks for `OTP_LOCKOUT_S` and voids the code); right → used, tries reset,
  and the account holding the number signs in (403 if it isn't ACTIVE), or a new number gets a sign-up token
  (15 min, single use, hashed, bound to the number). A count is committed before its error is raised.
- **Lock order** (concurrency review M2): `otp_numbers` → {the first `auth_sessions` row | `signup_tokens`} →
  `users` (a plain read, then the new session's foreign-key KEY SHARE) → the new `auth_sessions` →
  `refresh_tokens`. A refresh or logout takes session → token and never `otp_numbers`, so a replay's revoke
  waits for it, never the reverse. **For B16c:** an admin revoke takes `users` `FOR NO KEY UPDATE`, never
  `FOR UPDATE`, before sessions; sign-up never locks `otp_numbers` after a token.
- Logs carry outcome codes and ids only: never the number, the code, a token or the Idempotency-Key.
"""

from __future__ import annotations

import math
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.hashchain import iso_ms
from app.core.otp import (
    DAY,
    SMS_PURPOSE,
    CapLimits,
    Send,
    cap_retry_at,
    format_code,
    sms_text,
    wrong_try,
)
from app.modules.audit.interface import write as audit_write
from app.modules.auth import otp_repo, repo
from app.modules.auth.hashing import AuthHasher, equal
from app.modules.auth.otp_repo import NumberRow, Swept
from app.modules.auth.service import IssuedSession, issue, start_session
from app.modules.auth.tokens import JwtKeys, new_refresh_token
from app.modules.users.interface import account_for_msisdn, auth_state
from app.shared.config import Settings
from app.shared.db import allow_busy_after_commit, db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError, safe_error_fields
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import SmsPort, SmsUnavailable

log = get_logger(__name__)

VERIFY_REPLAY_WINDOW: Final = timedelta(minutes=2)  # contract: a replay within 2 minutes
SIGNUP_TOKEN_TTL: Final = timedelta(minutes=15)  # contract `signupExpiresAt`
REPLAYED: Final = "REPLAYED"
ACTIVE: Final = "ACTIVE"


@dataclass(frozen=True, slots=True)
class CodeTimes:
    expires_at: datetime
    resend_at: datetime


@dataclass(frozen=True, slots=True)
class SignedIn:
    session: IssuedSession


@dataclass(frozen=True, slots=True)
class ProfileRequired:
    signup_token: str = field(repr=False)
    expires_at: datetime


def hasher(settings: Settings) -> AuthHasher:
    return AuthHasher(settings.auth_hash_secret)


def cap_limits(settings: Settings) -> CapLimits:
    return CapLimits(
        per_network_hour=settings.otp_cap_per_network_hour,
        per_network_day=settings.otp_cap_per_network_day,
        per_number_day=settings.otp_cap_per_number_day,
        network_floor_hour=settings.otp_cap_network_floor_hour,
    )


def _seconds_until(when: datetime, now: datetime) -> int:
    return max(1, math.ceil((when - now).total_seconds()))


def _locked(until: datetime, now: datetime) -> ProblemError:
    return ProblemError(
        ErrorCode.OTP_LOCKED,
        429,
        "too many wrong codes: this number is locked for a while",
        retry_after=_seconds_until(until, now),
        lockedUntil=iso_ms(until),
    )


def _expired() -> ProblemError:
    return ProblemError(ErrorCode.CODE_EXPIRED, 400, "no live code for this number: ask for a new one")


# ---------------------------------------------------------------- request
async def request_code(
    engine: AsyncEngine, settings: Settings, sms: SmsPort, *, msisdn: str, locale: str, network: str
) -> CodeTimes:
    """`msisdn` normalised (E.164); `network` the client's IPv4 address or IPv6 /64 (`client_ip`)."""
    allowed = settings.otp_allowed_msisdns
    if allowed is not None and msisdn not in allowed:
        # B28 (a hosted staging: team numbers only): the contract's same answer, nothing sent or stored
        async with engine.connect() as conn:
            now = await db_now_ms(conn)
        log.info("auth.otp_request", outcome="NOT_LISTED")
        return CodeTimes(
            now + timedelta(seconds=settings.otp_code_ttl_s),
            now + timedelta(seconds=settings.otp_resend_after_s),
        )
    h = hasher(settings)
    phone_hash, net_hash = h.phone(msisdn), h.network(network)
    async with tx(engine) as conn:
        row = await otp_repo.lock_or_create_number(conn, phone_hash)
        now = await db_now_ms(
            conn
        )  # after the lock: a wait can't shorten a code's life (as the refresh does)
        if row.locked_until is not None and row.locked(now):
            raise _locked(row.locked_until, now)
        if (
            row.live_code(now)
            and row.code_expires_at is not None
            and row.resend_at is not None
            and row.resend_at > now
        ):
            log.info("auth.otp_request", outcome="RESEND_WAIT")
            return CodeTimes(row.code_expires_at, row.resend_at)
        sends = [Send(t, n == net_hash) for t, n in await otp_repo.sends_since(conn, phone_hash, now - DAY)]
        retry = cap_retry_at(sends, now, cap_limits(settings))
        if retry is not None:
            log.info("auth.otp_request", outcome="CAPPED")
            raise ProblemError(
                ErrorCode.RATE_LIMITED,
                429,
                "too many codes for this number: try again later",
                retry_after=_seconds_until(retry, now),
            )
        code = format_code(secrets.randbelow(10**6))
        code_hash = h.code(msisdn, code)
        times = CodeTimes(
            now + timedelta(seconds=settings.otp_code_ttl_s),
            now + timedelta(seconds=settings.otp_resend_after_s),
        )
        await otp_repo.set_code(
            conn,
            phone_hash,
            code_hash=code_hash,
            expires_at=times.expires_at,
            resend_at=times.resend_at,
            now=now,
        )
        send_id = uuid7()
        await otp_repo.insert_send(conn, send_id, phone_hash, net_hash, now)
    # committed: the code is live. The SMS goes outside the transaction (rule 3), straight to the port.
    try:
        await sms.send_sms(
            msisdn, sms_text(code, locale, settings.web_host), purpose=SMS_PURPOSE, locale=locale
        )
    except SmsUnavailable as exc:
        async with tx(engine) as conn:
            later = await db_now_ms(conn)
            if exc.maybe_sent:  # it may arrive (and was likely billed): the code stays live and counted
                await otp_repo.free_resend(conn, phone_hash, code_hash, later)
            else:  # surely not sent: void it (security review MINOR 2) and uncount it
                await otp_repo.void_code(conn, phone_hash, code_hash, later)
                await otp_repo.delete_send(conn, send_id)
        log.warning("auth.otp_request", outcome="SMS_UNAVAILABLE", maybe_sent=exc.maybe_sent)
        allow_busy_after_commit()  # the contract's request 503, after the compensation only
        raise ProblemError(  # B16b: the hourly budget's wait when spent (security-privacy m2), else 1 s
            ErrorCode.INTERNAL,
            503,
            "the code could not be sent: ask again",
            retry_after=exc.retry_after_s or 1,
        ) from None
    log.info("auth.otp_request", outcome="SENT")
    return times


# ---------------------------------------------------------------- verify
@dataclass(frozen=True, slots=True)
class _Minted:
    user_id: uuid.UUID
    session_id: uuid.UUID
    refresh: str = field(repr=False)
    consent_version: str | None
    revoked: uuid.UUID | None = None  # a replay: the first family it revoked (REPLAYED)


async def verify_code(
    engine: AsyncEngine, keys: JwtKeys, settings: Settings, *, msisdn: str, code: str, key: str
) -> SignedIn | ProfileRequired:
    """`msisdn` normalised; `key` the request's Idempotency-Key (a UUIDv4, checked by the route)."""
    h = hasher(settings)
    phone_hash = h.phone(msisdn)
    key_hash, body_hash = h.verify_key(msisdn, key), h.verify_body(msisdn, key, code)
    result: _Minted | ProfileRequired | None = None
    failure: ProblemError | None = None
    outcome = "UNKNOWN"
    async with tx(engine) as conn:
        now = await db_now_ms(conn)
        row = await otp_repo.lock_number(conn, phone_hash, nowait=True)
        if row is None:
            log.info("auth.otp_verify", outcome="NO_CODE")
            raise _expired()
        if row.locked_until is not None and row.locked(now):
            log.info("auth.otp_verify", outcome="LOCKED")
            raise _locked(row.locked_until, now)
        if row.replay_open(now) and equal(row.replay_key_hash, key_hash):
            if equal(row.replay_body_hash, body_hash):
                outcome = "REPLAY"
                result = await _replay(conn, settings, h, row, msisdn, now)
            else:  # the key with another code: no way around the lock (BACKLOG §4 B16)
                outcome = "REPLAY_OTHER_CODE"
                failure = await _wrong(conn, settings, row, now, same_key=True)
        elif not row.live_code(now):
            log.info("auth.otp_verify", outcome="NO_CODE")
            raise _expired()
        elif not equal(row.code_hash, h.code(msisdn, code)):
            outcome = "WRONG_CODE"
            failure = await _wrong(conn, settings, row, now, same_key=False)
        else:
            outcome = "RIGHT_CODE"
            result, failure = await _right(conn, settings, h, phone_hash, msisdn, now, key_hash, body_hash)
    # committed: a count, a lock or a used code sticks even when the caller gets an error
    if failure is not None:
        log.info("auth.otp_verify", outcome=outcome, problem=failure.code.value)
        raise failure
    if isinstance(result, ProfileRequired):
        log.info("auth.otp_verify", outcome=outcome, result="PROFILE_REQUIRED")
        return result
    if result is None:  # pragma: no cover - every branch above sets one or raises
        raise RuntimeError("verify ended without an outcome")
    log.info(
        "auth.otp_verify",
        outcome=outcome,
        result="SIGNED_IN",
        user_id=str(result.user_id),
        session_id=str(result.session_id),
        revoked_session_id=None if result.revoked is None else str(result.revoked),
    )
    if result.revoked is not None:  # a stolen replay shows up here (security review NIT)
        await audit_replay(engine, result.user_id, result.revoked, result.session_id)
    return SignedIn(
        issue(keys, settings, result.user_id, result.session_id, result.refresh, result.consent_version)
    )


async def _wrong(
    conn: AsyncConnection, settings: Settings, row: NumberRow, now: datetime, *, same_key: bool
) -> ProblemError:
    top = settings.otp_max_tries
    tries, left, locked = wrong_try(min(row.wrong_tries, top - 1), max_tries=top)
    until = now + timedelta(seconds=settings.otp_lockout_s) if locked else None
    await otp_repo.record_wrong_try(conn, row.phone_hash, tries=tries, locked_until=until, now=now)
    if until is not None:
        return _locked(until, now)
    if same_key:
        return ProblemError(
            ErrorCode.VALIDATION, 422, "this Idempotency-Key was used with another request (a wrong try)"
        )
    return ProblemError(ErrorCode.INVALID_CODE, 400, "that code is not right", triesLeft=left)


async def _new_signup_token(
    conn: AsyncConnection, h: AuthHasher, phone_hash: bytes, msisdn: str, now: datetime
) -> tuple[uuid.UUID, ProfileRequired]:
    token = new_refresh_token()  # 32 random bytes, base64url
    token_id = uuid7()
    expires = now + SIGNUP_TOKEN_TTL
    await otp_repo.insert_signup_token(
        conn,
        token_id=token_id,
        token_hash=h.signup_token(token),
        phone_hash=phone_hash,
        msisdn=msisdn,
        now=now,
        expires_at=expires,
    )
    return token_id, ProfileRequired(token, expires)


async def _right(
    conn: AsyncConnection,
    settings: Settings,
    h: AuthHasher,
    phone_hash: bytes,
    msisdn: str,
    now: datetime,
    key_hash: bytes,
    body_hash: bytes,
) -> tuple[_Minted | ProfileRequired | None, ProblemError | None]:
    until = now + VERIFY_REPLAY_WINDOW
    account = await account_for_msisdn(conn, msisdn)
    if account is None:
        token_id, profile = await _new_signup_token(conn, h, phone_hash, msisdn, now)
        await otp_repo.use_code(
            conn,
            phone_hash,
            now=now,
            replay_key_hash=key_hash,
            replay_body_hash=body_hash,
            replay_until=until,
            signup_token_id=token_id,
        )
        return profile, None
    if account.status != ACTIVE:  # the code is used; no session, no token (ADR-018 D3)
        await otp_repo.use_code(conn, phone_hash, now=now)
        return None, ProblemError(ErrorCode.FORBIDDEN, 403, "account is not active")
    session_id, refresh = await start_session(conn, settings, account.id, now)
    await otp_repo.use_code(
        conn,
        phone_hash,
        now=now,
        replay_key_hash=key_hash,
        replay_body_hash=body_hash,
        replay_until=until,
        session_id=session_id,
    )
    return _Minted(account.id, session_id, refresh, account.consent_version), None


async def _replay(
    conn: AsyncConnection, settings: Settings, h: AuthHasher, row: NumberRow, msisdn: str, now: datetime
) -> _Minted | ProfileRequired:
    """A lost answer asked again: mint, never re-send (ADR-018 D5). Raises CODE_EXPIRED where it may not."""
    if row.replay_session_id is not None:
        session = await repo.lock_session(conn, row.replay_session_id)
        now = await db_now_ms(conn)  # after the session lock (a refresh may hold it): re-check the window
        if not row.replay_open(now):
            raise _expired()
        state = await auth_state(conn, session.user_id)
        live = (
            session.revoked_at is None
            and session.created_at + timedelta(seconds=settings.session_max_age_s) > now
            and state is not None
            and state.status == ACTIVE
        )
        if not live:
            raise _expired()
        await repo.revoke_session(conn, session.id, REPLAYED, now)
        session_id, refresh = await start_session(conn, settings, session.user_id, now)
        await otp_repo.retarget_replay(conn, row.phone_hash, now=now, session_id=session_id)
        return _Minted(
            session.user_id, session_id, refresh, state.consent_version if state else None, revoked=session.id
        )
    if row.replay_signup_token_id is not None:
        first = await otp_repo.lock_signup_token(conn, row.replay_signup_token_id)
        now = await db_now_ms(conn)  # after the token lock: re-check the window
        if first is None or not first.usable(now) or not row.replay_open(now):
            raise _expired()
        await otp_repo.void_signup_token(conn, first.id, now)
        token_id, profile = await _new_signup_token(conn, h, row.phone_hash, msisdn, now)
        await otp_repo.retarget_replay(conn, row.phone_hash, now=now, signup_token_id=token_id)
        return profile
    raise _expired()  # a replay of a 403: nothing to mint


async def audit_replay(
    engine: AsyncEngine,
    user_id: uuid.UUID,
    revoked: uuid.UUID,
    minted: uuid.UUID,
    *,
    action: str = "auth.otp_replay_revoked",
) -> None:
    """In its own transaction after the commit, as the refresh's reuse audit: a busy global audit lock never
    rolls a sign-in back, and a failure here never turns it into a 500. B16c's sign-up replay uses it too
    (`auth.signup_replay_revoked`)."""
    try:
        async with tx(engine) as conn:
            await audit_write(
                conn,
                actor_type="USER",
                actor_id=user_id,
                action=action,
                entity="auth_session",
                entity_id=revoked,
                data={"reason": REPLAYED, "replacedBy": str(minted)},  # no "session" key: PII scrub
            )
    except Exception as exc:
        log.error("auth.replay_audit_failed", session_id=str(revoked), **safe_error_fields(exc))


# ---------------------------------------------------------------- the sweep
async def purge_expired(engine: AsyncEngine) -> Swept:
    """ADR-018 D5: replay state, dead codes, idle numbers, sends older than 24 h and spent sign-up tokens are
    deleted once they expire (the worker, every minute). Logs counts only."""
    async with tx(engine) as conn:
        swept = await otp_repo.sweep(conn, await db_now_ms(conn))
    if swept.total:
        log.info(
            "auth.otp_sweep",
            replays=swept.replays,
            codes=swept.codes,
            numbers=swept.numbers,
            sends=swept.sends,
            signup_tokens=swept.signup_tokens,
        )
    return swept
