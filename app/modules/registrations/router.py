"""`POST`/`DELETE /drops/{dropId}/registrations` (join, leave) and `GET /drops/{dropId}/me`.

Writes are consent-gated (`ConsentedUserDep`) and need an Idempotency-Key. The request hash uses the
**concrete** path, so one key sent for two drops is "a different request" (422), never a replay of the other.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from app.modules.auth.interface import ConsentedUserDep, CurrentUserDep
from app.modules.registrations import service
from app.modules.registrations.schemas import JoinResultOut, MyDropStateOut
from app.shared.db import engine_of, snapshot, tx
from app.shared.idempotency import IdempotencyKey, request_hash
from app.shared.schemas import DropIdPath

router = APIRouter(tags=["drops"])


@router.post(
    "/drops/{dropId}/registrations",
    status_code=201,
    response_model=JoinResultOut,
    responses={200: {"model": JoinResultOut, "description": "ALREADY_JOINED"}},
)
async def join(
    request: Request, drop_id: DropIdPath, key: IdempotencyKey, user: ConsentedUserDep
) -> JSONResponse:
    req_hash = request_hash("POST", f"/drops/{drop_id}/registrations", None)
    async with tx(engine_of(request)) as conn:
        result = await service.join(conn, user.user_id, drop_id, key, req_hash)
    return JSONResponse(result.body, status_code=result.status_code)


@router.delete("/drops/{dropId}/registrations", status_code=204, response_class=Response)
async def leave(
    request: Request, drop_id: DropIdPath, key: IdempotencyKey, user: ConsentedUserDep
) -> Response:
    req_hash = request_hash("DELETE", f"/drops/{drop_id}/registrations", None)
    async with tx(engine_of(request)) as conn:
        result = await service.leave(conn, user.user_id, drop_id, key, req_hash)
    return Response(status_code=result.status_code)


@router.get("/drops/{dropId}/me", response_model=MyDropStateOut)
async def my_drop_state(request: Request, drop_id: DropIdPath, user: CurrentUserDep) -> MyDropStateOut:
    async with snapshot(engine_of(request)) as conn:
        state = await service.my_state(conn, user.user_id, drop_id)
    return MyDropStateOut.of(state)
