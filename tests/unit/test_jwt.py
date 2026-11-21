"""modules/auth/tokens: ES256 access tokens with pinned alg, kid, iss, aud and required claims."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.modules.auth.tokens import (
    InvalidTokenError,
    JwtKeys,
    issue_access_token,
    kid_for,
    load_jwt_keys,
    new_refresh_token,
    refresh_token_hash,
    verify_access_token,
)
from tests._keys import KeySet

ISS, AUD = "drop-api", "drop-miniapp"


@pytest.fixture(scope="module")
def keys(telebirr_keys: KeySet) -> JwtKeys:
    return load_jwt_keys(telebirr_keys.jwt_private, telebirr_keys.jwt_public)


def _issue(keys: JwtKeys, ttl: int = 900) -> tuple[str, uuid.UUID, uuid.UUID]:
    user, session = uuid.uuid4(), uuid.uuid4()
    token = issue_access_token(keys, user_id=user, session_id=session, issuer=ISS, audience=AUD, ttl_s=ttl)
    return token, user, session


def test_roundtrip(keys: JwtKeys) -> None:
    token, user, session = _issue(keys)
    claims = verify_access_token(keys, token, issuer=ISS, audience=AUD)
    assert (claims.user_id, claims.session_id) == (user, session)
    header = jwt.get_unverified_header(token)
    assert (header["alg"], header["kid"], header["typ"]) == ("ES256", keys.kid, "at+jwt")


def _forge(keys: JwtKeys, payload: dict[str, object], header: dict[str, object] | None = None) -> str:
    assert keys.private is not None
    return jwt.encode(
        payload, keys.private, algorithm="ES256", headers=header or {"kid": keys.kid, "typ": "at+jwt"}
    )


def _claims(**override: object) -> dict[str, object]:
    now = int(time.time())
    base: dict[str, object] = {
        "iss": ISS,
        "aud": AUD,
        "sub": str(uuid.uuid4()),
        "sid": str(uuid.uuid4()),
        "iat": now,
        "exp": now + 60,
        "jti": "j",
    }
    base.update(override)
    return {k: v for k, v in base.items() if v is not None}


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "drop-admin"},
        {"iss": "someone"},
        {"exp": int(time.time()) - 60},
        {"sub": None},
        {"sid": None},
        {"jti": None},
        {"sub": "not-a-uuid"},
    ],
)
def test_rejects_bad_claims(keys: JwtKeys, claims: dict[str, object]) -> None:
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, _forge(keys, _claims(**claims)), issuer=ISS, audience=AUD)


def test_rejects_alg_none_and_hs256_confusion(keys: JwtKeys) -> None:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "kid": keys.kid}).encode()).rstrip(b"=")
    body = base64.urlsafe_b64encode(json.dumps(_claims()).encode()).rstrip(b"=")
    none_token = f"{header.decode()}.{body.decode()}."
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, none_token, issuer=ISS, audience=AUD)
    # Key confusion: HS256 "signed" with the public key as the HMAC secret (built by hand: PyJWT refuses)
    public_pem = keys.public.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    hs_head = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "kid": keys.kid}).encode()).rstrip(b"=")
    signing_input = hs_head + b"." + body
    mac = base64.urlsafe_b64encode(hmac.new(public_pem, signing_input, hashlib.sha256).digest()).rstrip(b"=")
    hs = (signing_input + b"." + mac).decode()
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, hs, issuer=ISS, audience=AUD)


def test_rejects_wrong_kid_tamper_and_other_key(keys: JwtKeys) -> None:
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, _forge(keys, _claims(), {"kid": "other"}), issuer=ISS, audience=AUD)
    token, _, _ = _issue(keys)
    head, payload, sig = token.split(".")
    tampered = json.loads(base64.urlsafe_b64decode(payload + "=="))
    tampered["sub"] = str(uuid.uuid4())
    forged_payload = base64.urlsafe_b64encode(json.dumps(tampered).encode()).rstrip(b"=").decode()
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, f"{head}.{forged_payload}.{sig}", issuer=ISS, audience=AUD)
    other_private = ec.generate_private_key(ec.SECP256R1())
    other = JwtKeys(public=other_private.public_key(), kid=keys.kid, private=other_private)
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, _forge(other, _claims()), issuer=ISS, audience=AUD)
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, "garbage", issuer=ISS, audience=AUD)


def test_verify_only_keys_cannot_issue(keys: JwtKeys) -> None:
    verify_only = JwtKeys(public=keys.public, kid=keys.kid)
    with pytest.raises(RuntimeError, match="signing key"):
        _issue(verify_only)


def test_load_keys_validation(tmp_path: Path, telebirr_keys: KeySet) -> None:
    with pytest.raises(RuntimeError, match="JWT_PUBLIC_KEY_PATH"):
        load_jwt_keys(None, None)
    with pytest.raises(ValueError, match="P-256"):
        load_jwt_keys(None, telebirr_keys.telebirr_public_path)  # an RSA key
    other = ec.generate_private_key(ec.SECP256R1())
    mismatched = tmp_path / "other.pem"
    mismatched.write_bytes(
        other.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    with pytest.raises(ValueError, match="private half"):
        load_jwt_keys(mismatched, telebirr_keys.jwt_public)
    verify_only = load_jwt_keys(None, telebirr_keys.jwt_public)
    assert verify_only.private is None and verify_only.kid == kid_for(verify_only.public)


def test_refresh_tokens_are_random_and_hashed() -> None:
    tokens = {new_refresh_token() for _ in range(100)}
    assert len(tokens) == 100 and all(len(t) == 43 for t in tokens)
    token = tokens.pop()
    assert len(refresh_token_hash(token)) == 32 and refresh_token_hash(token) == refresh_token_hash(token)


@pytest.mark.parametrize("typ", ["JWT", None, "admin+jwt"])
def test_rejects_other_token_types(keys: JwtKeys, typ: str | None) -> None:
    """Security review L9: a future admin token or ticket signed with the same key is not an access token."""
    header: dict[str, object] = {"kid": keys.kid} if typ is None else {"kid": keys.kid, "typ": typ}
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, _forge(keys, _claims(), header), issuer=ISS, audience=AUD)


def test_rejects_list_audience(keys: JwtKeys) -> None:
    """strict_aud: an audience list that merely contains ours is refused."""
    with pytest.raises(InvalidTokenError):
        verify_access_token(keys, _forge(keys, _claims(aud=[AUD, "drop-admin"])), issuer=ISS, audience=AUD)
