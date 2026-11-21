"""`/v1/admin/drops` (create, list) and `/v1/admin/drops/{dropId}/{action}` (publish; the rest is B07).

Reached only through the admin ingress (VPN/IP allowlist, admin identity proxy with TOTP 2FA; ADR-010). Every
route checks the admin token and the role (PRD §8):

| Route | Roles |
|---|---|
| create, publish | ADMIN, OPS |
| list | ADMIN, OPS, FINANCE, COMPLIANCE |

Writes: Idempotency-Key in the admin scope, serialised per key (`lock_key`), stored with the response, and an
audit row written **last** (it takes the global audit lock).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse

from app.core.hashchain import iso_ms
from app.modules.admin.schemas import AdminActionIn, AdminDropCreateIn, AdminDropRowOut, admin_row
from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import AdminPrincipal, AdminRole, require_admin_roles
from app.modules.drops.interface import (
    DropDetailOut,
    DropView,
    create_draft,
    detail_out,
    list_all,
    lock_for_publish,
    publish,
    to_json,
)
from app.modules.registrations.interface import admin_stats
from app.shared.db import db_now_ms, engine_of, snapshot, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import IdempotencyKey, lock_key, replay, request_hash, store
from app.shared.schemas import DropIdPath

router = APIRouter(prefix="/admin", tags=["admin"])

SchedulerAdmin = Annotated[AdminPrincipal, Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.OPS))]
ViewerAdmin = Annotated[
    AdminPrincipal,
    Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.OPS, AdminRole.FINANCE, AdminRole.COMPLIANCE)),
]
Action = Literal["publish", "pause", "resume", "cancel"]


def _created_audit(view: DropView) -> dict[str, Any]:
    """Ids, times and santim only (no PII; `audit.write` refuses anything the redaction would change)."""
    return {
        "productId": str(view.product.id),
        "startAt": iso_ms(view.start_at),
        "registrationOpensAt": iso_ms(view.registration_opens_at),
        "entryFeeSantim": int(view.entry_fee_santim),
        "ladderSantim": [int(f) for f in view.ladder],
        "phases": [[p.from_s, p.reset_s] for p in view.phases],
        "maxDurationS": view.max_duration_s,
        "minRegistrations": view.min_registrations,
    }


@router.post("/drops", status_code=201, response_model=DropDetailOut)
async def create_drop(
    request: Request, body: AdminDropCreateIn, key: IdempotencyKey, admin: SchedulerAdmin
) -> JSONResponse:
    req_hash = request_hash("POST", "/admin/drops", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
        await lock_key(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        view = await create_draft(conn, body.spec(), await db_now_ms(conn))
        out = to_json(detail_out(view, 0, {}))
        await store(conn, admin.admin_id, key, req_hash, 201, out, scope="admin")
        await audit_write(
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action="drop.created",
            entity="drop",
            entity_id=view.id,
            data=_created_audit(view),
        )
    return JSONResponse(out, status_code=201)


@router.get("/drops", response_model=list[AdminDropRowOut])
async def list_drops(request: Request, admin: ViewerAdmin) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        views = await list_all(conn)
        stats = await admin_stats(conn, [v.id for v in views])
    return JSONResponse([admin_row(v, *stats[v.id]) for v in views])


@router.post("/drops/{dropId}/{action}", response_model=AdminDropRowOut)
async def drop_command(
    request: Request,
    drop_id: DropIdPath,
    action: Annotated[Action, Path()],
    body: AdminActionIn,
    key: IdempotencyKey,
    admin: SchedulerAdmin,
) -> JSONResponse:
    if action != "publish":
        raise ProblemError(
            ErrorCode.VALIDATION,
            422,
            f"{action} is not available yet (B07)",
            errors=[{"loc": ["path", "action"], "msg": "not available yet", "type": "not_implemented"}],
        )
    req_hash = request_hash(
        "POST", f"/admin/drops/{drop_id}/publish", body.model_dump(mode="json", by_alias=True)
    )
    async with tx(engine_of(request)) as conn:
        await lock_key(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        locked = await lock_for_publish(conn, drop_id)  # drops FOR UPDATE (rule 3)
        view = await publish(conn, locked, await db_now_ms(conn))  # the DB clock after the lock
        out = admin_row(view, *(await admin_stats(conn, [view.id]))[view.id])
        await store(conn, admin.admin_id, key, req_hash, 200, out, scope="admin")
        await audit_write(
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action="drop.published",
            entity="drop",
            entity_id=view.id,
            data={"reason": body.reason, "startAt": iso_ms(view.start_at)},
        )
    return JSONResponse(out)
