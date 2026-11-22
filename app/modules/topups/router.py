"""`/wallet/topups*`, `/wallet/returns*` and telebirr's webhooks (contract 0.7.0).

The wallet writes are consent-gated, rate limited per user and need an Idempotency-Key. The webhooks have
no session, consent or key: the signature is their authentication, and only bodies that **don't** verify
are rate limited (plan D18), so a burst of telebirr's own notifies is never turned away.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse, Response

from app.core.money import Santim
from app.modules.auth.interface import ConsentedUserDep, CurrentUserDep
from app.modules.topups import returns, service, webhooks
from app.modules.topups.schemas import (
    ReturnAcceptedOut,
    ReturnIn,
    TopupIn,
    TopupOrderOut,
    WalletReturnOut,
)
from app.shared.config import settings_of
from app.shared.db import engine_of, snapshot, tx
from app.shared.idempotency import IdempotencyKey, request_hash
from app.shared.ports import TelebirrPort, get_telebirr
from app.shared.ratelimit import InFlightCap, client_ip, enforce, limits_of

router = APIRouter()

Telebirr = Annotated[TelebirrPort, Depends(get_telebirr)]
OrderIdPath = Annotated[uuid.UUID, Path(alias="orderId")]
ReturnIdPath = Annotated[uuid.UUID, Path(alias="returnId")]


@router.post("/wallet/topups", status_code=201, response_model=TopupOrderOut, tags=["wallet"])
async def create_topup(
    request: Request, body: TopupIn, key: IdempotencyKey, user: ConsentedUserDep, telebirr: Telebirr
) -> JSONResponse:
    await enforce(request, limits_of(request).topups, str(user.user_id))
    cap = getattr(request.app.state, "topup_in_flight", None)
    if not isinstance(cap, InFlightCap):  # pragma: no cover - set by create_app's lifespan
        raise RuntimeError("app.state.topup_in_flight is not set")
    cmd = service.TopupCommand(
        user_id=user.user_id,
        amount_santim=Santim(body.amount_santim),
        key=key.lower(),
        request_hash=request_hash("POST", "/wallet/topups", body.model_dump(mode="json", by_alias=True)),
        notify_url=settings_of(request).telebirr_notify_url,
    )
    result = await service.create_topup(engine_of(request), telebirr, cmd, call_slot=cap.slot)
    return JSONResponse(result.body, status_code=result.status_code)


@router.get("/wallet/topups/{orderId}", response_model=TopupOrderOut, tags=["wallet"])
async def get_topup(request: Request, order_id: OrderIdPath, user: CurrentUserDep) -> TopupOrderOut:
    async with snapshot(engine_of(request)) as conn:
        return await service.get_topup(conn, user.user_id, order_id)


@router.post("/wallet/returns", status_code=202, response_model=ReturnAcceptedOut, tags=["wallet"])
async def create_return(
    request: Request, body: ReturnIn, key: IdempotencyKey, user: ConsentedUserDep
) -> JSONResponse:
    await enforce(request, limits_of(request).returns, str(user.user_id))
    req_hash = request_hash("POST", "/wallet/returns", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
        result = await returns.create_return(
            conn, user.user_id, Santim(body.amount_santim), key.lower(), req_hash
        )
    return JSONResponse(result.body, status_code=result.status_code)


@router.get("/wallet/returns/{returnId}", response_model=WalletReturnOut, tags=["wallet"])
async def get_return(request: Request, return_id: ReturnIdPath, user: CurrentUserDep) -> WalletReturnOut:
    async with snapshot(engine_of(request)) as conn:
        return await returns.get_return(conn, user.user_id, return_id)


@router.post("/webhooks/telebirr/payment", response_class=Response, tags=["webhooks"])
async def telebirr_payment_notify(request: Request, telebirr: Telebirr) -> Response:
    notify = await webhooks.read_notify(request, telebirr, settings_of(request).webhook_max_body_bytes)
    if not notify.signed:
        await enforce(request, limits_of(request).webhook_invalid_ip, client_ip(request))
    await webhooks.payment_notify(engine_of(request), notify)
    return Response(status_code=200)


@router.post("/webhooks/telebirr/refund", response_class=Response, tags=["webhooks"])
async def telebirr_refund_notify(request: Request, telebirr: Telebirr) -> Response:
    notify = await webhooks.read_notify(request, telebirr, settings_of(request).webhook_max_body_bytes)
    if not notify.signed:
        await enforce(request, limits_of(request).webhook_invalid_ip, client_ip(request))
    await webhooks.refund_notify(engine_of(request), notify)
    return Response(status_code=200)
