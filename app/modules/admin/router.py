"""`/v1/admin/drops` (create, list), `/v1/admin/drops/{dropId}/{action}` (publish, and B07's two-admin
pause / resume / cancel) and `/v1/admin/drops/{dropId}/postpone` (B25: two admins, a new start); B29's
`/v1/admin/products` come from `products_router.py`, included at the end.

Reached only through the admin ingress (VPN/IP allowlist, admin identity proxy with TOTP 2FA; ADR-010). Every
route checks the admin token and the role (PRD §8):

| Route | Roles |
|---|---|
| create, publish, pause, resume, cancel, postpone | ADMIN, OPS |
| list | ADMIN, OPS, FINANCE, COMPLIANCE |

Writes: Idempotency-Key in the admin scope, one request per key at a time (`lock_key_nowait`, B21e: a
same-key request while one runs answers 503 at once), stored with the response, and an audit row written
**last** (it takes the global audit lock).

Pause / resume / cancel (ADR-013): without `approvalId` the command is a request → 202 `AdminApproval`;
another admin sends the same command with that `approvalId` → it is approved and applied in one transaction
(drop `FOR UPDATE` → approval `FOR UPDATE` → the change, its refunds and events → the audit row) → 200.

Postpone (B25, ADR-013's amendment): the same two steps on its own path, with `startAt` in the request; the
approver sends the same `startAt` (else 422) and any other admin may approve (no creator rule: the owner,
1 Dec 2026). The approval re-checks the drop and the new start on the database clock after both locks, moves
the start, writes every registrant's notices and the outbox `postponed`, then the audit row. No money moves.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import from_ms, to_ms
from app.core.hashchain import iso_ms
from app.modules.admin.polls_router import router as polls_router
from app.modules.admin.products_router import router as products_router
from app.modules.admin.schemas import (
    AdminActionIn,
    AdminDropCreateIn,
    AdminDropRowOut,
    AdminPostponeIn,
    admin_row,
    approval_out,
)
from app.modules.approvals.interface import (
    check_approval,
    lock_for_approval,
    mark_approved,
    pending_for_drops,
    request_command,
)
from app.modules.audit.interface import actors_of
from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import AdminPrincipal, AdminRole, require_admin_roles
from app.modules.drops.interface import (
    DropDetailOut,
    DropView,
    admin_view,
    check_postpone_start,
    create_draft,
    detail_out,
    list_all,
    lock_for_publish,
    peek_for_command,
    publish,
    specs_in_admin_order,
    to_json,
)
from app.modules.lifecycle.interface import (
    CommandContext,
    apply_command,
    command_problem,
    postpone,
    postpone_problem,
    write_command_audit,
)
from app.modules.lifecycle.interface import lock as lock_drop
from app.modules.notifications.interface import postpone_notices
from app.modules.registrations.interface import admin_stats
from app.shared.config import settings_of
from app.shared.db import LIFECYCLE_LOCK_TIMEOUT_MS, db_now_ms, engine_of, snapshot, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute
from app.shared.schemas import DropIdPath

router = APIRouter(prefix="/admin", tags=["admin"], route_class=JsonRoute)

SchedulerAdmin = Annotated[AdminPrincipal, Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.OPS))]
ViewerAdmin = Annotated[
    AdminPrincipal,
    Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.OPS, AdminRole.FINANCE, AdminRole.COMPLIANCE)),
]
Action = Literal["publish", "pause", "resume", "cancel"]
# PRD §8: "nobody can both schedule a drop and approve its cancellation" (B07 plan D9, D29). Scheduling is the
# scheduler form (PRD §8 "Drop scheduler"): creating the drop. Its publisher may approve, so two admins can
# always cancel a drop (the creator requests, the other approves); barring the publisher too left no way to
# cancel it when two admins split creating and publishing.
SCHEDULING_ACTIONS = ("drop.created",)


def _created_audit(view: DropView) -> dict[str, Any]:
    """Ids, times, santim and the phase kinds only (no PII; `audit.write` refuses anything the redaction would
    change). B26c: the kinds as stored (`phases` keeps its `[[fromS,resetS],…]`), and no `maxDurationS` or
    `minRegistrations` (admin create takes neither)."""
    return {
        "productId": str(view.product.id),
        "startAt": iso_ms(view.start_at),
        "registrationOpensAt": iso_ms(view.registration_opens_at),
        "entryFeeSantim": int(view.entry_fee_santim),
        "ladderSantim": [int(f) for f in view.ladder],
        "phases": [[p.from_s, p.reset_s] for p in view.phases],
        "phaseKinds": list(view.phase_kinds or ()),
    }


def stored_drop_answer(body: Any) -> Any:
    """A `POST /admin/drops` replay's body (B36 contract-keeper MINOR 1): one stored before 0.13.45 has no
    `joinedLastHour`, now required; the drop was a DRAFT then, which no one can join: 0."""
    if isinstance(body, dict) and "joinedLastHour" not in body:
        return {**body, "joinedLastHour": 0}
    return body


async def _replayed_drop(conn: AsyncConnection, body: Any) -> Any:
    """`stored_drop_answer`, with the product's `specs` in the admin's order again (jsonb kept none: B36
    contract-keeper MINOR 2)."""
    body = stored_drop_answer(body)
    if isinstance(body, dict) and "product" in body:
        body = {**body, "product": await specs_in_admin_order(conn, body["product"])}
    return body


async def _row(conn: AsyncConnection, view: DropView, now: datetime) -> dict[str, Any]:
    stats = (await admin_stats(conn, [view.id]))[view.id]
    pending = (await pending_for_drops(conn, [view.id], now))[view.id]
    return admin_row(view, *stats, pending)


@router.post("/drops", status_code=201, response_model=DropDetailOut)
async def create_drop(
    request: Request, body: AdminDropCreateIn, key: IdempotencyKey, admin: SchedulerAdmin
) -> JSONResponse:
    req_hash = request_hash("POST", "/admin/drops", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(await _replayed_drop(conn, stored.body), status_code=stored.status_code)
        now = await db_now_ms(conn)
        view = await create_draft(conn, body.spec(), now, lead_ms=settings_of(request).min_start_lead_ms)
        out = to_json(
            detail_out(view, 0, {}, now=now, joined_last_hour=0)
        )  # a DRAFT: `joinOpen` false, no joins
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
        ids = [v.id for v in views]
        stats = await admin_stats(conn, ids)
        pending = await pending_for_drops(conn, ids, await db_now_ms(conn))
    return JSONResponse([admin_row(v, *stats[v.id], pending[v.id]) for v in views])


# B25: registered before `/{action}`, which would answer this path 422 (its `action` is a closed Literal)
@router.post("/drops/{dropId}/postpone", response_model=AdminDropRowOut)
async def postpone_drop(
    request: Request, drop_id: DropIdPath, body: AdminPostponeIn, key: IdempotencyKey, admin: SchedulerAdmin
) -> JSONResponse:
    req_hash = request_hash(
        "POST", f"/admin/drops/{drop_id}/postpone", body.model_dump(mode="json", by_alias=True)
    )
    start_at = from_ms(to_ms(body.start_at))  # to the millisecond, as admin create (plan D9)
    if body.approval_id is None:
        return await _request_postpone(request, drop_id, body, start_at, key, admin, req_hash)
    return await _approve_postpone(request, drop_id, body, start_at, key, admin, req_hash, body.approval_id)


async def _request_postpone(
    request: Request,
    drop_id: uuid.UUID,
    body: AdminPostponeIn,
    start_at: datetime,
    key: str,
    admin: AdminPrincipal,
    req_hash: bytes,
) -> JSONResponse:
    """The first admin: a PENDING postpone with its start; nothing about the drop changes yet. Checked
    unlocked on the DB clock (the approval checks everything again under the drop's lock)."""
    ttl = timedelta(seconds=settings_of(request).admin_approval_ttl_s)
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        peek = await peek_for_command(conn, drop_id)
        problem = postpone_problem(peek.status, peek.start_at, peek.now)
        if problem is not None:
            raise problem
        lead_ms = settings_of(request).min_start_lead_ms  # B25e: the server's start lead
        check_postpone_start(peek.start_at, peek.registration_opens_at, start_at, peek.now, lead_ms=lead_ms)
        approval = await request_command(
            conn,
            "postpone",
            drop_id,
            reason=body.reason,
            requested_by=admin.admin_id,
            now=peek.now,
            ttl=ttl,
            start_at=start_at,
        )
        out = approval_out(approval)
        await store(conn, admin.admin_id, key, req_hash, 202, out, scope="admin")
        await audit_write(
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action="approval.requested",
            entity="drop",
            entity_id=drop_id,
            data={
                "command": "postpone",
                "approvalId": str(approval.id),
                "reason": body.reason,
                "expiresAt": iso_ms(approval.expires_at),
                "startAt": iso_ms(start_at),
                "previousStartAt": iso_ms(peek.start_at),
            },
        )
    return JSONResponse(out, status_code=202)


async def _approve_postpone(
    request: Request,
    drop_id: uuid.UUID,
    body: AdminPostponeIn,
    start_at: datetime,
    key: str,
    admin: AdminPrincipal,
    req_hash: bytes,
    approval_id: uuid.UUID,
) -> JSONResponse:
    """The second admin: approve and apply in one transaction (ADR-013's amendment). Lock order: the key,
    then drops `FOR UPDATE`, then the approval `FOR UPDATE`, then the DB clock. The approver applies the
    requested start, never another (422). Any refusal rolls it all back and leaves the request PENDING."""
    push = settings_of(request).push_mode != "none"
    async with tx(engine_of(request), lock_timeout_ms=LIFECYCLE_LOCK_TIMEOUT_MS) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        drop = await lock_drop(conn, drop_id)  # drops FOR UPDATE first (rule 3), then the approval
        locked = await lock_for_approval(conn, approval_id)
        now = await db_now_ms(conn)  # after both locks (rule 2): the raw clock (plan D11)
        approval = check_approval(
            locked, command="postpone", drop_id=drop_id, approver=admin.admin_id, now=now
        )
        requested = approval.start_at  # 0023 keeps it unchanged: the start this approval applies
        if requested is None or to_ms(requested) != to_ms(start_at):
            detail = "approve the start that was requested: send the request's startAt"
            raise ProblemError(
                ErrorCode.VALIDATION,
                422,
                detail,
                errors=[{"loc": ["body", "startAt"], "msg": detail, "type": "approval.start_at"}],
            )
        # re-checked first (409 / 422; B25e: the server's start lead, as at the request), then applied
        result = await postpone(conn, drop, now, requested, lead_ms=settings_of(request).min_start_lead_ms)
        await mark_approved(conn, approval, approver=admin.admin_id, note=body.reason, now=now)
        ctx = CommandContext(approval.id, approval.requested_by, admin.admin_id, approval.reason, body.reason)
        told = await postpone_notices(
            conn,
            drop_id,
            ref_id=approval.id,
            start_at=requested,
            previous_start_at=drop.start_at,
            now=now,
            push_available=push,
        )
        out = await _row(conn, await admin_view(conn, drop_id), now)
        await store(conn, admin.admin_id, key, req_hash, 200, out, scope="admin")
        audit = {
            **result.audit_data,
            "registrations": told.players,
            "notices": told.queued,
            "inbox": told.inbox,
        }
        await write_command_audit(
            conn, drop_id, ctx, replace(result, audit_data=audit)
        )  # last: the audit lock
    return JSONResponse(out)


@router.post("/drops/{dropId}/{action}", response_model=AdminDropRowOut)
async def drop_command(
    request: Request,
    drop_id: DropIdPath,
    action: Annotated[Action, Path()],
    body: AdminActionIn,
    key: IdempotencyKey,
    admin: SchedulerAdmin,
) -> JSONResponse:
    req_hash = request_hash(
        "POST", f"/admin/drops/{drop_id}/{action}", body.model_dump(mode="json", by_alias=True)
    )
    if action == "publish":
        return await _publish(request, drop_id, body, key, admin, req_hash)
    if body.approval_id is None:
        return await _request(request, drop_id, action, body, key, admin, req_hash)
    return await _approve(request, drop_id, action, body, key, admin, req_hash, body.approval_id)


async def _publish(
    request: Request,
    drop_id: uuid.UUID,
    body: AdminActionIn,
    key: str,
    admin: AdminPrincipal,
    req_hash: bytes,
) -> JSONResponse:
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        locked = await lock_for_publish(conn, drop_id)  # drops FOR UPDATE (rule 3)
        now = await db_now_ms(conn)  # the DB clock after the lock
        view = await publish(conn, locked, now, lead_ms=settings_of(request).min_start_lead_ms)
        out = await _row(conn, view, now)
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


async def _request(
    request: Request,
    drop_id: uuid.UUID,
    action: str,
    body: AdminActionIn,
    key: str,
    admin: AdminPrincipal,
    req_hash: bytes,
) -> JSONResponse:
    """The first admin: a PENDING approval record; nothing about the drop changes yet."""
    ttl = timedelta(seconds=settings_of(request).admin_approval_ttl_s)
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        peek = await peek_for_command(conn, drop_id)  # unlocked; the approval re-checks under the lock
        problem = command_problem(action, peek.status, peek.now, peek.deadline_at)
        if problem is not None:
            raise problem
        approval = await request_command(
            conn, action, drop_id, reason=body.reason, requested_by=admin.admin_id, now=peek.now, ttl=ttl
        )
        out = approval_out(approval)
        await store(conn, admin.admin_id, key, req_hash, 202, out, scope="admin")
        await audit_write(
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action="approval.requested",
            entity="drop",
            entity_id=drop_id,
            data={
                "command": action,
                "approvalId": str(approval.id),
                "reason": body.reason,
                "expiresAt": iso_ms(approval.expires_at),
            },
        )
    return JSONResponse(out, status_code=202)


async def _approve(
    request: Request,
    drop_id: uuid.UUID,
    action: str,
    body: AdminActionIn,
    key: str,
    admin: AdminPrincipal,
    req_hash: bytes,
    approval_id: uuid.UUID,
) -> JSONResponse:
    """The second admin: approve and apply, in one transaction (plan D8). Any refusal rolls it all back and
    leaves the request PENDING."""
    async with tx(engine_of(request), lock_timeout_ms=LIFECYCLE_LOCK_TIMEOUT_MS) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        drop = await lock_drop(conn, drop_id)  # drops FOR UPDATE first (rule 3), then the approval
        locked = await lock_for_approval(conn, approval_id)
        now = await db_now_ms(conn)  # after both locks (rule 2): a wait on either can't make it stale
        approval = check_approval(
            locked,
            command=action,
            drop_id=drop_id,
            approver=admin.admin_id,
            now=now,
        )
        if action == "cancel" and admin.admin_id in await actors_of(
            conn, "drop", drop_id, SCHEDULING_ACTIONS
        ):
            raise ProblemError(
                ErrorCode.NEEDS_APPROVAL,
                409,
                "you created this drop: another admin must approve its cancellation",
            )
        await mark_approved(conn, approval, approver=admin.admin_id, note=body.reason, now=now)
        ctx = CommandContext(approval.id, approval.requested_by, admin.admin_id, approval.reason, body.reason)
        result = await apply_command(conn, action, drop, now, ctx)
        out = await _row(conn, await admin_view(conn, drop_id), now)
        await store(conn, admin.admin_id, key, req_hash, 200, out, scope="admin")
        await write_command_audit(conn, drop_id, ctx, result)  # last: the global audit lock
    return JSONResponse(out)


# B29: the catalogue's routes (`products_router.py`) under this router's `/admin` prefix, so `api.py` (a perf
# path) needs no change. Their paths don't overlap the drop routes above.
router.include_router(products_router)
router.include_router(polls_router)  # B34a
