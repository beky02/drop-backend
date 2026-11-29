"""Public API of modules/auth. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.auth.admin import (
    AdminPrincipal,
    AdminRole,
    admin_principal,
    require_admin_roles,
    verify_admin_token,
)
from app.modules.auth.deps import (
    ConsentedUserDep,
    CurrentUser,
    CurrentUserDep,
    HandleCaller,
    HandleCallerDep,
    OptionalUserDep,
    bearer_scheme,
    consented_user,
    current_user,
    handle_caller,
    optional_user,
    require_consent,
)
from app.modules.auth.otp import purge_expired as purge_expired_logins
from app.modules.auth.sessions import live_sessions, revoke_user_sessions
from app.modules.auth.tokens import (
    AccessClaims,
    InvalidTokenError,
    JwtKeys,
    load_jwt_keys,
    verify_access_token,
)

__all__ = [
    "AccessClaims",
    "AdminPrincipal",
    "AdminRole",
    "ConsentedUserDep",
    "CurrentUser",
    "CurrentUserDep",
    "HandleCaller",
    "HandleCallerDep",
    "InvalidTokenError",
    "JwtKeys",
    "OptionalUserDep",
    "admin_principal",
    "bearer_scheme",
    "consented_user",
    "current_user",
    "handle_caller",
    "live_sessions",
    "load_jwt_keys",
    "optional_user",
    "purge_expired_logins",
    "require_admin_roles",
    "require_consent",
    "revoke_user_sessions",
    "verify_access_token",
    "verify_admin_token",
]
