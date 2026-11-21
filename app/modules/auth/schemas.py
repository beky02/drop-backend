"""Request/response bodies for `/auth/*` (`contracts/openapi.yaml` `Session`)."""

from __future__ import annotations

from pydantic import Field

from app.shared.schemas import ApiModel


class TelebirrLoginIn(ApiModel):
    auth_code: str = Field(min_length=1, max_length=512)


class RefreshIn(ApiModel):
    refresh_token: str = Field(min_length=1, max_length=512)


class SessionOut(ApiModel):
    access_token: str
    refresh_token: str
    expires_in: int
    consent_required: bool
