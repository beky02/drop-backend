"""Dev/test only: mint an admin token the way the admin identity proxy would (B05, ADR-010).

    make admin-token ROLE=OPS            # prints a 15-minute token for the dev admin
    uv run python -m tools.admin_token --role FINANCE --sub <uuid> --ttl 600

Refuses unless `DROP_ENV` is dev or test and the signing key is under `tools/keys/` (from `make keys`). In
staging and production admin tokens come only from the proxy, after VPN/IP allowlist and TOTP 2FA; the API
holds just the proxy's public key.
"""

from __future__ import annotations

import argparse
import os
import time
import uuid
from pathlib import Path
from typing import Any, Final

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.shared.ids import uuid7

KEYS_DIR: Final = Path(__file__).resolve().parent / "keys"
DEV_ADMIN_KEY: Final = KEYS_DIR / "admin_dev_es256.pem"
DEV_ADMIN_ID: Final = uuid.UUID("0190a5d0-0000-7000-8000-00000000ad01")  # stable id for local audit rows
ROLES: Final = ("ADMIN", "OPS", "FINANCE", "SUPPORT", "COMPLIANCE")


def load_signing_key(path: Path) -> ec.EllipticCurvePrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError(f"{path.name}: expected a P-256 private key")
    return key


def mint_admin_token(
    key: ec.EllipticCurvePrivateKey,
    *,
    role: str,
    sub: uuid.UUID | str = DEV_ADMIN_ID,
    issuer: str = "drop-admin-idp",
    audience: str = "drop-admin",
    ttl_s: int = 900,
    iat: int | None = None,
    headers: dict[str, Any] | None = None,
    **extra: Any,
) -> str:
    """An ES256 admin JWT. `extra` overrides or adds claims (tests use it to forge bad tokens)."""
    now = int(time.time()) if iat is None else iat
    claims: dict[str, Any] = {
        "iss": issuer,
        "aud": audience,
        "sub": str(sub),
        "role": role,
        "iat": now,
        "exp": now + ttl_s,
        "jti": str(uuid7()),
        **extra,
    }
    return jwt.encode(claims, key, algorithm="ES256", headers=headers or {"typ": "at+jwt"})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--role", choices=ROLES, default="OPS")
    parser.add_argument("--sub", type=uuid.UUID, default=DEV_ADMIN_ID)
    parser.add_argument("--ttl", type=int, default=900)
    parser.add_argument("--key", type=Path, default=DEV_ADMIN_KEY)
    args = parser.parse_args()
    env = os.environ.get("DROP_ENV")
    if env not in ("dev", "test"):
        raise SystemExit(f"admin_token is dev/test only (DROP_ENV={env!r})")
    if not args.key.resolve().is_relative_to(KEYS_DIR.resolve()):
        raise SystemExit("admin_token signs only with a dev key under tools/keys/ (run `make keys`)")
    from app.shared.config import get_settings

    settings = get_settings()
    print(
        mint_admin_token(
            load_signing_key(args.key),
            role=args.role,
            sub=args.sub,
            issuer=settings.admin_jwt_issuer,
            audience=settings.admin_jwt_audience,
            ttl_s=args.ttl,
        )
    )


if __name__ == "__main__":
    main()
