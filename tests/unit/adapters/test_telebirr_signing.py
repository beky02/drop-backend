"""adapters/telebirr/signing.py: canonical string, RSA-PSS SHA-256, integer-only amounts."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.adapters.telebirr.signing import (
    SIGN_TYPE,
    amount_to_santim,
    canonical_string,
    load_private_key,
    load_public_key,
    santim_to_amount,
    sign,
    sign_fields,
    verify,
    verify_fields,
)
from tests._keys import KeySet

FIELDS = {"merchOrderId": "0193", "amount": "10.00", "appId": "a", "title": "Top up"}


def test_canonical_string_sorted_and_excludes_signature() -> None:
    fields = {**FIELDS, "sign": "zzz", "sign_type": SIGN_TYPE}
    assert canonical_string(fields) == b"amount=10.00&appId=a&merchOrderId=0193&title=Top up"


@pytest.mark.parametrize(
    ("fields", "exc"),
    [
        ({"a": 1}, TypeError),
        ({"a": None}, TypeError),
        ({"a=b": "c"}, ValueError),
        ({"a&b": "c"}, ValueError),
        ({"a": "1&b=2"}, ValueError),  # field injection: would equal {"a": "1", "b": "2"}
        ({"": "x"}, ValueError),
    ],
)
def test_canonical_string_rejects(fields: dict[str, object], exc: type[Exception]) -> None:
    with pytest.raises(exc):
        canonical_string(fields)


def test_sign_verify_roundtrip(telebirr_keys: KeySet) -> None:
    signed = sign_fields(telebirr_keys.merchant_private(), FIELDS)
    assert signed["sign_type"] == SIGN_TYPE
    assert verify_fields(telebirr_keys.merchant_public(), signed)
    resigned = sign_fields(telebirr_keys.merchant_private(), signed)  # old sign/sign_type are replaced
    assert verify_fields(telebirr_keys.merchant_public(), resigned)
    assert resigned["sign"] != signed["sign"]  # PSS is randomised


def test_tampering_and_wrong_key_fail(telebirr_keys: KeySet) -> None:
    signed = sign_fields(telebirr_keys.merchant_private(), FIELDS)
    pub = telebirr_keys.merchant_public()
    assert not verify_fields(pub, {**signed, "amount": "1000.00"})
    assert not verify_fields(pub, {**signed, "extra": "x"})
    assert not verify_fields(pub, {**signed, "sign_type": "SHA256WithRSA"})
    assert not verify_fields(pub, {k: v for k, v in signed.items() if k != "sign"})
    assert not verify_fields(pub, {**signed, "sign": signed["sign"][:-8]})
    assert not verify_fields(pub, {**signed, "sign": "not base64!!"})
    assert not verify_fields(pub, {**signed, "amount": 1000})
    assert not verify_fields(telebirr_keys.telebirr_public(), signed)  # someone else's key


def test_verify_raw(telebirr_keys: KeySet) -> None:
    sig = sign(telebirr_keys.telebirr_private(), b"hello")
    assert verify(telebirr_keys.telebirr_public(), b"hello", sig)
    assert not verify(telebirr_keys.telebirr_public(), b"hellO", sig)
    assert not verify(telebirr_keys.telebirr_public(), b"hello", "é")
    assert not verify(telebirr_keys.telebirr_public(), b"hello", base64.b64encode(b"short").decode())


def test_load_keys_type_and_size(tmp_path: Path, telebirr_keys: KeySet) -> None:
    assert load_private_key(telebirr_keys.merchant_private_path).key_size >= 2048
    assert load_public_key(telebirr_keys.telebirr_public_path).key_size >= 2048
    with pytest.raises(ValueError, match="RSA private key"):
        load_private_key(telebirr_keys.jwt_private)  # an EC key
    with pytest.raises(ValueError, match="RSA public key"):
        load_public_key(telebirr_keys.jwt_public)
    small = rsa.generate_private_key(public_exponent=65537, key_size=1024)  # noqa: S505 - the reject test
    path = tmp_path / "small.pem"
    path.write_bytes(
        small.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    with pytest.raises(ValueError, match="2048"):
        load_private_key(path)
    ec_pub = tmp_path / "ec.pub"
    ec_pub.write_bytes(
        ec.generate_private_key(ec.SECP256R1())
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    with pytest.raises(ValueError):
        load_public_key(ec_pub)


@pytest.mark.parametrize(
    ("santim", "amount"), [(0, "0.00"), (5, "0.05"), (1050, "10.50"), (100_000, "1000.00")]
)
def test_amount_roundtrip(santim: int, amount: str) -> None:
    assert santim_to_amount(santim) == amount
    assert amount_to_santim(amount) == santim


@pytest.mark.parametrize(
    "bad", ["10", "10.5", "10.500", "-1.00", "+1.00", "1e3", "01.00", " 1.00", "1,00", "1234567890.00"]
)
def test_amount_to_santim_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        amount_to_santim(bad)


def test_amount_types() -> None:
    with pytest.raises(TypeError):
        santim_to_amount(10.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        santim_to_amount(-1)
    with pytest.raises(ValueError):
        amount_to_santim(1050)  # type: ignore[arg-type]
