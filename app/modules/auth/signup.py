"""`POST /auth/signup` (B16c, ADR-018 Decisions 4–5; plan §3.3): a verified new number makes its account.

One transaction (READ COMMITTED), in this order:
1. The token's row by its HMAC, `FOR UPDATE NOWAIT`: a second sign-up with the token while one runs answers
   503 at once. `now` from the DB clock after the lock.
2. **The replay** (ADR-018 D5): used, inside its 15 minutes and the key's HMAC matches → the body's HMAC must
   match too (else 422) → the first session locked, `now` re-read and the window re-checked; while that family
   is live and the account ACTIVE: revoked `REPLAYED`, a fresh session minted, the replay retargeted to it.
   Otherwise 400. A used token with another key is 400. Only successes keep replay state: a key whose first
   try failed (409, 422) is simply evaluated again with its new body.
3. Unused, unexpired and not voided, else 400 `SIGNUP_TOKEN_INVALID`; then the handle (O13,
   `core.handles.handle_reason`: 422 `HANDLE_INVALID` + `reason`) and the consent version (422), after the
   replay so a lost 201 asked again across a consent bump still mints; the number already holding an account
   (a telebirr login or another token got there first) is 400.
4. The account (`users.create_phone_account`: the handle unique ignoring case → 409 `HANDLE_TAKEN`, and the
   transaction rolls back, so the token stays live), with its consent and its `smsReminders` switch.
5. The session (`start_session`). 6. The token used: its number dropped, the replay state kept (HMACs only);
   the number's other live tokens voided with their numbers (`SKIP LOCKED`: one in another sign-up is left to
   fail on the number, never waited for). 7. **B16a: the demo money** where it is allowed
   (`Settings.signup_credit_santim`, 0 in production and when `SIGNUP_TEST_CREDIT_SANTIM` is 0): a
   `TEST_CREDIT` through `wallet.demo_credit`, ledger key `signup:demo-credit` and ref the user, so once per
   account (UNIQUE `(user_id, idempotency_key)`); a replay never gets here. A database that refuses it
   anyway (it disagrees with `DROP_ENV`, which start-up refuses) is 409 `FLAG_OFF`: nothing is made, the
   token stays live (fails closed). B22f: the credit's inbox row (DEMO_CREDIT `{amountSantim}`, its reference
   the user, so once per account). 8. The audit rows last (`user.consent_accepted`, as `POST /me/consent`
   writes it, and `user.signed_up`; the audit lock is global).

**Lock order:** `signup_tokens` → {the first `auth_sessions` row, a replay} → `users` (the insert; a replay
reads it, then takes the new session's foreign-key KEY SHARE, so it waits behind a `users FOR UPDATE`: B16e's
rename, an `update_kyc` that changes the number) → the new `auth_sessions` → `refresh_tokens` → the number's
other tokens (`SKIP LOCKED`) → the new account's `wallets` row (an empty `FOR UPDATE` read, the insert, then
`FOR UPDATE`: nobody else can hold it, the account isn't committed) → `ledger_entries` →
`inbox_notifications` (a fresh key: never waits) → `audit_log`. Never
`otp_numbers` (a verify replay takes `otp_numbers` → `signup_tokens`). A refresh or logout of the first family
takes session → token and never the sign-up token, so a replay's revoke waits for it, never the reverse.

Logs carry outcome codes and ids only: never the number, the sign-up token, the handle or the Idempotency-Key.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.handles import handle_reason
from app.core.money import Santim
from app.modules.audit.interface import write as audit_write
from app.modules.auth import repo, signup_repo
from app.modules.auth.hashing import equal
from app.modules.auth.otp import ACTIVE, REPLAYED, audit_replay, hasher
from app.modules.auth.service import IssuedSession, issue, start_session
from app.modules.auth.signup_repo import SignupToken
from app.modules.auth.tokens import JwtKeys
from app.modules.notifications.interface import demo_credit_row
from app.modules.users.interface import auth_state, create_phone_account
from app.modules.wallet.interface import demo_credit
from app.shared.config import Settings
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger

log = get_logger(__name__)

SIGNUP_REPLAY_WINDOW: Final = timedelta(minutes=15)  # contract: a replay within 15 minutes
DEMO_CREDIT_KEY: Final = "signup:demo-credit"  # B16a: the sign-up credit's ledger key, once per account


@dataclass(frozen=True, slots=True)
class SignupBody:
    """What sign-up keeps of the body (the route checked the handle and the consent version)."""

    handle: str
    locale: str
    sms_reminders: bool
    consent_version: str


@dataclass(frozen=True, slots=True)
class _Minted:
    user_id: uuid.UUID
    session_id: uuid.UUID
    refresh: str = field(repr=False)
    consent_version: str | None
    revoked: uuid.UUID | None = None  # a replay: the first family it revoked (REPLAYED)


def _check_body(settings: Settings, body: SignupBody) -> None:
    """The handle rule (O13) and the consent version: after the replay, before anything is written."""
    reason = handle_reason(body.handle)
    if reason is not None:
        raise ProblemError(
            ErrorCode.HANDLE_INVALID, 422, "this handle doesn't follow the rules", reason=reason
        )
    if body.consent_version != settings.consent_version:
        raise ProblemError(ErrorCode.VALIDATION, 422, "these are not the current rules; reload them")


def _invalid() -> ProblemError:
    return ProblemError(
        ErrorCode.SIGNUP_TOKEN_INVALID, 400, "this sign-up token can't be used: verify the number again"
    )


async def signup(
    engine: AsyncEngine,
    keys: JwtKeys,
    settings: Settings,
    *,
    token: str,
    key: str,
    body: SignupBody,
    body_hash: bytes,
) -> IssuedSession:
    """`key`: the request's Idempotency-Key (a UUIDv4, checked by the route); `body_hash`: the body's
    `idempotency.request_hash`, for the replay."""
    h = hasher(settings)
    token_hash, key_hash = h.signup_token(token), h.signup_key(token, key)
    body_mac = h.signup_body(token, key, body_hash)
    outcome = "UNKNOWN_TOKEN"
    try:
        async with tx(engine) as conn:
            row = await signup_repo.lock_by_hash(conn, token_hash)
            if row is None:
                raise _invalid()
            now = await db_now_ms(conn)  # after the lock: a wait can't stretch the token's life
            if row.replay_open(now) and equal(row.replay_key_hash, key_hash):
                if not equal(row.replay_body_hash, body_mac):
                    outcome = "REPLAY_OTHER_BODY"
                    raise ProblemError(
                        ErrorCode.VALIDATION, 422, "this Idempotency-Key was used with another request"
                    )
                outcome = "REPLAY"
                minted = await _replay(conn, settings, row, now)
            elif not row.usable(now) or row.msisdn is None:
                outcome = "TOKEN_SPENT"
                raise _invalid()
            else:
                outcome = "SIGN_UP"
                _check_body(settings, body)
                minted = await _create(conn, settings, row, row.msisdn, body, now, key_hash, body_mac)
    except ProblemError as exc:
        log.info("auth.signup", outcome=outcome, problem=exc.code.value)
        raise
    log.info(
        "auth.signup",
        outcome=outcome,
        user_id=str(minted.user_id),
        session_id=str(minted.session_id),
        revoked_session_id=None if minted.revoked is None else str(minted.revoked),
    )
    if minted.revoked is not None:  # a stolen replay shows up here, as verify's does
        await audit_replay(
            engine, minted.user_id, minted.revoked, minted.session_id, action="auth.signup_replay_revoked"
        )
    return issue(keys, settings, minted.user_id, minted.session_id, minted.refresh, minted.consent_version)


async def _create(
    conn: AsyncConnection,
    settings: Settings,
    row: SignupToken,
    msisdn: str,
    body: SignupBody,
    now: datetime,
    key_hash: bytes,
    body_mac: bytes,
) -> _Minted:
    user_id = await create_phone_account(
        conn,
        msisdn=msisdn,
        handle=body.handle,
        locale=body.locale,
        sms_reminders=body.sms_reminders,
        consent_version=body.consent_version,
        now=now,
    )
    if user_id is None:  # the number got an account meanwhile (a telebirr login, another token)
        log.info("auth.signup_number_taken")
        raise _invalid()
    session_id, refresh = await start_session(conn, settings, user_id, now)
    await signup_repo.use(
        conn,
        row.id,
        user_id=user_id,
        now=now,
        key_hash=key_hash,
        body_hash=body_mac,
        replay_until=now + SIGNUP_REPLAY_WINDOW,
        session_id=session_id,
    )
    await signup_repo.void_others(conn, row.id, row.phone_hash, now)  # they could only answer 400 now
    if settings.signup_credit_santim:  # B16a: demo money, in this transaction (ADR-018 Decisions 4, 7)
        entry = await demo_credit(
            conn, user_id, Santim(settings.signup_credit_santim), ref_id=user_id, idem_key=DEMO_CREDIT_KEY
        )
        if not entry.replayed:  # B22f: its inbox row, the credit's ref (the user): once per account
            await demo_credit_row(conn, user_id, amount_santim=entry.amount_santim, ref_id=entry.ref_id)
    await audit_write(  # last: the audit lock is global; the consent as POST /me/consent records it
        conn,
        actor_type="USER",
        actor_id=user_id,
        action="user.consent_accepted",
        entity="user",
        entity_id=user_id,
        data={"version": body.consent_version, "isAdult": True},
    )
    await audit_write(
        conn,
        actor_type="USER",
        actor_id=user_id,
        action="user.signed_up",
        entity="user",
        entity_id=user_id,
        data={
            "consentVersion": body.consent_version,
            "isAdult": True,
            "locale": body.locale,
            "smsReminders": body.sms_reminders,
            "demoCreditSantim": settings.signup_credit_santim,  # B16a: what this sign-up credited (0: none)
        },
    )
    return _Minted(user_id, session_id, refresh, body.consent_version)


async def _replay(conn: AsyncConnection, settings: Settings, row: SignupToken, now: datetime) -> _Minted:
    """A lost 201 asked again: mint, never re-send (ADR-018 D5). SIGNUP_TOKEN_INVALID where it may not."""
    if row.replay_session_id is None:  # pragma: no cover - `use` sets it with the rest of the replay state
        raise _invalid()
    session = await repo.lock_session(conn, row.replay_session_id)
    now = await db_now_ms(conn)  # after the session lock (a refresh may hold it): re-check the window
    if not row.replay_open(now):
        raise _invalid()
    state = await auth_state(conn, session.user_id)
    live = (
        session.revoked_at is None
        and session.created_at + timedelta(seconds=settings.session_max_age_s) > now
        and state is not None
        and state.status == ACTIVE
    )
    if not live or state is None:
        raise _invalid()
    await repo.revoke_session(conn, session.id, REPLAYED, now)
    session_id, refresh = await start_session(conn, settings, session.user_id, now)
    await signup_repo.retarget_replay(conn, row.id, session_id)
    return _Minted(session.user_id, session_id, refresh, state.consent_version, revoked=session.id)
