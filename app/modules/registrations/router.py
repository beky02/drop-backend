"""`POST`/`DELETE /drops/{dropId}/registrations` (join, leave) and `GET /drops/{dropId}/me`.

Writes are consent-gated (`ConsentedUserDep`) and need an Idempotency-Key. The request hash uses the
**concrete** path, so one key sent for two drops is "a different request" (422), never a replay of the other.
Join and leave share one per-user rate limit (B06; B05 security review M2), checked before any transaction.
B20a: the join owns its transactions; a busy try of a join holding the drop exclusively takes the drop again,
so each retry first takes another hit of that limit (`may_retry`, as B09l's for bids).

B20b: the join's optional body is the entry-fee tick (`JoinIn`). It isn't part of the request hash (plan D1:
the tick is the account's, not this join's), so a key replays its stored answer with the body or without it.
An empty body is no body; a JSON `null` (which FastAPI would read as no body) is refused like `{}`."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from app.modules.auth.interface import ConsentedUserDep, CurrentUserDep
from app.modules.registrations import service
from app.modules.registrations.schemas import JoinIn, JoinResultOut, MyDropStateOut
from app.shared.config import settings_of
from app.shared.db import engine_of, snapshot, tx
from app.shared.idempotency import IdempotencyKey, request_hash
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import enforce, limiter_of, limits_of
from app.shared.schemas import DropIdPath

router = APIRouter(tags=["drops"], route_class=JsonRoute)


@router.post(
    "/drops/{dropId}/registrations",
    status_code=201,
    response_model=JoinResultOut,
    responses={200: {"model": JoinResultOut, "description": "ALREADY_JOINED"}},
)
async def join(
    request: Request,
    drop_id: DropIdPath,
    key: IdempotencyKey,
    user: ConsentedUserDep,
    body: JoinIn | None = None,
) -> JSONResponse:
    if body is None and await request.body():  # a JSON `null`: "no body" is an empty one (contract, B20b)
        msg = "send {acknowledgeNonRefundable: true} or no body"
        raise RequestValidationError([{"loc": ("body",), "msg": msg, "type": "model_type"}])
    limits, limiter = limits_of(request), limiter_of(request)
    await enforce(request, limits.registrations, str(user.user_id))  # B06: before any tx
    req_hash = request_hash("POST", f"/drops/{drop_id}/registrations", None)  # the body isn't hashed (D1)

    async def may_retry() -> bool:
        """B20a (B09l's rule): every try of an exclusive join takes the drop, so every retry counts too."""
        return (await limiter.hit(limits.registrations, str(user.user_id))).allowed

    result = await service.join(
        engine_of(request),
        user.user_id,
        drop_id,
        key,
        req_hash,
        acknowledge=body is not None,
        may_retry=may_retry,
        safer_play=settings_of(request).safer_play_enabled,  # B20c: off checks no break or limit
        paid_play_allowed=settings_of(request).paid_play_allowed,  # B20d: production, safer play off: no fee
    )
    return JSONResponse(result.body, status_code=result.status_code)


@router.delete("/drops/{dropId}/registrations", status_code=204, response_class=Response)
async def leave(
    request: Request, drop_id: DropIdPath, key: IdempotencyKey, user: ConsentedUserDep
) -> Response:
    await enforce(request, limits_of(request).registrations, str(user.user_id))  # B06: before any tx
    req_hash = request_hash("DELETE", f"/drops/{drop_id}/registrations", None)
    async with tx(engine_of(request)) as conn:
        result = await service.leave(conn, user.user_id, drop_id, key, req_hash)
    return Response(status_code=result.status_code)


@router.get("/drops/{dropId}/me", response_model=MyDropStateOut)
async def my_drop_state(request: Request, drop_id: DropIdPath, user: CurrentUserDep) -> MyDropStateOut:
    async with snapshot(engine_of(request)) as conn:  # B23b: the state and the receipts in one snapshot
        mine = await service.my_drop(conn, user.user_id, drop_id)
    return MyDropStateOut.of(mine)
