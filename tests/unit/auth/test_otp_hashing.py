"""B16 (plan §3.2): the phone login stores HMACs only, one domain per use, keyed by AUTH_HASH_SECRET."""

from __future__ import annotations

import pytest

from app.modules.auth.hashing import AuthHasher, equal

E164 = "+251912345642"
KEY = "3f2a9c1e-0b7d-4c2e-9a55-1f6e8d7c4b21"


def test_every_hash_is_32_bytes_and_stable() -> None:
    h = AuthHasher("s" * 40)
    values = [
        h.phone(E164),
        h.code(E164, "123456"),
        h.network("196.188.0.1"),
        h.signup_token("tok"),
        h.verify_key(E164, KEY),
        h.verify_body(E164, KEY, "123456"),
    ]
    assert all(len(v) == 32 for v in values)
    assert values == [
        h.phone(E164),
        h.code(E164, "123456"),
        h.network("196.188.0.1"),
        h.signup_token("tok"),
        h.verify_key(E164, KEY),
        h.verify_body(E164, KEY, "123456"),
    ]
    assert len(set(values)) == len(values)  # one domain per use: no value matches another use's


def test_domains_never_collide_on_the_same_text() -> None:
    h = AuthHasher("s" * 40)
    assert h.phone("123456") != h.network("123456") != h.signup_token("123456")


def test_a_code_is_bound_to_its_number() -> None:
    h = AuthHasher("s" * 40)
    assert h.code(E164, "123456") != h.code("+251912345643", "123456")


def test_the_key_is_case_blind() -> None:
    h = AuthHasher("s" * 40)
    assert h.verify_key(E164, KEY.upper()) == h.verify_key(E164, KEY)
    assert h.verify_body(E164, KEY.upper(), "1") == h.verify_body(E164, KEY, "1")


def test_another_secret_gives_other_hashes() -> None:
    assert AuthHasher("a" * 40).phone(E164) != AuthHasher("b" * 40).phone(E164)


def test_no_secret_is_refused_and_never_shown() -> None:
    with pytest.raises(ValueError):
        AuthHasher("")
    assert "s" * 40 not in repr(AuthHasher("s" * 40))


def test_equal_is_false_for_nothing_stored() -> None:
    h = AuthHasher("s" * 40)
    assert equal(h.phone(E164), h.phone(E164))
    assert not equal(None, h.phone(E164))
    assert not equal(h.phone(E164), h.phone("+251912345643"))
