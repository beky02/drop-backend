"""`/wallet/topups*`, `/wallet/returns*` and telebirr's webhooks (contract 0.7.0).

The wallet writes are consent-gated, rate limited per user and need an Idempotency-Key. The webhooks have
no session, consent or key: the signature is their authentication, and only what counts as unverified is
rate limited (plan D18; review R6), so a burst of telebirr's own notifies is never turned away.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Final

import sentry_sdk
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
from app.shared.errors import ProblemError
from app.shared.idempotency import IdempotencyKey, request_hash
from app.shared.logging import get_logger
from app.shared.ports import TelebirrPort, get_telebirr
from app.shared.ratelimit import InFlightCap, client_ip, client_site, enforce, limits_of

router = APIRouter()
log = get_logger(__name__)

SPIKE_ALERT: Final = "unverified webhook bodies over their limit"
SPIKE_ALERT_EVERY_S: Final = 600.0  # per process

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
    settings = settings_of(request)
    cmd = service.TopupCommand(
        user_id=user.user_id,
        amount_santim=Santim(body.amount_santim),
        key=key.lower(),
        request_hash=request_hash("POST", "/wallet/topups", body.model_dump(mode="json", by_alias=True)),
        notify_url=settings.telebirr_notify_url,
        limits=service.OrderLimits(settings.topup_new_orders_window_max, settings.topup_new_orders_day_max),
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


def _alert_spike(request: Request) -> None:
    now = time.monotonic()
    last = getattr(request.app.state, "webhook_spike_alerted_at", None)
    if last is None or now - last >= SPIKE_ALERT_EVERY_S:
        request.app.state.webhook_spike_alerted_at = now
        log.warning("webhook.unverified_over_limit")  # never an address (rule 11)
        sentry_sdk.capture_message(SPIKE_ALERT, level="warning")


@contextmanager
def _alert_when_over(request: Request) -> Iterator[None]:
    try:
        yield
    except ProblemError:
        _alert_spike(request)
        raise


async def _enforce_shared_budgets(request: Request) -> None:
    """After the address's own, so one address can't spend the others' with bodies it would be refused."""
    limits = limits_of(request)
    if (site := client_site(request)) is not None:
        await enforce(request, limits.webhook_invalid_net, site)
    await enforce(request, limits.webhook_invalid_all, "all")


async def _read(request: Request, telebirr: TelebirrPort) -> webhooks.Notify:
    settings = settings_of(request)
    return await webhooks.read_notify(
        request, telebirr, settings.webhook_max_body_bytes, settings.webhook_read_timeout_s
    )


@router.post("/webhooks/telebirr/payment", response_class=Response, tags=["webhooks"])
async def telebirr_payment_notify(request: Request, telebirr: Telebirr) -> Response:
    engine, hook = engine_of(request), webhooks.PAYMENT
    notify = await _read(request, telebirr)
    if not webhooks.is_ours(notify, hook):
        await webhooks.note_misdirected(engine, hook, notify)
        with _alert_when_over(request):
            await enforce(request, limits_of(request).webhook_invalid_ip, client_ip(request))
            await _enforce_shared_budgets(request)
        raise await webhooks.refuse_unverified(engine, hook, notify)
    await webhooks.handle(engine, hook, notify)
    return Response(status_code=200)


@router.post("/webhooks/telebirr/refund", response_class=Response, tags=["webhooks"])
async def telebirr_refund_notify(request: Request, telebirr: Telebirr) -> Response:
    engine, hook = engine_of(request), webhooks.REFUND
    notify = await _read(request, telebirr)
    if not webhooks.is_ours(notify, hook):
        await webhooks.note_misdirected(engine, hook, notify)
        with _alert_when_over(request):
            await enforce(request, limits_of(request).webhook_invalid_ip, client_ip(request))
            await _enforce_shared_budgets(request)
        raise await webhooks.refuse_unverified(engine, hook, notify)
    await webhooks.handle(engine, hook, notify)
    return Response(status_code=200)
