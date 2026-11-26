"""Request/response bodies for `/auth/*` (contract `Session`, B16's `OtpVerifyResult`). Token, phone and code
fields stay out of reprs (rule 11): a validation error or a log line never shows them."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.shared.schemas import ApiInput, ApiModel, UtcMs

Locale = Literal["am", "en", "om"]


class TelebirrLoginIn(ApiInput):
    auth_code: str = Field(min_length=1, max_length=512, repr=False)


class RefreshIn(ApiInput):
    refresh_token: str = Field(min_length=1, max_length=512, repr=False)


class SessionOut(ApiModel):
    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    expires_in: int
    consent_required: bool


# ---------------------------------------------------------------- B16: the phone login
class OtpRequestIn(ApiInput):
    phone: str = Field(min_length=9, max_length=16, repr=False)
    channel: Literal["sms", "voice"]
    locale: Locale


class OtpRequestOut(ApiModel):
    expires_at: UtcMs
    resend_available_at: UtcMs
    channel: Literal["sms"] = "sms"


class OtpVerifyIn(ApiInput):
    phone: str = Field(min_length=9, max_length=16, repr=False)
    code: str = Field(pattern=r"^[0-9]{6}$", repr=False)  # redacted on this route: never logged or echoed


class SignedInOut(ApiModel):
    result: Literal["SIGNED_IN"] = "SIGNED_IN"
    session: SessionOut


class ProfileRequiredOut(ApiModel):
    result: Literal["PROFILE_REQUIRED"] = "PROFILE_REQUIRED"
    signup_token: str = Field(repr=False)
    signup_expires_at: UtcMs


class LogoutIn(ApiInput):
    refresh_token: str = Field(min_length=1, max_length=512, repr=False)
