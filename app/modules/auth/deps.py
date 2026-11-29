"""FastAPI dependencies: `current_user` (any valid session) and `consented_user` (+ the consent gate).

`current_user`:
- The bearer access token must verify (`tokens.verify_access_token`: ES256 only, kid, iss, aud, exp).
- Its session must not be revoked: refresh reuse kills live access tokens at once.
- The user must exist. SUSPENDED or CLOSED → 403 `FORBIDDEN`.
- Costs one small read (session + user), on its own pooled connection outside any route transaction.

`optional_user` (B05): None without an Authorization header, else exactly `current_user`.

`consented_user` adds: the user accepted the **current** `CONSENT_VERSION`, else 403 `CONSENT_REQUIRED`.
Every state-changing route except `POST /me/consent` and `/auth/*` must depend on it
(`tests/meta/test_write_routes_gated.py` enforces this for every route under /v1), except a route whose body
decides (B22d: `PATCH /me/preferences`, where a patch that only turns things off needs no consent). Such a
route takes `current_user`, calls `require_consent` itself for every other body, and is listed in the meta
test's `CONSENT_BY_BODY`.

`handle_caller` (B16c, `GET /handles/*`): per client IP first; then an `Authorization` header is read as
`current_user` (401 if it doesn't verify, whatever else is sent), else a `Signup-Token` header must name a
live, unused sign-up token on the DB clock (an unlocked read: checking doesn't use it up), else 401. Then per
token or user. The rate-limit subject is an id, never the token; nothing here logs the token.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from app.modules.auth import repo, signup_repo
from app.modules.auth.hashing import AuthHasher
from app.modules.auth.tokens import InvalidTokenError, JwtKeys, verify_access_token
from app.modules.users.interface import auth_state
from app.shared.config import Settings, settings_of
from app.shared.db import engine_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ratelimit import Policy, client_ip, enforce

bearer_scheme = HTTPBearer(auto_error=False, scheme_name="bearer")
signup_token_header = APIKeyHeader(name="Signup-Token", auto_error=False, scheme_name="signupToken")
SIGNUP_TOKEN_MAX_LEN = 512  # the contract's `signupToken` maxLength


@dataclass(frozen=True, slots=True)
class CurrentUser:
    user_id: uuid.UUID
    session_id: uuid.UUID
    consent_version: str | None


def jwt_keys_of(request: Request) -> JwtKeys:
    keys = getattr(request.app.state, "jwt_keys", None)
    if not isinstance(keys, JwtKeys):
        raise RuntimeError("app.state.jwt_keys is not set (create_app lifespan not run?)")
    return keys


def _unauthenticated() -> ProblemError:
    return ProblemError(ErrorCode.UNAUTHENTICATED, 401, "a valid access token is required")


async def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthenticated()
    settings = settings_of(request)
    try:
        claims = verify_access_token(
            jwt_keys_of(request),
            credentials.credentials,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
    except InvalidTokenError:
        raise _unauthenticated() from None
    async with engine_of(request).connect() as conn:
        live = await repo.session_is_live(conn, claims.session_id, claims.user_id)
        state = await auth_state(conn, claims.user_id) if live else None
    if state is None:
        raise _unauthenticated()
    if state.status != "ACTIVE":
        raise ProblemError(ErrorCode.FORBIDDEN, 403, "account is not active")
    return CurrentUser(claims.user_id, claims.session_id, state.consent_version)


def require_consent(request: Request, user: CurrentUser) -> None:
    """The consent gate's one check: 403 `CONSENT_REQUIRED` unless the user accepted the current version (read
    at auth, unlocked: consent only moves forward, so a stale read can only refuse)."""
    if user.consent_version != settings_of(request).consent_version:
        raise ProblemError(
            ErrorCode.CONSENT_REQUIRED, 403, "accept the current rules first (POST /me/consent)"
        )


async def consented_user(
    request: Request, user: Annotated[CurrentUser, Depends(current_user)]
) -> CurrentUser:
    require_consent(request, user)
    return user


async def optional_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> CurrentUser | None:
    """For public reads that add per-user fields (B05 plan D9): no Authorization header → None (anonymous);
    any Authorization header that isn't a valid bearer token (`Basic …`, an empty `Bearer`, a stale token) →
    401, so a stale session is never shown as "not joined" (security review L4)."""
    if "authorization" not in request.headers:
        return None
    return await current_user(request, credentials)


def settings_policy(settings: Settings, name: str) -> Policy:
    """A rate-limit policy from `RATE_LIMIT_<NAME>_COUNT` / `_WINDOW_S` (B16, B16c: `app/shared/ratelimit.py`
    stays as it is)."""
    count = getattr(settings, f"rate_limit_{name}_count")
    window_s = getattr(settings, f"rate_limit_{name}_window_s")
    return Policy(name, count, window_s * 1000)


@dataclass(frozen=True, slots=True)
class HandleCaller:
    """Who asks `GET /handles/*` (B16c): a signed-in user (renaming) or a live sign-up token (signing up)."""

    user_id: uuid.UUID | None
    signup_token_id: uuid.UUID | None

    @property
    def subject(self) -> str:
        return f"user:{self.user_id}" if self.user_id is not None else f"signup:{self.signup_token_id}"


def _no_handle_caller() -> ProblemError:
    return ProblemError(ErrorCode.UNAUTHENTICATED, 401, "a live sign-up token or a session is required")


async def handle_caller(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    signup_token: Annotated[str | None, Depends(signup_token_header)],
) -> HandleCaller:
    settings = settings_of(request)
    await enforce(request, settings_policy(settings, "handles_ip"), client_ip(request))
    if "authorization" in request.headers:
        user = await current_user(request, credentials)
        caller = HandleCaller(user.user_id, None)
    elif signup_token and len(signup_token) <= SIGNUP_TOKEN_MAX_LEN:
        token_hash = AuthHasher(settings.auth_hash_secret).signup_token(signup_token)
        async with engine_of(request).connect() as conn:
            token_id = await signup_repo.peek_live(conn, token_hash)
        if token_id is None:
            raise _no_handle_caller()
        caller = HandleCaller(None, token_id)
    else:
        raise _no_handle_caller()
    await enforce(request, settings_policy(settings, "handles"), caller.subject)
    return caller


CurrentUserDep = Annotated[CurrentUser, Depends(current_user)]
HandleCallerDep = Annotated[HandleCaller, Depends(handle_caller)]
OptionalUserDep = Annotated[CurrentUser | None, Depends(optional_user)]
ConsentedUserDep = Annotated[CurrentUser, Depends(consented_user)]
