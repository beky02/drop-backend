"""`/v1/admin/users/search` and `/v1/admin/users/{userId}/test-credit` (B16a, contract 0.13.5): support
finds the account holding a number and adds demo money to it. `/v1/admin/users/{userId}/sessions/revoke`
(B16d, contract 0.13.6): support ends every session of a user (a lost phone).

Search and test credit: roles OPS and FINANCE; the revoke: SUPPORT and OPS (below). One admin each (no
approval: ADR-013's two admins are for drop commands), reached only through the admin ingress (ADR-010,
ADR-017). Every other role → 403.

**Search** (a read: no Idempotency-Key). The number comes in the body, in any form the phone login takes
(422 `PHONE_INVALID`), and is never logged, kept or echoed: the audit row (`user.searched`) holds the admin,
the `reason` and the match's id (or none), and the per-admin limit is keyed on the admin. One transaction: the
account by its number → its balance → the audit row last (the global audit lock).

**Test credit.** Refused where demo money isn't allowed (`Settings.demo_money`, production) with 409
`FLAG_OFF` before any transaction; a database that refuses it anyway answers the same (`wallet.demo_credit`).
Then, in one transaction (lock order: the admin's key → the wallet → `ledger_entries` (its foreign-key KEY
SHARE on the `users` row) → `admin_idempotency_keys` → `inbox_notifications` → the audit row): the admin-scope
Idempotency-Key (`lock_key_nowait`: 503 at once while a same-key request runs, B21e; `replay`), the account
(404), `wallet.demo_credit` under a fresh server-made ledger key (`test-credit:<ref>`: the client's key never
reaches the ledger; the key store makes it once per key), the stored answer, the player's inbox row (B22f:
DEMO_CREDIT `{amountSantim}`, the credit's ref) and the audit row last (`user.test_credited`). Over the cap:
409 `BALANCE_CAP`, nothing written or stored, so a retry is evaluated afresh. The wallet waits as
`lock_timeout` allows (then 503 + `Retry-After`); a bid on that wallet meanwhile answers 503 at once (its
`NOWAIT`), briefly.

**Session revoke** (B16d): roles SUPPORT and OPS (`SupportDesk`), one admin, an admin-scope Idempotency-Key.
One transaction, lock order: the admin's key → the `users` row **`FOR NO KEY UPDATE`**, never `FOR UPDATE`
(the user's bid, join and session inserts take KEY SHARE on it and pass; a telebirr login and the user's
`/me/*` writes take turns with it; a first join's entry-fee tick, B20b, finds it busy and is retried) → the
user's `auth_sessions` rows `FOR NO KEY UPDATE` (a refresh, logout or replay holding one finishes first) →
`now` → the UPDATE (its own snapshot: a session committed while the lock waited is ended too) →
`admin_idempotency_keys` → the audit row last (`user.sessions_revoked`, the reason and the count). No such
user → 404, nothing stored. 204 also when nothing was live. A sign-in that completes while the revoke
finishes, or after it, may keep its new session (support revokes again). Sockets close at the gateway's next
session check (4401); no gateway change."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response
from fastapi.responses import JSONResponse

from app.core.money import Santim
from app.core.phone import normalize_msisdn
from app.modules.admin.schemas import (
    DemoCreditIn,
    DemoCreditOut,
    FoundUserOut,
    SessionsRevokeIn,
    UserSearchIn,
    UserSearchOut,
)
from app.modules.admin.support_router import SupportDesk
from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import AdminPrincipal, AdminRole, require_admin_roles, revoke_user_sessions
from app.modules.notifications.interface import demo_credit_row
from app.modules.users.interface import auth_state, lock_account, lookup_by_msisdn
from app.modules.wallet.interface import demo_credit, get_balance
from app.shared.config import Settings, settings_of
from app.shared.db import engine_of, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.ids import uuid7
from app.shared.json_body import JsonRoute
from app.shared.logging import get_logger
from app.shared.ratelimit import Policy, enforce

log = get_logger("admin.users")
router = APIRouter(prefix="/admin", tags=["admin"], route_class=JsonRoute)

UsersAdmin = Annotated[AdminPrincipal, Depends(require_admin_roles(AdminRole.OPS, AdminRole.FINANCE))]
UserIdPath = Annotated[uuid.UUID, Path(alias="userId")]


def _search_policy(settings: Settings) -> Policy:
    """Per admin (`RATE_LIMIT_ADMIN_SEARCH_*`); `app/shared/ratelimit.py` stays as it is (B16's way)."""
    window_ms = settings.rate_limit_admin_search_window_s * 1000
    return Policy("admin_search", settings.rate_limit_admin_search_count, window_ms)


def _msisdn(raw: str) -> str:
    try:
        return normalize_msisdn(raw)
    except ValueError:  # the problem never repeats the number (contract: no response echoes one)
        raise ProblemError(
            ErrorCode.VALIDATION, 422, "not an Ethiopian mobile number", reason="PHONE_INVALID"
        ) from None


@router.post("/users/search", response_model=UserSearchOut)
async def search_user(request: Request, body: UserSearchIn, admin: UsersAdmin) -> JSONResponse:
    await enforce(request, _search_policy(settings_of(request)), f"admin:{admin.admin_id}")
    msisdn = _msisdn(body.phone)
    async with tx(engine_of(request)) as conn:
        found = await lookup_by_msisdn(conn, msisdn)
        user = None
        if found is not None:
            user = FoundUserOut(
                user_id=found.id,
                handle=found.handle,
                status=found.status,
                created_at=found.created_at,
                balance_santim=int(await get_balance(conn, found.id)),
            )
        await audit_write(  # last: the global audit lock. The number is not in it.
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action="user.searched",
            entity="user",
            entity_id=None if found is None else found.id,
            data={"reason": body.reason, "found": found is not None},
        )
    log.info("admin.user_search", admin_id=str(admin.admin_id), found=found is not None)  # no number
    out: dict[str, Any] = UserSearchOut(user=user).model_dump(mode="json", by_alias=True)
    return JSONResponse(out)


@router.post("/users/{userId}/test-credit", response_model=DemoCreditOut)
async def credit_demo_money(
    request: Request, user_id: UserIdPath, body: DemoCreditIn, key: IdempotencyKey, admin: UsersAdmin
) -> JSONResponse:
    if not settings_of(request).demo_money:
        raise ProblemError(ErrorCode.FLAG_OFF, 409, "demo money isn't allowed here")
    req_hash = request_hash(
        "POST", f"/admin/users/{user_id}/test-credit", body.model_dump(mode="json", by_alias=True)
    )
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        if await auth_state(conn, user_id) is None:
            raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such user")
        ref_id = uuid7()
        entry = await demo_credit(
            conn, user_id, Santim(body.amount_santim), ref_id=ref_id, idem_key=f"test-credit:{ref_id}"
        )
        if entry.replayed:  # a fresh uuid7 key already booked: never store or audit it as a new credit
            raise RuntimeError("a fresh test-credit ledger key was already booked")
        out: dict[str, Any] = DemoCreditOut(
            entry_id=entry.id, balance_after_santim=int(entry.balance_after_santim)
        ).model_dump(mode="json", by_alias=True)
        await store(conn, admin.admin_id, key, req_hash, 200, out, scope="admin")
        # B22f: the player's inbox row, the credit's ref (a replayed key never gets here)
        await demo_credit_row(conn, user_id, amount_santim=entry.amount_santim, ref_id=entry.ref_id)
        await audit_write(  # last: the global audit lock
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action="user.test_credited",
            entity="user",
            entity_id=user_id,
            data={
                "amountSantim": int(body.amount_santim),
                "entryId": str(entry.id),
                "balanceAfterSantim": int(entry.balance_after_santim),
                "reason": body.reason,
            },
        )
    log.info("admin.test_credit", admin_id=str(admin.admin_id), user_id=str(user_id), entry_id=str(entry.id))
    return JSONResponse(out)


@router.post("/users/{userId}/sessions/revoke", status_code=204, response_class=Response)
async def revoke_sessions(
    request: Request, user_id: UserIdPath, body: SessionsRevokeIn, key: IdempotencyKey, admin: SupportDesk
) -> Response:
    req_hash = request_hash(
        "POST", f"/admin/users/{user_id}/sessions/revoke", body.model_dump(mode="json", by_alias=True)
    )
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return Response(status_code=stored.status_code)
        if await lock_account(conn, user_id) is None:  # FOR NO KEY UPDATE: never stalls the user's bids
            raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such user")
        ended = await revoke_user_sessions(conn, user_id)  # sessions locked, then the DB clock, then ended
        await store(conn, admin.admin_id, key, req_hash, 204, None, scope="admin")
        await audit_write(  # last: the global audit lock
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action="user.sessions_revoked",
            entity="user",
            entity_id=user_id,
            data={"reason": body.reason, "sessions": ended},
        )
    log.info("admin.sessions_revoked", admin_id=str(admin.admin_id), user_id=str(user_id), sessions=ended)
    return Response(status_code=204)
