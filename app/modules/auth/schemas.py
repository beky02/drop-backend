"""Request/response bodies for `/auth/*` (contract `Session`). Token fields stay out of reprs."""

from __future__ import annotations

from pydantic import Field

from app.shared.schemas import ApiInput, ApiModel


class TelebirrLoginIn(ApiInput):
    auth_code: str = Field(min_length=1, max_length=512, repr=False)


class RefreshIn(ApiInput):
    refresh_token: str = Field(min_length=1, max_length=512, repr=False)


class SessionOut(ApiModel):
    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    expires_in: int
    consent_required: bool
