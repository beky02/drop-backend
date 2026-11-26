"""`POST /auth/telebirr`, `POST /auth/refresh` (no bearer, no Idempotency-Key: contract).

Rate limits (B06, ADR-011), before anything is used up: login per client IP, then a per-process cap on
telebirr exchanges in flight (503 + `Retry-After`; the code was not sent). Refresh: the token is looked up
without a lock first, so a 429 never uses it. An unknown token is limited per client IP, an unused token of
a live session per session, and a used token (reuse) is never limited, so reuse detection always fires and one
client behind a shared carrier-NAT address can't lock the others out of refreshing.

B16, the phone login (plan §3.3–3.7): `POST /auth/otp/request`, `POST /auth/otp/verify` (404 while
`OTP_LOGIN_ENABLED` is off) and `POST /auth/logout`, each limited per client IP before anything is used. The
phone is normalised here (422 `PHONE_INVALID`); verify's Idempotency-Key must be a UUIDv4 (the key is half a
credential there). `POST /auth/telebirr` answers 404 where the mock's sign-in isn't served (ADR-018 D1:
dev and test builds only). No phone, code, token or key is logged or echoed.

B16c: `POST /auth/signup` (`signup.py`), behind the same 404, per client IP, a UUIDv4 key; the handle rule
(422 `HANDLE_INVALID` + `reason`) and the consent version (422 `VALIDATION`) are checked before any
transaction.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse

from app.core.handles import handle_reason
from app.core.phone import normalize_msisdn
from app.modules.auth import otp, service, signup
from app.modules.auth.deps import jwt_keys_of, settings_policy
from app.modules.auth.schemas import (
    LogoutIn,
    OtpRequestIn,
    OtpRequestOut,
    OtpVerifyIn,
    ProfileRequiredOut,
    RefreshIn,
    SessionOut,
    SignedInOut,
    SignupIn,
    TelebirrLoginIn,
)
from app.shared.config import Settings, settings_of
from app.shared.db import engine_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import request_hash
from app.shared.json_body import JsonRoute
from app.shared.ports import SmsPort, TelebirrPort, get_sms, get_telebirr
from app.shared.ratelimit import InFlightCap, Policy, client_ip, client_site, enforce, limits_of

router = APIRouter(prefix="/auth", tags=["auth"], route_class=JsonRoute)


def _out(issued: service.IssuedSession) -> SessionOut:
    return SessionOut(
        access_token=issued.access_token,
        refresh_token=issued.refresh_token,
        expires_in=issued.expires_in,
        consent_required=issued.consent_required,
    )


def _mock_login_served(request: Request) -> None:
    """ADR-018 Decision 1: where TELEBIRR_MODE is mock, only dev and test builds serve this sign-in."""
    if not settings_of(request).mock_login_served:
        raise ProblemError(ErrorCode.NOT_FOUND, 404)


@router.post("/telebirr", response_model=SessionOut, dependencies=[Depends(_mock_login_served)])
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


# ---------------------------------------------------------------- B16: the phone login
def _otp_enabled(request: Request) -> None:
    """404 while OTP_LOGIN_ENABLED is off, and outside dev and test while codes would go to the sink."""
    if not settings_of(request).otp_login_served:
        raise ProblemError(ErrorCode.NOT_FOUND, 404)


def _policy(settings: Settings, name: str) -> Policy:
    """B16's per-IP policies, built here from the settings (`app/shared/ratelimit.py` stays as it is)."""
    return settings_policy(settings, name)


def _phone(raw: str) -> str:
    try:
        return normalize_msisdn(raw)
    except ValueError:
        raise ProblemError(
            ErrorCode.VALIDATION, 422, "not an Ethiopian mobile number", reason="PHONE_INVALID"
        ) from None


# Verify's key is half a credential (ADR-018 D5): a random v4 (RFC 4122 variant) only, contract
# `IdempotencyKeyV4` (0.13.3). Anything else is the usual header 422.
UUID_V4_PATTERN: Final = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-4[0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$"
)
IdempotencyKeyV4 = Annotated[str, Header(alias="Idempotency-Key", pattern=UUID_V4_PATTERN)]


