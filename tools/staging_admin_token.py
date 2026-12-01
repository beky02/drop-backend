"""Render staging (B28): sign a short staging admin token on the laptop. `make staging-admin-token ROLE=OPS`.

    TOKEN=$(uv run python -m tools.staging_admin_token --role OPS)              # 15 minutes
    TOKEN=$(uv run python -m tools.staging_admin_token --role ADMIN --sub <uuid> --ttl 600)

Staging has no admin identity proxy (ADR-010's TOTP proxy stays a production requirement), so the owner signs
tokens with the staging admin key that `make staging-secrets` kept in `laptop-only/`. Its private half never
goes to Render: the API holds only `admin_es256.pub`. The token is the proxy's shape (ES256, `typ: at+jwt`,
`aud=drop-admin`, `iss=drop-staging-admin`, a role, at most an hour; `tools/admin_token.mint_admin_token`).

Refuses a dev key (`tools/keys/`), any key inside the repo, a key file others can read, and a lifetime over an
hour. Reads no `.env` and no settings. Prints the token only: it is a bearer secret for its lifetime, so keep
it in a shell variable, never in a file, a chat or a ticket.
"""

from __future__ import annotations

import argparse
import stat
import sys
import uuid
from pathlib import Path
from typing import Final

from tools.admin_token import ROLES, load_signing_key, mint_admin_token

ROOT: Final = Path(__file__).resolve().parents[1]
DEFAULT_KEY: Final = Path("~/.drop-staging/keys/laptop-only/admin_es256.pem")
STAGING_ISSUER: Final = "drop-staging-admin"  # render.yaml's ADMIN_JWT_ISSUER (a test holds them equal)
AUDIENCE: Final = "drop-admin"  # Settings.admin_jwt_audience's default, kept in staging
# The staging owner's admin id in audit rows; a second admin (two-admin approvals, ADR-013) passes --sub.
STAGING_OWNER_ID: Final = uuid.UUID("0190a5d0-0000-7000-8000-0000000057a1")
DEFAULT_TTL_S: Final = 900
MAX_TTL_S: Final = 3600  # ADR-010 (render.yaml's ADMIN_TOKEN_MAX_TTL_S)
MIN_TTL_S: Final = 60


class TokenError(RuntimeError):
    """A refusal, printed as is."""


def check_key(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved.is_relative_to(ROOT) or "/tools/keys/" in resolved.as_posix():
        raise TokenError(
            "refused: staging tokens are signed with the staging key outside the repo, never a dev key"
        )
    if not resolved.is_file():
        raise TokenError(f"no key at {resolved} (run `make staging-secrets` first)")
    if resolved.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise TokenError(f"refused: {resolved} can be read by others (chmod 600 it)")
    return resolved


def staging_token(
    key_path: Path, *, role: str, sub: uuid.UUID, ttl_s: int, issuer: str = STAGING_ISSUER
) -> str:
    if role not in ROLES:
        raise TokenError(f"role must be one of {', '.join(ROLES)}")
    if not MIN_TTL_S <= ttl_s <= MAX_TTL_S:
        raise TokenError(
            f"--ttl must be {MIN_TTL_S}..{MAX_TTL_S} seconds (admin tokens live at most an hour)"
        )
    key = load_signing_key(check_key(key_path))
    return mint_admin_token(key, role=role, sub=sub, issuer=issuer, audience=AUDIENCE, ttl_s=ttl_s)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--role", choices=ROLES, default="OPS")
    parser.add_argument("--sub", type=uuid.UUID, default=STAGING_OWNER_ID, help="the admin's id (a UUID)")
    parser.add_argument("--ttl", type=int, default=DEFAULT_TTL_S, help=f"seconds (default {DEFAULT_TTL_S})")
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    args = parser.parse_args(argv)
    try:
        print(staging_token(args.key, role=args.role, sub=args.sub, ttl_s=args.ttl))
    except TokenError as exc:
        print(f"staging_admin_token: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
