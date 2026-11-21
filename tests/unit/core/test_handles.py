"""core.handles: public pseudonyms `Name_NN` from the KYC first name (B04)."""

from __future__ import annotations

import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.handles import FALLBACK_BASE, HANDLE_BASE_MAX, handle_base, make_handle, suffix_range
from app.core.hashchain import is_canonical_handle


@pytest.mark.parametrize(
    ("name", "base"),
    [
        ("Abebe Kebede", "Abebe"),
        ("  selam   tesfaye ", "Selam"),
        ("ABEL GIRMA", "Abel"),
        ("ሰላም ተስፋዬ", "ሰላም"),  # Ethiopic: no case, kept as is
        ("O'Brien Smith", "Obrien"),  # punctuation dropped
        ("Jean-Luc", "Jeanluc"),
        ("Bereket2 X", "Bereket"),  # digits dropped from the base
        ("Maximilianoooooo Long", "Maximilianoo"),  # capped at 12
        ("", FALLBACK_BASE),
        ("123 456", FALLBACK_BASE),
        ("​‮", FALLBACK_BASE),  # zero-width / bidi only
        ("éva", "Éva"),  # NFC composed
    ],
)
def test_handle_base(name: str, base: str) -> None:
    assert handle_base(name) == base


def test_handle_base_drops_leading_marks() -> None:
    assert handle_base("́abel") == "Abel"


def test_make_handle_and_suffix_range() -> None:
    assert make_handle("Abebe", 42) == "Abebe_42"
    assert suffix_range(0) == (10, 99)
    assert suffix_range(4) == (10, 99)
    assert suffix_range(5) == (100, 999)
    assert suffix_range(10) == (1000, 9999)
    assert suffix_range(10_000) == (100_000, 999_999)  # capped at 6 digits


@pytest.mark.parametrize(("base", "n"), [("", 10), ("Bad|Base", 10), ("Abebe", -1), ("A b", 10)])
def test_make_handle_rejects(base: str, n: int) -> None:
    with pytest.raises(ValueError):
        make_handle(base, n)


def test_make_handle_requires_int() -> None:
    with pytest.raises(TypeError):
        make_handle("Abebe", True)
    with pytest.raises(TypeError):
        suffix_range(1.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        suffix_range(-1)


def test_handle_base_requires_str() -> None:
    with pytest.raises(TypeError):
        handle_base(None)  # type: ignore[arg-type]


@given(st.text(max_size=80), st.integers(min_value=0, max_value=999_999))
def test_every_generated_handle_is_canonical(name: str, n: int) -> None:
    base = handle_base(name)
    assert 1 <= len(base) <= HANDLE_BASE_MAX
    assert unicodedata.normalize("NFC", base) == base
    assert is_canonical_handle(make_handle(base, n))