@router.post(
    "/otp/request",
    status_code=202,
    response_model=OtpRequestOut,
    dependencies=[Depends(_otp_enabled)],
)
async def request_code(
    request: Request, body: OtpRequestIn, sms: Annotated[SmsPort, Depends(get_sms)]
) -> OtpRequestOut:
    settings = settings_of(request)
    if body.channel != "sms":
        raise ProblemError(ErrorCode.CHANNEL_UNAVAILABLE, 409, "codes are sent by SMS only")
    msisdn = _phone(body.phone)
    network = client_ip(request)
    await enforce(request, _policy(settings, "otp_request_ip"), network)
    if (site := client_site(request)) is not None:  # an IPv6 site: rotating /64s doesn't multiply the budget
        await enforce(request, _policy(settings, "otp_request_site"), site)
    times = await otp.request_code(
        engine_of(request), settings, sms, msisdn=msisdn, locale=body.locale, network=network
    )
    return OtpRequestOut(expires_at=times.expires_at, resend_available_at=times.resend_at)


@router.post(
    "/otp/verify",
    response_model=SignedInOut | ProfileRequiredOut,
    dependencies=[Depends(_otp_enabled)],
)
async def verify_code(request: Request, body: OtpVerifyIn, key: IdempotencyKeyV4) -> JSONResponse:
    settings = settings_of(request)
    msisdn = _phone(body.phone)
    network, site = client_ip(request), client_site(request)
    await enforce(request, _policy(settings, "otp_verify_ip"), network)
    if site is not None:
        await enforce(request, _policy(settings, "otp_verify_site"), site)
    # one number from one network (and one IPv6 site), every answer counted: polling for the owner's next code
    # to lock it with 3 wrong tries costs many networks (security review MAJOR 1(b)); the subject is the
    # number's HMAC, never the number
    number = otp.hasher(settings).phone(msisdn).hex()
    per_number = _policy(settings, "otp_verify_number_net")
    await enforce(request, per_number, f"{number}|{network}")
    if site is not None:
        await enforce(request, per_number, f"{number}|{site}")
    outcome = await otp.verify_code(
        engine_of(request), jwt_keys_of(request), settings, msisdn=msisdn, code=body.code, key=key
    )
    out: SignedInOut | ProfileRequiredOut
    if isinstance(outcome, otp.SignedIn):
        out = SignedInOut(session=_out(outcome.session))
    else:
        out = ProfileRequiredOut(signup_token=outcome.signup_token, signup_expires_at=outcome.expires_at)
    return JSONResponse(out.model_dump(mode="json", by_alias=True))


@router.post("/signup", status_code=201, response_model=SessionOut, dependencies=[Depends(_otp_enabled)])
async def sign_up(request: Request, body: SignupIn, key: IdempotencyKeyV4) -> SessionOut:
    settings = settings_of(request)
    await enforce(request, _policy(settings, "signup_ip"), client_ip(request))
    reason = handle_reason(body.handle)
    if reason is not None:
        raise ProblemError(
            ErrorCode.HANDLE_INVALID, 422, "this handle doesn't follow the rules", reason=reason
        )
    if body.consent_version != settings.consent_version:
        raise ProblemError(ErrorCode.VALIDATION, 422, "these are not the current rules; reload them")
    kept = body.model_dump(mode="json", by_alias=True, exclude={"signup_token"})
    issued = await signup.signup(
        engine_of(request),
        jwt_keys_of(request),
        settings,
        token=body.signup_token,
        key=key,
        body=signup.SignupBody(body.handle, body.locale, body.sms_reminders, body.consent_version),
        body_hash=request_hash("POST", "/auth/signup", kept),
    )
    return _out(issued)


@router.post("/logout", status_code=204, response_class=Response)
async def logout(request: Request, body: LogoutIn) -> Response:
    await enforce(request, _policy(settings_of(request), "logout_ip"), client_ip(request))
    await service.logout(engine_of(request), body.refresh_token)
    return Response(status_code=204)
