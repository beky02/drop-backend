"""`POST /auth/telebirr`, `POST /auth/refresh` (no bearer, no Idempotency-Key: contract).

Rate limits (B06, ADR-011), before anything is used up: login per client IP, then a per-process cap on
telebirr exchanges in flight (503 + `Retry-After`; the code was not sent). Refresh: the token is looked up
without a lock first, so a 429 never uses it. An unknown token is limited per client IP, an unused token of
a live session per session, and a used token (reuse) is never limited, so reuse detection always fires and one
client behind a shared carrier-NAT address can't lock the others out of refreshing.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.modules.auth import service
from app.modules.auth.deps import jwt_keys_of
from app.modules.auth.schemas import RefreshIn, SessionOut, TelebirrLoginIn
from app.shared.config import settings_of
from app.shared.db import engine_of
from app.shared.json_body import JsonRoute
from app.shared.ports import TelebirrPort, get_telebirr
from app.shared.ratelimit import InFlightCap, client_ip, enforce, limits_of

router = APIRouter(prefix="/auth", tags=["auth"], route_class=JsonRoute)


def _out(issued: service.IssuedSession) -> SessionOut:
    return SessionOut(
        access_token=issued.access_token,
        refresh_token=issued.refresh_token,
        expires_in=issued.expires_in,
        consent_required=issued.consent_required,
    )


@router.post("/telebirr", response_model=SessionOut)
async def login_with_telebirr(
    request: Request, body: TelebirrLoginIn, telebirr: Annotated[TelebirrPort, Depends(get_telebirr)]
) -> SessionOut:
    await enforce(request, limits_of(request).login_ip, client_ip(request))
    cap = request.app.state.telebirr_in_flight
    if not isinstance(cap, InFlightCap):  # pragma: no cover - set by create_app's lifespan
        raise RuntimeError("app.state.telebirr_in_flight is not set")
    issued = await service.login(
        engine_of(request),
        telebirr,
        jwt_keys_of(request),
        settings_of(request),
        body.auth_code,
        exchange_slot=cap.slot,
    )
    return _out(issued)


@router.post("/refresh", response_model=SessionOut)
async def refresh_session(request: Request, body: RefreshIn) -> SessionOut:
    limits = limits_of(request)
    state = await service.refresh_token_state(engine_of(request), body.refresh_token)
    if state is None:  # unknown token: only these share a per-IP bucket (guessing), then 401 below
        await enforce(request, limits.refresh_ip, client_ip(request))
    elif state[1]:  # an unused token of a live session: per session
        await enforce(request, limits.refresh_session, str(state[0]))
    # a used token (reuse: the session gets revoked) or a revoked session goes straight to `refresh`: a limit
    # must never hold off reuse detection (security review M1)
    issued = await service.refresh(
        engine_of(request), jwt_keys_of(request), settings_of(request), body.refresh_token
    )
    return _out(issued)
