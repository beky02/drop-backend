"""modules/auth/admin: admin tokens verify only with the admin key and only for the admin audience."""

from __future__ import annotations

import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app.modules.auth.interface import (
    AdminRole,
    InvalidTokenError,
    JwtKeys,
    load_jwt_keys,
    require_admin_roles,
    verify_admin_token,
)
from app.modules.auth.tokens import issue_access_token
from tests._keys import KeySet
from tools.admin_token import DEV_ADMIN_ID, load_signing_key, mint_admin_token

ISS, AUD, MAX_TTL = "drop-admin-idp", "drop-admin", 3600


@pytest.fixture(scope="module")
def admin_keys(telebirr_keys: KeySet) -> JwtKeys:
    return load_jwt_keys(None, telebirr_keys.admin_public)


@pytest.fixture(scope="module")
def admin_signer(telebirr_keys: KeySet) -> ec.EllipticCurvePrivateKey:
    return load_signing_key(telebirr_keys.admin_private)


@pytest.fixture(scope="module")
def user_keys(telebirr_keys: KeySet) -> JwtKeys:
    return load_jwt_keys(telebirr_keys.jwt_private, telebirr_keys.jwt_public)


def _verify(keys: JwtKeys, token: str) -> object:
    return verify_admin_token(keys, token, issuer=ISS, audience=AUD, max_ttl_s=MAX_TTL)


def test_dev_keys_are_two_different_pairs(admin_keys: JwtKeys, user_keys: JwtKeys) -> None:
    assert admin_keys.kid != user_keys.kid


@pytest.mark.parametrize("role", list(AdminRole))
def test_roundtrip_every_role(
    admin_keys: JwtKeys, admin_signer: ec.EllipticCurvePrivateKey, role: str
) -> None:
    principal = _verify(admin_keys, mint_admin_token(admin_signer, role=role))
    assert principal == type(principal)(admin_id=DEV_ADMIN_ID, role=AdminRole(role))  # type: ignore[call-arg]


def test_a_user_token_is_not_an_admin_token(admin_keys: JwtKeys, user_keys: JwtKeys) -> None:
    token = issue_access_token(
        user_keys, user_id=uuid.uuid4(), session_id=uuid.uuid4(), issuer="drop-api", audience="drop-miniapp",
        ttl_s=900,
    )  # fmt: skip
    with pytest.raises(InvalidTokenError):
        _verify(admin_keys, token)


def test_admin_claims_signed_with_the_user_key_are_refused(admin_keys: JwtKeys, user_keys: JwtKeys) -> None:
    """Whoever holds the API's user-token key still can't mint admin tokens (the reason for a second key)."""
    assert user_keys.private is not None
    with pytest.raises(InvalidTokenError):
        _verify(admin_keys, mint_admin_token(user_keys.private, role="ADMIN"))


@pytest.mark.parametrize(
    "override",
    [
        {"issuer": "drop-api"},
        {"audience": "drop-miniapp"},
        {"audience": ["drop-admin", "drop-miniapp"]},  # strict audience: one string only
        {"role": "SUPERUSER"},
        {"role": "ops"},
        {"sub": "admin-7"},
        {"ttl_s": MAX_TTL + 1},  # longer-lived than the configured maximum
        {"ttl_s": -10},  # already expired
        {"iat_in_s": 120},  # issued in the future (computed when the test runs, not at collection)
        {"iat": "now"},
    ],
    ids=["issuer", "audience", "audience_list", "unknown_role", "lowercase_role", "sub_not_uuid", "too_long",
         "expired", "future_iat", "string_iat"],
)  # fmt: skip
def test_bad_claims_are_refused(
    admin_keys: JwtKeys, admin_signer: ec.EllipticCurvePrivateKey, override: dict[str, object]
) -> None:
    kwargs: dict[str, object] = {"role": "OPS", **override}
    if "iat_in_s" in kwargs:
        kwargs["iat"] = int(time.time()) + int(str(kwargs.pop("iat_in_s")))
    if override.get("iat") == "now":
        token = mint_admin_token(admin_signer, role="OPS", iat=0, exp=int(time.time()) + 60)
        token = jwt.encode(
            {**jwt.decode(token, options={"verify_signature": False}), "iat": "now"},
            admin_signer,
            algorithm="ES256",
        )
    else:
        token = mint_admin_token(admin_signer, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(InvalidTokenError):
        _verify(admin_keys, token)


@pytest.mark.parametrize("claim", ["iss", "aud", "sub", "iat", "exp", "jti", "role"])
def test_every_claim_is_required(
    admin_keys: JwtKeys, admin_signer: ec.EllipticCurvePrivateKey, claim: str
) -> None:
    claims = jwt.decode(mint_admin_token(admin_signer, role="OPS"), options={"verify_signature": False})
    del claims[claim]
    with pytest.raises(InvalidTokenError):
        _verify(admin_keys, jwt.encode(claims, admin_signer, algorithm="ES256"))


@pytest.mark.parametrize("header", [{"typ": "JWT"}, {"typ": "at+JWT"}, {}])
def test_token_type_is_pinned(
    admin_keys: JwtKeys, admin_signer: ec.EllipticCurvePrivateKey, header: dict[str, str]
) -> None:
    """Security review L1: an IdP's ID token (typ JWT) with the right key and audience still doesn't pass."""
    with pytest.raises(InvalidTokenError):
        _verify(admin_keys, mint_admin_token(admin_signer, role="ADMIN", headers=header or {"kid": "k"}))


def test_algorithm_is_pinned(admin_keys: JwtKeys, admin_signer: ec.EllipticCurvePrivateKey) -> None:
    claims = jwt.decode(mint_admin_token(admin_signer, role="ADMIN"), options={"verify_signature": False})
    unsigned = jwt.encode(claims, "", algorithm="none")
    with pytest.raises(InvalidTokenError):
        _verify(admin_keys, unsigned)
    with pytest.raises(InvalidTokenError):
        _verify(admin_keys, "not-a-jwt")


def test_error_message_never_echoes_the_token(
    admin_keys: JwtKeys, admin_signer: ec.EllipticCurvePrivateKey
) -> None:
    token = mint_admin_token(admin_signer, role="SUPERUSER")
    with pytest.raises(InvalidTokenError) as info:
        _verify(admin_keys, token)
    assert token not in str(info.value) and str(info.value) == "admin token rejected"


def test_require_admin_roles_needs_a_role() -> None:
    with pytest.raises(ValueError, match="at least one role"):
        require_admin_roles()
    check = require_admin_roles(AdminRole.OPS, AdminRole.ADMIN)
    assert check.admin_roles == {AdminRole.OPS, AdminRole.ADMIN}  # type: ignore[attr-defined]
