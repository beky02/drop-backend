"""Admin tokens (B05, ADR-010): verified here, never issued here.

The admin console reaches `/v1/admin/*` only through the admin ingress: VPN or an IP allowlist, then the admin
identity proxy, which does TOTP 2FA and issues a short ES256 JWT signed with **its own key**
(`ADMIN_JWT_PUBLIC_KEY_PATH`; staging and production refuse the user-token key, and `build_resources` checks
the two keys differ). Dev and test mint them with `tools/admin_token.py`.

Verification pins the algorithm (ES256 only), the token type (`typ` header = `ADMIN_JWT_TYP`, `at+jwt`: an
IdP's ID token for the console, `typ: JWT`, never passes; security review L1), the issuer and the audience
(strict: `drop-admin`, never the mini-app audience, so a user token can't pass and an admin token can't be
used as a user token). It requires
`sub` (a UUID: the admin's id in `audit_log` and in admin idempotency keys), `role`, `iat`, `exp` and `jti`,
and refuses a lifetime (`exp - iat`) over `ADMIN_TOKEN_MAX_TTL_S` or an `iat` in the future. The `kid` header
is not pinned: there is one admin key, and the proxy names its keys its own way (rotation = a key list later).

Roles (PRD §8): ADMIN, OPS, FINANCE, SUPPORT, COMPLIANCE. Each admin route states which ones it allows with
`require_admin_roles(...)`; anything else is 403 `FORBIDDEN`.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Final

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.modules.auth.tokens import ALGORITHM, LEEWAY_S, InvalidTokenError, JwtKeys
from app.shared.config import settings_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger

ADMIN_REQUIRED_CLAIMS: Final = ("iss", "aud", "sub", "iat", "exp", "jti", "role")

admin_bearer_scheme = HTTPBearer(auto_error=False, scheme_name="adminBearer")
log = get_logger(__name__)


class AdminRole(StrEnum):
    ADMIN = "ADMIN"
    OPS = "OPS"
    FINANCE = "FINANCE"
    SUPPORT = "SUPPORT"
    COMPLIANCE = "COMPLIANCE"


@dataclass(frozen=True, slots=True)
class AdminPrincipal:
    admin_id: uuid.UUID
    role: AdminRole


def verify_admin_token(
    keys: JwtKeys,
    token: str,
    *,
    issuer: str,
    audience: str,
    max_ttl_s: int,
    token_type: str = "at+jwt",  # noqa: S107 - a JWT type, not a secret
    now: int | None = None,
) -> AdminPrincipal:
    """The admin behind a valid token, or `InvalidTokenError` (fixed message; never echoes the token)."""
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != ALGORITHM or header.get("typ") != token_type:
            raise InvalidTokenError("wrong algorithm or token type")
        claims = jwt.decode(
            token,
            keys.public,
            algorithms=[ALGORITHM],
            audience=audience,
            issuer=issuer,
            leeway=LEEWAY_S,
            options={"require": list(ADMIN_REQUIRED_CLAIMS), "strict_aud": True},
        )
        iat, exp = claims["iat"], claims["exp"]
        if type(iat) is not int or type(exp) is not int:
            raise InvalidTokenError("iat/exp must be integers")
        current = int(time.time()) if now is None else now
        if iat > current + LEEWAY_S or exp - iat > max_ttl_s or exp <= iat:
            raise InvalidTokenError("token lifetime refused")
        if not isinstance(claims["sub"], str) or not isinstance(claims["role"], str):
            raise InvalidTokenError("sub and role must be strings")
        return AdminPrincipal(admin_id=uuid.UUID(claims["sub"]), role=AdminRole(claims["role"]))
    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        raise InvalidTokenError("admin token rejected") from None


def _unauthenticated() -> ProblemError:
    return ProblemError(ErrorCode.UNAUTHENTICATED, 401, "a valid admin token is required")


def admin_keys_of(request: Request) -> JwtKeys | None:
    keys = getattr(request.app.state, "admin_keys", None)
    return keys if isinstance(keys, JwtKeys) else None


async def admin_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(admin_bearer_scheme)],
) -> AdminPrincipal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthenticated()
    keys = admin_keys_of(request)
    if keys is None:  # not configured (dev without `make keys`): fail closed
        log.warning("admin_auth_not_configured")
        raise _unauthenticated()
    settings = settings_of(request)
    try:
        return verify_admin_token(
            keys,
            credentials.credentials,
            issuer=settings.admin_jwt_issuer,
            audience=settings.admin_jwt_audience,
            max_ttl_s=settings.admin_token_max_ttl_s,
            token_type=settings.admin_jwt_typ,
        )
    except InvalidTokenError:
        raise _unauthenticated() from None


AdminRoleCheck = Callable[[AdminPrincipal], Awaitable[AdminPrincipal]]


def require_admin_roles(*roles: AdminRole) -> AdminRoleCheck:
    """A dependency: the admin principal, if its role is one of `roles`; else 403 `FORBIDDEN`."""
    allowed = frozenset(AdminRole(r) for r in roles)
    if not allowed:
        raise ValueError("name at least one role")

    async def check(principal: Annotated[AdminPrincipal, Depends(admin_principal)]) -> AdminPrincipal:
        if principal.role not in allowed:
            raise ProblemError(ErrorCode.FORBIDDEN, 403, "this admin role may not do that")
        return principal

    check.admin_roles = allowed  # type: ignore[attr-defined]  # read by tests/meta/test_write_routes_gated.py
    return check
