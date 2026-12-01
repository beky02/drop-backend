"""Render staging (B28): a fresh staging key set, outside the repo. `make staging-secrets`.

    uv run python -m tools.staging_secrets                     # into ~/.drop-staging/keys
    uv run python -m tools.staging_secrets --dir /some/folder  # an empty folder outside the repo

Writes, into a folder only you can read (0700; private keys 0600):
- `upload/`: the five secret files for Render's `drop-staging-keys` environment group (the runbook says how):
  `jwt_es256.pem` / `jwt_es256.pub` (the user-token pair: the API signs access tokens), `admin_es256.pub` (the
  admin key's public half: the API checks staging admin tokens with it), `telebirr_merchant_private.pem` (our
  merchant key) and `telebirr_public.pem` (a stand-in for telebirr's key: its private half is never written,
  so no telebirr notify can verify on staging; plan D5).
- `laptop-only/`: `admin_es256.pem` (signs staging admin tokens: `make staging-admin-token`; never upload it),
  and `telebirr_merchant_public.pem` (for telebirr, in its later phase).

Fresh keys every run, never `tools/keys/`' dev keys. It refuses a folder inside the repo or one that isn't
empty, and prints file names only, never key material. The database passwords and the two HMAC secrets aren't
here: Render generates them (`generateValue` in `render.yaml`).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

ROOT: Final = Path(__file__).resolve().parents[1]
DEFAULT_DIR: Final = Path("~/.drop-staging/keys")
UPLOAD: Final = "upload"
LAPTOP_ONLY: Final = "laptop-only"
RSA_BITS: Final = 2048  # telebirr's RSA keys (as `tools/dev_keys.py`)
UPLOAD_FILES: Final = (
    "jwt_es256.pem",
    "jwt_es256.pub",
    "admin_es256.pub",
    "telebirr_merchant_private.pem",
    "telebirr_public.pem",
)
LAPTOP_FILES: Final = ("admin_es256.pem", "telebirr_merchant_public.pem")

PrivateKey = ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey


class SecretsError(RuntimeError):
    """A refusal, printed as is."""


def _inside_repo(path: Path) -> bool:
    return path.resolve().is_relative_to(ROOT)


def _write(path: Path, data: bytes, mode: int) -> None:
    """A new file only (never over an existing one), created with `mode`."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _private_pem(key: PrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _public_pem(key: PrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def _ec() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _rsa() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=RSA_BITS)


def generate(
    directory: Path,
    *,
    ec_key: Callable[[], ec.EllipticCurvePrivateKey] = _ec,
    rsa_key: Callable[[], rsa.RSAPrivateKey] = _rsa,
) -> list[Path]:
    """Write a fresh key set into `directory` (created 0700, or an existing empty folder); returns them."""
    directory = directory.expanduser()
    if _inside_repo(directory):
        raise SecretsError(f"refused: {directory} is inside the repo; staging keys never go in it")
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise SecretsError(f"refused: {directory} isn't an empty folder (keys are never overwritten)")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    upload, laptop = directory / UPLOAD, directory / LAPTOP_ONLY
    upload.mkdir(mode=0o700)
    laptop.mkdir(mode=0o700)

    jwt, admin, merchant, telebirr = ec_key(), ec_key(), rsa_key(), rsa_key()
    files = [
        (upload / "jwt_es256.pem", _private_pem(jwt), 0o600),
        (upload / "jwt_es256.pub", _public_pem(jwt), 0o644),
        (upload / "admin_es256.pub", _public_pem(admin), 0o644),
        (upload / "telebirr_merchant_private.pem", _private_pem(merchant), 0o600),
        (upload / "telebirr_public.pem", _public_pem(telebirr), 0o644),  # its private half is never written
        (laptop / "admin_es256.pem", _private_pem(admin), 0o600),
        (laptop / "telebirr_merchant_public.pem", _public_pem(merchant), 0o644),
    ]
    for path, data, mode in files:
        _write(path, data, mode)
    return [path for path, _, _ in files]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--dir", type=Path, default=DEFAULT_DIR, help=f"an empty folder (default {DEFAULT_DIR})"
    )
    args = parser.parse_args(argv)
    try:
        written = generate(args.dir)
    except SecretsError as exc:
        print(f"staging_secrets: {exc}", file=sys.stderr)
        return 1
    folder = args.dir.expanduser()
    print(f"staging keys in {folder} (only you can read it):")
    print(
        f"  {UPLOAD}/       upload these {len(UPLOAD_FILES)} as secret files to the drop-staging-keys group:"
    )
    for path in written:
        if path.parent.name == UPLOAD:
            print(f"                 {path.name}")
    print(f"  {LAPTOP_ONLY}/  keep here, never upload: {', '.join(LAPTOP_FILES)}")
    print("next: docs/runbooks/render-staging.md, step 3")
    return 0


if __name__ == "__main__":
    sys.exit(main())
