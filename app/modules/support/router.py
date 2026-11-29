"""`POST /support/cases` (B11, F6): consent-gated, rate limited per user (`support`), then one transaction:
Idempotency-Key lock, never waited for (`lock_key_nowait`, B21e: 503 at once while a same-key request runs) →
replay → the checks and the insert → store the response. The stored response holds the
case id and time only (the key tables are append-only and keep no personal data)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.modules.auth.interface import ConsentedUserDep
from app.modules.support import service
from app.modules.support.schemas import SupportCaseIn
from app.shared.db import engine_of, tx
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import enforce, limits_of

router = APIRouter(tags=["support"], route_class=JsonRoute)


@router.post("/support/cases", status_code=201)
async def create_case(
    request: Request, body: SupportCaseIn, key: IdempotencyKey, user: ConsentedUserDep
) -> JSONResponse:
    await enforce(request, limits_of(request).support, str(user.user_id))  # before any tx (ADR-011)
    req_hash = request_hash("POST", "/support/cases", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, user.user_id, key)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        out = await service.create_case(conn, user.user_id, body)
        await store(conn, user.user_id, key, req_hash, 201, out)
    return JSONResponse(out, status_code=201)
