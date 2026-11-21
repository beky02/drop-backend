"""`POST /auth/telebirr`, `POST /auth/refresh` (no bearer, no Idempotency-Key: contract)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.modules.auth import service
from app.modules.auth.deps import jwt_keys_of
from app.modules.auth.schemas import RefreshIn, SessionOut, TelebirrLoginIn
from app.shared.config import settings_of
from app.shared.db import engine_of
from app.shared.ports import TelebirrPort, get_telebirr

router = APIRouter(prefix="/auth", tags=["auth"])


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
    issued = await service.login(
        engine_of(request), telebirr, jwt_keys_of(request), settings_of(request), body.auth_code
    )
    return _out(issued)


@router.post("/refresh", response_model=SessionOut)
async def refresh_session(request: Request, body: RefreshIn) -> SessionOut:
    issued = await service.refresh(
        engine_of(request), jwt_keys_of(request), settings_of(request), body.refresh_token
    )
    return _out(issued)
