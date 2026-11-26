"""The phone login's stored hashes (B16, ADR-018 Decisions 3–5; plan §3.2).

HMAC-SHA256 with `AUTH_HASH_SECRET` and a domain prefix per use, so a value hashed for one use never matches
another, and a database dump alone gives nothing back: a 6-digit code hashed without a secret falls to 10⁶
tries. Inputs are the normalised E.164 number, the code, the sign-up token, the client network (an IPv4
address or an IPv6 /64), the Idempotency-Key, lower-cased, and (B16c) sign-up's body hash. Nothing here is
logged; the hasher's repr shows no key.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Final

_SEP: Final = "\x1f"  # unit separator: never in a number, code, token, network or UUID


class AuthHasher:
    __slots__ = ("_key",)

    def __init__(self, secret: str) -> None:
        if not secret:
            raise ValueError("AUTH_HASH_SECRET is empty")
        self._key = secret.encode("utf-8")

    def __repr__(self) -> str:
        return "AuthHasher(<secret>)"

    def _mac(self, domain: str, *parts: str) -> bytes:
        message = _SEP.join((domain, *parts)).encode("utf-8")
        return hmac.new(self._key, message, hashlib.sha256).digest()

    def phone(self, msisdn: str) -> bytes:
        return self._mac("drop.otp.phone.v1", msisdn)

    def code(self, msisdn: str, code: str) -> bytes:
        """Bound to the number: a code hash copied to another number's row never matches there."""
        return self._mac("drop.otp.code.v1", msisdn, code)

    def network(self, net: str) -> bytes:
        return self._mac("drop.otp.net.v1", net)

    def signup_token(self, token: str) -> bytes:
        return self._mac("drop.signup.token.v1", token)

    def verify_key(self, msisdn: str, key: str) -> bytes:
        """Verify's replay: the key on this number (a match with another code: the 422 that counts a try)."""
        return self._mac("drop.otp.verify.key.v1", msisdn, key.lower())

    def verify_body(self, msisdn: str, key: str, code: str) -> bytes:
        """Verify's replay: the key, the number and the code together (the replay itself)."""
        return self._mac("drop.otp.verify.body.v1", msisdn, key.lower(), code)

    def signup_key(self, token: str, key: str) -> bytes:
        """B16c, sign-up's replay: the key on this token (a match with another body: 422). Bound to the token,
        since the token's number is dropped once it is used."""
        return self._mac("drop.signup.key.v1", token, key.lower())

    def signup_body(self, token: str, key: str, body_hash: bytes) -> bytes:
        """B16c, sign-up's replay: the key, the token and the body (`idempotency.request_hash`) together."""
        return self._mac("drop.signup.body.v1", token, key.lower(), body_hash.hex())


def equal(a: bytes | None, b: bytes) -> bool:
    """Constant-time compare of a stored hash (None: nothing stored) with a computed one."""
    return a is not None and hmac.compare_digest(a, b)
