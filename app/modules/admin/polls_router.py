"""`/v1/admin/polls` (B34a): make, open and close a poll; list the polls with their results.

Included by `router.py` (the admin surface only, as every `/v1/admin/*` route: ADR-017). Roles ADMIN and OPS
for all four, one admin (spec §5).

Writes: one transaction each, key lock (`lock_key_nowait`: a same-key request while one runs answers 503 at
once) → replay → `modules/polls` (create: the database clock against `endsAt`; open and close: the poll row
`FOR UPDATE`, then the database clock) → store → audit rows **last** (the global audit lock). The audit rows
carry counts, times and statuses: no text (not the title, not a label: the log is permanent, as
`product.created`), no vote and no user (plan D9). No money, no drop, no deadline of a drop.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.hashchain import iso_ms
from app.modules.admin.schemas import AdminPollCreateIn, AdminPollOut, admin_poll_out
from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import AdminPrincipal, AdminRole, require_admin_roles
from app.modules.polls.interface import Poll, close_poll, create, newest, open_poll
from app.shared.db import db_now_ms, engine_of, snapshot, tx
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute

router = APIRouter(tags=["admin"], route_class=JsonRoute)  # `router.py` adds the `/admin` prefix

PollAdmin = Annotated[AdminPrincipal, Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.OPS))]
PollIdPath = Annotated[uuid.UUID, Path(alias="pollId")]


async def _audit(
    conn: AsyncConnection, admin: AdminPrincipal, action: str, poll: Poll, data: dict[str, Any]
) -> None:
    await audit_write(
        conn,
        actor_type="ADMIN",
        actor_id=admin.admin_id,
        action=action,
        entity="poll",
        entity_id=poll.id,
        data=data,
    )


def _closed_data(poll: Poll, *, from_status: str, ended: bool) -> dict[str, Any]:
    if poll.closed_at is None:  # pragma: no cover - 0026: a CLOSED poll has `closed_at`
        raise RuntimeError("a closed poll without closed_at")
    return {
        "closedAt": iso_ms(poll.closed_at),
        "totalVotes": poll.total_votes,
        "fromStatus": from_status,
        "ended": ended,
    }


@router.post("/polls", status_code=201, response_model=AdminPollOut)
async def create_poll(
    request: Request, body: AdminPollCreateIn, key: IdempotencyKey, admin: PollAdmin
) -> JSONResponse:
    req_hash = request_hash("POST", "/admin/polls", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        poll = await create(conn, body.spec(), admin.admin_id)
        out = admin_poll_out(poll, poll.created_at)
        await store(conn, admin.admin_id, key, req_hash, 201, out, scope="admin")
        await _audit(
            conn,
            admin,
            "poll.created",
            poll,
            {
                "optionCount": len(poll.options),
                "opensAt": iso_ms(poll.opens_at),
                "endsAt": iso_ms(poll.ends_at),
            },
        )
    return JSONResponse(out, status_code=201)


@router.post("/polls/{pollId}/open", response_model=AdminPollOut)
async def open_one(
    request: Request, poll_id: PollIdPath, key: IdempotencyKey, admin: PollAdmin
) -> JSONResponse:
    req_hash = request_hash("POST", "/admin/polls/{pollId}/open", {"pollId": str(poll_id)})
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        opened = await open_poll(conn, poll_id)
        out = admin_poll_out(opened.poll, opened.now)
        await store(conn, admin.admin_id, key, req_hash, 200, out, scope="admin")
        for ended in opened.ended:  # plan D5: an OPEN poll past its end, closed first
            await _audit(
                conn, admin, "poll.closed", ended, _closed_data(ended, from_status="OPEN", ended=True)
            )
        poll = opened.poll
        await _audit(
            conn,
            admin,
            "poll.opened",
            poll,
            {"opensAt": iso_ms(poll.opens_at), "endsAt": iso_ms(poll.ends_at)},
        )
    return JSONResponse(out)


@router.post("/polls/{pollId}/close", response_model=AdminPollOut)
async def close_one(
    request: Request, poll_id: PollIdPath, key: IdempotencyKey, admin: PollAdmin
) -> JSONResponse:
    req_hash = request_hash("POST", "/admin/polls/{pollId}/close", {"pollId": str(poll_id)})
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        closed = await close_poll(conn, poll_id)
        out = admin_poll_out(closed.poll, closed.now)
        await store(conn, admin.admin_id, key, req_hash, 200, out, scope="admin")
        poll = closed.poll
        ended = closed.from_status == "OPEN" and poll.closed_at == poll.ends_at
        await _audit(
            conn, admin, "poll.closed", poll, _closed_data(poll, from_status=closed.from_status, ended=ended)
        )
    return JSONResponse(out)


@router.get("/polls", response_model=list[AdminPollOut])
async def list_polls(request: Request, admin: PollAdmin) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        polls = await newest(conn)
        now = await db_now_ms(conn)
    return JSONResponse([admin_poll_out(p, now) for p in polls])
