"""`core.hashchain.daily_root` (B11, contracts/README.md): sha256 of the sorted lowercase-hex final hashes
joined with `|`; a day without drops is the hash of the empty string."""

from __future__ import annotations

import hashlib

import pytest

from app.core.hashchain import EMPTY_DAY_ROOT, daily_root

A = "3881bb8bebd4dcf886b51bf84c0d964e5e475d3589ef79b2ead6d73100100eca"
B = "9c4ee68a91ed63a234965db1aa52ae8e77953024a59c68151b469216d4af10c8"
C = "2e4609e27e805d3dbf159d4234d6c6c3fb9563965f5beabcea37be43c2e6181d"


def test_empty_day_is_the_hash_of_nothing() -> None:
    assert daily_root([]) == EMPTY_DAY_ROOT == hashlib.sha256(b"").hexdigest()
    assert EMPTY_DAY_ROOT == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_one_drop() -> None:
    assert daily_root([A]) == hashlib.sha256(A.encode()).hexdigest()


def test_sorted_and_joined() -> None:
    expected = hashlib.sha256(f"{C}|{A}|{B}".encode()).hexdigest()
    assert daily_root([A, B, C]) == expected
    assert daily_root((B, C, A)) == expected
    assert daily_root(iter([C, B, A])) == expected


@pytest.mark.parametrize(
    "bad",
    [
        [A.upper()],
        [A[:63]],
        [A + "0"],
        ["g" * 64],
        [A, A],
        [1],
        [A.encode()],
    ],
    ids=["upper", "short", "long", "not-hex", "duplicate", "int", "bytes"],
)
def test_refuses_what_a_verifier_couldnt_reproduce(bad: list[object]) -> None:
    with pytest.raises(ValueError, match="final hash"):
        daily_root(bad)  # type: ignore[arg-type]


def test_refuses_a_bare_string() -> None:
    """A str is iterable: `daily_root(A)` would hash its characters."""
    with pytest.raises(TypeError):
        daily_root(A)
