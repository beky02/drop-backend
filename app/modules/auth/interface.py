"""Public API of modules/auth. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.auth.deps import (
    ConsentedUserDep,
    CurrentUser,
    CurrentUserDep,
    bearer_scheme,
    consented_user,
    current_user,
)
from app.modules.auth.tokens import (
    AccessClaims,
    InvalidTokenError,
    JwtKeys,
    load_jwt_keys,
    verify_access_token,
)

__all__ = [
    "AccessClaims",
    "ConsentedUserDep",
    "CurrentUser",
    "CurrentUserDep",
    "InvalidTokenError",
    "JwtKeys",
    "bearer_scheme",
    "consented_user",
    "current_user",
    "load_jwt_keys",
    "verify_access_token",
]
