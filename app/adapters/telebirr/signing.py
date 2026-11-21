"""RSA-PSS SHA-256 signing for telebirr requests and notify verification (TDD §2.2, `docs/telebirr.md`).

Scheme (the mock implements exactly this; real field names and details are TODO(docs/telebirr.md Q2/Q3)):
- The canonical string is every field except `sign` and `sign_type`, sorted by key, as `k=v` joined by `&`
  (UTF-8). Values must be strings; keys may not contain `=` or `&`, values may not contain `&` (so two
  different field sets can never produce the same string).
- Signature: RSA-PSS, MGF1-SHA256, salt length = digest length (32), SHA-256; base64 (standard alphabet) in
  `sign`, with `sign_type = "SHA256WithRSA-PSS"`.
- Amounts travel as ETB strings with exactly two decimals (`"10.00"`); conversion is integer-only (rule 1).

Keys: PEM files from settings (secrets manager in production, `tools/keys/` in dev). RSA ≥ 2048 bits.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.core.money import require_int

SIGN_FIELD: Final = "sign"
SIGN_TYPE_FIELD: Final = "sign_type"
SIGN_TYPE: Final = "SHA256WithRSA-PSS"
MIN_RSA_BITS: Final = 2048
_DIGEST_LEN: Final = 32
_AMOUNT: Final = re.compile(r"(0|[1-9][0-9]{0,8})\.([0-9]{2})")


def _pss() -> padding.PSS:
    return padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=_DIGEST_LEN)


def canonical_string(fields: Mapping[str, object]) -> bytes:
    parts: list[str] = []
    for key in sorted(k for k in fields if k not in (SIGN_FIELD, SIGN_TYPE_FIELD)):
        value = fields[key]
        if type(key) is not str or type(value) is not str:
            raise TypeError("signed fields must be str → str")
        if not key or "=" in key or "&" in key or "&" in value:
            raise ValueError("signed field names may not contain '=' or '&', values may not contain '&'")
        parts.append(f"{key}={value}")
    return "&".join(parts).encode("utf-8")


def sign(private_key: rsa.RSAPrivateKey, message: bytes) -> str:
    return base64.b64encode(private_key.sign(message, _pss(), hashes.SHA256())).decode("ascii")


def verify(public_key: rsa.RSAPublicKey, message: bytes, signature_b64: str) -> bool:
    try:
        signature = base64.b64decode(signature_b64.encode("ascii"), validate=True)
        public_key.verify(signature, message, _pss(), hashes.SHA256())
    except (InvalidSignature, binascii.Error, UnicodeEncodeError, ValueError):
        return False
    return True


def sign_fields(private_key: rsa.RSAPrivateKey, fields: Mapping[str, str]) -> dict[str, str]:
    """`fields` plus `sign` and `sign_type`."""
    out = {k: v for k, v in fields.items() if k not in (SIGN_FIELD, SIGN_TYPE_FIELD)}
    out[SIGN_FIELD] = sign(private_key, canonical_string(out))
    out[SIGN_TYPE_FIELD] = SIGN_TYPE
    return out


def verify_fields(public_key: rsa.RSAPublicKey, fields: Mapping[str, object]) -> bool:
    """True only for a well-formed field set whose `sign` verifies with `sign_type = SHA256WithRSA-PSS`."""
    signature, sign_type = fields.get(SIGN_FIELD), fields.get(SIGN_TYPE_FIELD)
    if type(signature) is not str or sign_type != SIGN_TYPE:
        return False
    try:
        message = canonical_string(fields)
    except (TypeError, ValueError):
        return False
    return verify(public_key, message, signature)


def load_private_key(path: Path) -> rsa.RSAPrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < MIN_RSA_BITS:
        raise ValueError(f"{path.name}: expected an RSA private key of at least {MIN_RSA_BITS} bits")
    return key


def load_public_key(path: Path) -> rsa.RSAPublicKey:
    key = serialization.load_pem_public_key(path.read_bytes())
    if not isinstance(key, rsa.RSAPublicKey) or key.key_size < MIN_RSA_BITS:
        raise ValueError(f"{path.name}: expected an RSA public key of at least {MIN_RSA_BITS} bits")
    return key


def santim_to_amount(santim: int) -> str:
    """`1050` → `"10.50"`. Integer-only."""
    value = require_int(santim, "santim")
    if value < 0:
        raise ValueError("amount must be >= 0")
    return f"{value // 100}.{value % 100:02d}"


def amount_to_santim(amount: str) -> int:
    """`"10.50"` → `1050`. Exactly two decimals, no sign, no exponent, at most 9 integer digits."""
    m = _AMOUNT.fullmatch(amount) if type(amount) is str else None
    if m is None:
        raise ValueError("amount must look like 10.50")
    return int(m.group(1)) * 100 + int(m.group(2))
