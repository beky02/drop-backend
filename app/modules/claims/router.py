"""`GET /awards/{dropId}`, `POST /awards/{dropId}/claim`, `POST /awards/{dropId}/callback` (E1–E3, G7) and
`PUT /awards/{dropId}/photo-consent` (O24, B23c).

Only the winner gets an answer: everyone else 403, decided by an unlocked read of the award before any lock
or key is touched. Writes: rate limited per user (`claims`), consent-gated, then one transaction:
Idempotency-Key lock, never waited for (`lock_key_nowait`, B21e: 503 at once while a same-key request runs) →
replay → the claim flow's locks (drop → award → claim) → the DB clock → change →
store the response → audit last. The response is the winner's own claim, with their own contact phone and
recipient name (typed by a phone account: B23d). The stored copy leaves the name, the phone and the place out
(the key tables are append-only and the 90-day purge can't reach them); a replay puts them back as they are
now.

The photo consent (B23c) takes a session, not the blanket consent gate: `show: true` needs the current rules,
`show: false` (a withdrawal) never does (contract 0.13.0; `tests/meta/test_write_routes_gated.py`'s
`CONSENT_BY_BODY`). Then the same order as the claim: the rate limit, the winner's unlocked 403, the key, the
replay, the claim flow's locks.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import ConsentedUserDep, CurrentUserDep, require_consent
from app.modules.claims import service
from app.modules.claims.schemas import ClaimIn, PhotoConsentIn
from app.shared.config import settings_of
from app.shared.db import engine_of, snapshot, tx
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import enforce, limits_of
from app.shared.schemas import DropIdPath

router = APIRouter(tags=["awards"], route_class=JsonRoute)


@router.get("/awards/{dropId}")
async def get_claim(request: Request, drop_id: DropIdPath, user: CurrentUserDep) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        view = await service.view_for_winner(conn, user.user_id, drop_id)
    return JSONResponse(service.claim_json(view, settings_of(request).support_phone))


@router.post("/awards/{dropId}/claim")
async def post_claim(
    request: Request, drop_id: DropIdPath, body: ClaimIn, key: IdempotencyKey, user: ConsentedUserDep
) -> JSONResponse:
    await enforce(request, limits_of(request).claims, str(user.user_id))  # before any tx (ADR-011)
    req_hash = request_hash("POST", f"/awards/{drop_id}/claim", body.hashed())  # what was sent (B23d)
    async with tx(engine_of(request)) as conn:
        await service.winner_award(conn, user.user_id, drop_id)  # 403 before any lock (plan D5)
        await lock_key_nowait(conn, user.user_id, key)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return await _replayed(request, conn, user.user_id, drop_id, stored.body, stored.status_code)
        change = await service.confirm_details(
            conn, user.user_id, drop_id, body.contact_phone, body.recipient_name
        )
        return await _finish(request, conn, user.user_id, key, req_hash, drop_id, change)


@router.post("/awards/{dropId}/callback")
async def post_callback(
    request: Request, drop_id: DropIdPath, key: IdempotencyKey, user: ConsentedUserDep
) -> JSONResponse:
    await enforce(request, limits_of(request).claims, str(user.user_id))
    req_hash = request_hash("POST", f"/awards/{drop_id}/callback", None)
    async with tx(engine_of(request)) as conn:
        await service.winner_award(conn, user.user_id, drop_id)
        await lock_key_nowait(conn, user.user_id, key)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return await _replayed(request, conn, user.user_id, drop_id, stored.body, stored.status_code)
        change = await service.request_callback(conn, user.user_id, drop_id)
        return await _finish(request, conn, user.user_id, key, req_hash, drop_id, change)


@router.put("/awards/{dropId}/photo-consent")
async def put_photo_consent(
    request: Request, drop_id: DropIdPath, body: PhotoConsentIn, key: IdempotencyKey, user: CurrentUserDep
) -> JSONResponse:
    if body.show:  # a withdrawal is never consent-gated (contract 0.13.0)
        require_consent(request, user)
    await enforce(request, limits_of(request).claims, str(user.user_id))  # before any tx (ADR-011)
    req_hash = request_hash(
        "PUT", f"/awards/{drop_id}/photo-consent", body.model_dump(mode="json", by_alias=True)
    )
    async with tx(engine_of(request)) as conn:
        await service.winner_award(conn, user.user_id, drop_id)  # 403 before any lock (plan D5)
        await lock_key_nowait(conn, user.user_id, key)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return await _replayed(request, conn, user.user_id, drop_id, stored.body, stored.status_code)
        change = await service.set_photo_consent(conn, user.user_id, drop_id, body.show)
        return await _finish(request, conn, user.user_id, key, req_hash, drop_id, change)


async def _replayed(
    request: Request, conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID, body: Any, status: int
) -> JSONResponse:
    view = await service.view_for_winner(conn, user_id, drop_id)
    return JSONResponse(service.with_personal(body, view), status_code=status)


async def _finish(
    request: Request,
    conn: AsyncConnection,
    user_id: uuid.UUID,
    key: str,
    req_hash: bytes,
    drop_id: uuid.UUID,
    change: service.Change,
) -> JSONResponse:
    out = service.claim_json(change.view, settings_of(request).support_phone)
    await store(conn, user_id, key, req_hash, 200, service.stored_json(out))
    if change.audit is not None:
        await audit_write(
            conn,
            actor_type="USER",
            actor_id=user_id,
            action=change.audit.action,
            entity="claim",
            entity_id=drop_id,
            data=change.audit.data,
        )
    return JSONResponse(out)
