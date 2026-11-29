"""`PUT /me/limits` and `POST /me/break` (consent-gated, Idempotency-Key, `user_limits FOR UPDATE`).

Order inside the transaction: the key's lock without waiting (`lock_key_nowait`, B21e: a same-key request
still running → 503 at once) → lock `user_limits` → replay check → change → store the response → audit last.
Before it, the per-user `/me/*` write limit (B06).

**Safer play off** (B20c, ADR-021 §3: `SAFER_PLAY_ENABLED`, read from the app's settings): the key's lock → a
replay of a response stored while it was on (rule 5) → else 409 `FLAG_OFF`. It never reaches `lock_limits`,
which creates the `user_limits` row: a refused request changes and stores nothing and takes no row lock.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.money import Santim
from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import ConsentedUserDep
from app.modules.limits import service
from app.modules.limits.schemas import BreakIn, BreakOut, LimitsIn, LimitsOut
from app.shared.config import settings_of
from app.shared.db import db_now_ms, engine_of, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import enforce, limits_of

router = APIRouter(tags=["me"], route_class=JsonRoute)
SWITCHED_OFF = "safer play is switched off"  # B20c: the 409's detail (GET /config flags.saferPlay)


def _replayed(status: int, body: Any) -> JSONResponse:
    return JSONResponse(body, status_code=status)


async def _switched_off(conn: AsyncConnection, user_id: uuid.UUID, key: str, req_hash: bytes) -> JSONResponse:
    """B20c, under the key's lock: a response stored while safer play was on, else 409 `FLAG_OFF` (rolls back:
    nothing written). Never `lock_limits`, which would create the `user_limits` row."""
    stored = await replay(conn, user_id, key, req_hash)
    if stored is None:
        raise ProblemError(ErrorCode.FLAG_OFF, 409, SWITCHED_OFF)
    return _replayed(stored.status_code, stored.body)


@router.put("/me/limits", response_model=LimitsOut)
async def put_limits(
    request: Request, body: LimitsIn, key: IdempotencyKey, user: ConsentedUserDep
) -> LimitsOut | JSONResponse:
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # B06: before any tx
    req_hash = request_hash(
        "PUT", "/me/limits", body.model_dump(mode="json", by_alias=True, exclude_unset=True)
    )
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, user.user_id, key)  # B21e: the key first, before `user_limits`
        if not settings_of(request).safer_play_enabled:  # B20c
            return await _switched_off(conn, user.user_id, key, req_hash)
        await service.lock_limits(conn, user.user_id)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return _replayed(stored.status_code, stored.body)
        now = await db_now_ms(conn)
        daily, monthly = body.daily_limit_santim, body.monthly_limit_santim
        _, audit = await service.change_limits(
            conn,
            user.user_id,
            now,
            daily=None if daily is None else Santim(daily),
            monthly=None if monthly is None else Santim(monthly),
        )
        out = LimitsOut.of(await service.limits_view(conn, user.user_id, now))
        await store(conn, user.user_id, key, req_hash, 200, out.model_dump(mode="json", by_alias=True))
        if audit is not None:  # nothing changed → no audit row, no global audit lock
            await audit_write(
                conn,
                actor_type="USER",
                actor_id=user.user_id,
                action=audit.action,
                entity="user_limits",
                entity_id=user.user_id,
                data=audit.data,
            )
    return out


@router.post("/me/break", response_model=BreakOut)
async def post_break(
    request: Request, body: BreakIn, key: IdempotencyKey, user: ConsentedUserDep
) -> BreakOut | JSONResponse:
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # B06: before any tx
    req_hash = request_hash("POST", "/me/break", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, user.user_id, key)  # B21e: the key first, before `user_limits`
        if not settings_of(request).safer_play_enabled:  # B20c
            return await _switched_off(conn, user.user_id, key, req_hash)
        await service.lock_limits(conn, user.user_id)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return _replayed(stored.status_code, stored.body)
        now = await db_now_ms(conn)
        until, audit = await service.take_break(conn, user.user_id, now, body.duration)
        out = BreakOut(break_until=until)
        await store(conn, user.user_id, key, req_hash, 200, out.model_dump(mode="json", by_alias=True))
        if audit is not None:  # nothing changed → no audit row, no global audit lock
            await audit_write(
                conn,
                actor_type="USER",
                actor_id=user.user_id,
                action=audit.action,
                entity="user_limits",
                entity_id=user.user_id,
                data=audit.data,
            )
    return out
