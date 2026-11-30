"""`/v1/admin/claims` (the call queue), `…/{dropId}/attempts` (log a call), `PATCH …/{dropId}` (slot, out for
delivery, delivered, forfeited). B10, TDD §7.1 v1.1, plan D4.

Roles (criterion 4: contact phones are for OPS and SUPPORT only): the queue and attempts OPS and SUPPORT;
`PATCH` OPS only. Every other role → 403. Writes: Idempotency-Key in the admin scope (`lock_key_nowait`: 503
at once while a same-key request runs, B21e; replay, store), the claim flow's locks (drop → award → claim),
and the audit row last. The stored response leaves the name, the phone and the place out; a replay reads them
now (B10 security review H1). B23c: `publicPhotoUrl` (with DELIVERED) must be a path on DROP's media host
(`MEDIA_HOST`), checked with the body's rules, before any transaction (422, nothing stored).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import AdminPrincipal, AdminRole, require_admin_roles
from app.modules.claims.interface import (
    AttemptIn,
    Change,
    ClaimPatchIn,
    admin_update,
    call_queue,
    claim_json,
    current_view,
    log_attempt,
    queue_json,
    stored_json,
    with_personal,
)
from app.shared.config import settings_of
from app.shared.db import db_now_ms, engine_of, snapshot, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute
from app.shared.logging import get_logger
from app.shared.photo_urls import public_photo_problem
from app.shared.schemas import DropIdPath

log = get_logger("admin.claims")
router = APIRouter(prefix="/admin", tags=["admin"], route_class=JsonRoute)

CallDesk = Annotated[AdminPrincipal, Depends(require_admin_roles(AdminRole.OPS, AdminRole.SUPPORT))]
OpsOnly = Annotated[AdminPrincipal, Depends(require_admin_roles(AdminRole.OPS))]


@router.get("/claims")
async def claims_queue(request: Request, admin: CallDesk) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        now = await db_now_ms(conn)
        rows = await call_queue(conn, now)
    # not audited (B10 security review L6): a read changes nothing, and agents poll the queue, which would
    # queue every engine and admin write behind the global audit lock. The log line says who read how many.
    log.info("admin.claims_queue_read", admin_id=str(admin.admin_id), rows=len(rows))  # no phone, no name
    return JSONResponse([queue_json(r) for r in rows])


@router.post("/claims/{dropId}/attempts")
async def post_attempt(
    request: Request, drop_id: DropIdPath, body: AttemptIn, key: IdempotencyKey, admin: CallDesk
) -> JSONResponse:
    req_hash = request_hash(
        "POST", f"/admin/claims/{drop_id}/attempts", body.model_dump(mode="json", by_alias=True)
    )
    push = settings_of(request).push_mode != "none"
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            again = with_personal(stored.body, await current_view(conn, drop_id))
            return JSONResponse(again, status_code=stored.status_code)
        change = await log_attempt(
            conn, admin.admin_id, drop_id, body.outcome, body.note, push_available=push
        )
        return await _finish(request, conn, admin, key, req_hash, drop_id, change)


@router.patch("/claims/{dropId}")
async def patch_claim(
    request: Request, drop_id: DropIdPath, body: ClaimPatchIn, key: IdempotencyKey, admin: OpsOnly
) -> JSONResponse:
    if body.public_photo_url is not None:  # B23c: the body's last rule, which needs the settings
        problem = public_photo_problem(body.public_photo_url, settings_of(request).media_host)
        if problem is not None:
            error = {"loc": ["body", "publicPhotoUrl"], "msg": problem, "type": "value_error"}
            raise ProblemError(ErrorCode.VALIDATION, 422, "Request validation failed", errors=[error])
    req_hash = request_hash("PATCH", f"/admin/claims/{drop_id}", body.hashed())
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            again = with_personal(stored.body, await current_view(conn, drop_id))
            return JSONResponse(again, status_code=stored.status_code)
        change = await admin_update(conn, admin.admin_id, drop_id, body.command())
        return await _finish(request, conn, admin, key, req_hash, drop_id, change)


async def _finish(
    request: Request,
    conn: AsyncConnection,
    admin: AdminPrincipal,
    key: str,
    req_hash: bytes,
    drop_id: uuid.UUID,
    change: Change,
) -> JSONResponse:
    out = claim_json(change.view, settings_of(request).support_phone)
    await store(conn, admin.admin_id, key, req_hash, 200, stored_json(out), scope="admin")
    if change.audit is not None:
        await audit_write(
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action=change.audit.action,
            entity="claim",
            entity_id=drop_id,
            data=change.audit.data,
        )
    return JSONResponse(out)
