"""`/wallet/topups*` and telebirr's payment webhook (contract 0.9.1). Money only comes in (ADR-016).

The wallet write is consent-gated, rate limited per user and needs an Idempotency-Key. The webhook has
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
from app.modules.topups import service, webhooks
from app.modules.topups.schemas import TopupIn, TopupOrderOut
from app.shared.config import settings_of
from app.shared.db import allow_busy_after_commit, engine_of, snapshot
from app.shared.errors import ProblemError
from app.shared.idempotency import IdempotencyKey, request_hash
from app.shared.json_body import JsonRoute
from app.shared.logging import get_logger
from app.shared.ports import TelebirrPort, get_telebirr
from app.shared.ratelimit import InFlightCap, QueuedCap, client_ip, client_site, enforce, limits_of

router = APIRouter(route_class=JsonRoute)
log = get_logger(__name__)

SPIKE_ALERT: Final = "unverified webhook bodies over their limit"
SPIKE_ALERT_EVERY_S: Final = 600.0  # per process

Telebirr = Annotated[TelebirrPort, Depends(get_telebirr)]
OrderIdPath = Annotated[uuid.UUID, Path(alias="orderId")]


@router.post("/wallet/topups", status_code=201, response_model=TopupOrderOut, tags=["wallet"])
async def create_topup(
    request: Request, body: TopupIn, key: IdempotencyKey, user: ConsentedUserDep, telebirr: Telebirr
) -> JSONResponse:
    allow_busy_after_commit()  # contract: its 503 may come after the order was recorded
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


def _webhook_state(request: Request) -> tuple[QueuedCap, webhooks.FinishedMessages]:
    cap = getattr(request.app.state, "webhook_in_flight", None)
    memory = getattr(request.app.state, "webhook_finished", None)
    if not isinstance(cap, QueuedCap) or not isinstance(memory, webhooks.FinishedMessages):
        raise RuntimeError(
            "the webhook's state is not set"
        )  # pragma: no cover - set by create_app's lifespan
    return cap, memory


@contextmanager
def _close_if_cut(notify: webhooks.Notify) -> Iterator[None]:
    """A body we didn't read to its end: whatever the answer, the connection closes after it (S2-14)."""
    try:
        yield
    except ProblemError as exc:
        if not notify.complete:
            exc.close = True
        raise


@router.post("/webhooks/telebirr/payment", response_class=Response, tags=["webhooks"])
async def telebirr_payment_notify(request: Request, telebirr: Telebirr) -> Response:
    allow_busy_after_commit()  # contract: its 503 may come after the message was stored and applied
    engine = engine_of(request)
    cap, memory = _webhook_state(request)
    notify = await _read(request, telebirr)
    if not webhooks.is_ours(notify):
        with _close_if_cut(notify):
            with _alert_when_over(request):
                await enforce(request, limits_of(request).webhook_invalid_ip, client_ip(request))
                await _enforce_shared_budgets(request)
            async with cap.slot():
                refused = await webhooks.refuse_unverified(engine, notify)
            raise refused
    await webhooks.handle(engine, notify, memory, cap.slot)
    return Response(status_code=200)
