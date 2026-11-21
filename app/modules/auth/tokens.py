"""DROP access tokens (ES256 JWT, TDD §8.2) and opaque refresh tokens.

Access token: header `{alg: ES256, kid, typ: at+jwt}`; claims `iss aud sub sid iat exp jti`. Verification
pins the algorithm (`ES256` only: no `none`, no HS256-with-the-public-key confusion), the `kid`, the token
type, the issuer and the audience (strict: a single string; an admin token, B05, has another audience), and
requires every claim. Key rotation (accepting the previous key too) is a follow-up. Expiry uses the app
server's clock with 5 s leeway. Token lifetimes are not auction logic, so rule 2 (DB clock) doesn't apply.

Refresh token: 32 random bytes, base64url. Only its sha256 is stored (`refresh_tokens.token_hash`).
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.shared.ids import uuid7

ALGORITHM: Final = "ES256"
TOKEN_TYPE: Final = "at+jwt"  # noqa: S105 - not a secret. RFC 9068: tells an access token apart from later token kinds (B05 admin, B08)
LEEWAY_S: Final = 5
REQUIRED_CLAIMS: Final = ("iss", "aud", "sub", "sid", "iat", "exp", "jti")
REFRESH_TOKEN_BYTES: Final = 32


class InvalidTokenError(Exception):
    """Any access token we won't accept. The message is fixed (never echoes the token)."""


@dataclass(frozen=True, slots=True)
class JwtKeys:
    public: ec.EllipticCurvePublicKey
    kid: str
    private: ec.EllipticCurvePrivateKey | None = None  # None in processes that only verify (gateway)


@dataclass(frozen=True, slots=True)
class AccessClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    expires_at: int


def kid_for(public_key: ec.EllipticCurvePublicKey) -> str:
    der = public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()[:16]


def load_jwt_keys(private_path: Path | None, public_path: Path | None) -> JwtKeys:
    if public_path is None:
        raise RuntimeError("set JWT_PUBLIC_KEY_PATH (dev: run `make keys`)")
    public = serialization.load_pem_public_key(public_path.read_bytes())
    if not isinstance(public, ec.EllipticCurvePublicKey) or not isinstance(public.curve, ec.SECP256R1):
        raise ValueError(f"{public_path.name}: expected a P-256 public key for ES256")
    private: ec.EllipticCurvePrivateKey | None = None
    if private_path is not None:
        loaded = serialization.load_pem_private_key(private_path.read_bytes(), password=None)
        if not isinstance(loaded, ec.EllipticCurvePrivateKey) or kid_for(loaded.public_key()) != kid_for(
            public
        ):
            raise ValueError(f"{private_path.name}: not the private half of {public_path.name}")
        private = loaded
    return JwtKeys(public=public, kid=kid_for(public), private=private)


def issue_access_token(
    keys: JwtKeys, *, user_id: uuid.UUID, session_id: uuid.UUID, issuer: str, audience: str, ttl_s: int
) -> str:
    if keys.private is None:
        raise RuntimeError("this process has no JWT signing key")
    now = int(time.time())
    claims = {
        "iss": issuer,
        "aud": audience,
        "sub": str(user_id),
        "sid": str(session_id),
        "iat": now,
        "exp": now + ttl_s,
        "jti": str(uuid7()),
    }
    return jwt.encode(claims, keys.private, algorithm=ALGORITHM, headers={"kid": keys.kid, "typ": TOKEN_TYPE})


def verify_access_token(keys: JwtKeys, token: str, *, issuer: str, audience: str) -> AccessClaims:
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != ALGORITHM or header.get("kid") != keys.kid or header.get("typ") != TOKEN_TYPE:
            raise InvalidTokenError("wrong algorithm, key id or token type")
        claims = jwt.decode(
            token,
            keys.public,
            algorithms=[ALGORITHM],
            audience=audience,
            issuer=issuer,
            leeway=LEEWAY_S,
            options={"require": list(REQUIRED_CLAIMS), "strict_aud": True},
        )
        return AccessClaims(
            user_id=uuid.UUID(str(claims["sub"])),
            session_id=uuid.UUID(str(claims["sid"])),
            expires_at=int(claims["exp"]),
        )
    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        raise InvalidTokenError("access token rejected") from None


def new_refresh_token() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(REFRESH_TOKEN_BYTES)).rstrip(b"=").decode("ascii")


def refresh_token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()
