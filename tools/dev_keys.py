"""Dev-only keys for local runs: `make keys` (idempotent). Writes `tools/keys/` (gitignored, dockerignored).

- `dev_es256.pem` / `dev_es256.pub`: ES256 (P-256) pair that signs DROP access tokens in dev.
- `merchant_dev_private.pem` / `merchant_dev_public.pem`: RSA pair for *our* side of telebirr (we sign
  create-order, query and settlement requests; the mock server verifies them).
- `telebirr_mock_private.pem` / `telebirr_mock_public.pem`: RSA pair for *telebirr's* side (the mock server
  signs notifies; we verify them).
- `admin_dev_es256.pem` / `admin_dev_es256.pub`: ES256 pair standing in for the admin identity proxy (B05,
  ADR-010). `tools/admin_token.py` signs dev admin tokens with it; the API only gets the public half.

Never used outside dev/test: production settings refuse any key path under `tools/keys/`
(`app.shared.config`). Real keys come from the secrets manager (TDD §8.2).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Final

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

KEYS_DIR: Final = Path(__file__).resolve().parent / "keys"
RSA_BITS: Final = 2048


def _write_private(path: Path, key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey) -> None:
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)


def _write_public(path: Path, key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey) -> None:
    pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    path.write_bytes(pem)


def ensure_keys(directory: Path = KEYS_DIR) -> list[Path]:
    """Create any missing key pair in `directory`. Returns the files written (empty when all exist)."""
    directory.mkdir(parents=True, exist_ok=True)
    pairs: list[tuple[str, str, str]] = [
        ("dev_es256.pem", "dev_es256.pub", "ec"),
        ("merchant_dev_private.pem", "merchant_dev_public.pem", "rsa"),
        ("telebirr_mock_private.pem", "telebirr_mock_public.pem", "rsa"),
        ("admin_dev_es256.pem", "admin_dev_es256.pub", "ec"),
    ]
    written: list[Path] = []
    for private_name, public_name, kind in pairs:
        private_path, public_path = directory / private_name, directory / public_name
        if private_path.exists() and public_path.exists():
            continue
        key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey = (
            ec.generate_private_key(ec.SECP256R1())
            if kind == "ec"
            else rsa.generate_private_key(public_exponent=65537, key_size=RSA_BITS)
        )
        _write_private(private_path, key)
        _write_public(public_path, key)
        written += [private_path, public_path]
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=KEYS_DIR)
    args = parser.parse_args()
    written = ensure_keys(args.dir)
    print(f"wrote {len(written)} key files to {args.dir}" if written else f"dev keys already in {args.dir}")


if __name__ == "__main__":
    main()
