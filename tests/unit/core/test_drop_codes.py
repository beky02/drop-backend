"""B19a criteria 1, 2: a drop code's form, and how a typed or linked code is read (`core.drop_codes`)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.drop_codes import ALPHABET, LENGTH, MAX_INPUT, PATTERN, PREFIX, parse

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "migrations" / "versions" / "0015_drop_codes_catalogue.py"
CONTRACT_PATTERN = "^DR-[0-9A-HJKMNP-TV-Z]{5}$"  # contracts/openapi.yaml DropSummary.code


def _migration() -> object:
    spec = importlib.util.spec_from_file_location("m0015", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_alphabet_is_crockford_base32() -> None:
    assert ALPHABET == "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    assert len(set(ALPHABET)) == 32 and not set("ILOU") & set(ALPHABET)
    assert (PREFIX, LENGTH, MAX_INPUT) == ("DR-", 5, 12)


def test_pattern_is_the_contracts_and_the_migrations() -> None:
    assert PATTERN.pattern == CONTRACT_PATTERN
    migration = _migration()
    assert migration.ALPHABET == ALPHABET  # type: ignore[attr-defined]
    assert migration.CODE_PATTERN == CONTRACT_PATTERN  # type: ignore[attr-defined]
    drop_code = next(stmt for stmt in migration.UPGRADE if "CREATE FUNCTION drop_code()" in stmt)  # type: ignore[attr-defined]
    assert f"alphabet constant text := '{ALPHABET}';" in drop_code
    assert all(PATTERN.fullmatch(f"DR-{c * 5}") for c in ALPHABET)


@pytest.mark.parametrize("raw", ["DR-7K2Q9", "dr-7k2q9", "Dr-7K2q9", "7K2Q9", "7k2q9", "DR7K2Q9", "dr7k2q9"])
def test_parse_accepts_every_spelling(raw: str) -> None:
    assert parse(raw) == "DR-7K2Q9"


@pytest.mark.parametrize(
    ("raw", "code"),
    [("DR-O0OO0", "DR-00000"), ("i1lIL", "DR-11111"), ("dr-oil9z", "DR-0119Z"), ("DRO1L2I", "DR-01121")],
)
def test_parse_reads_look_alikes(raw: str, code: str) -> None:
    assert parse(raw) == code


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "DR-",
        "7K2Q",  # 4 characters
        "7K2Q9X",  # 6
        "DR-7K2Q",
        "DR-7K2Q9X",
        "DR7K2Q",  # 6: a code, not "DR" + 4
        "7K2QU",  # U isn't Crockford
        "7K2Q!",
        "7K 2Q",
        " 7K2Q9",
        "7K2Q9 ",
        "DR--7K2Q9",
        "DR_7K2Q9",
        "7K-2Q9",
        "７K2Q9",  # a full-width digit
        "7K2Qé",
        "ßK2Q",  # upper() makes it SSK2Q: only ASCII is read
        "ıK2Q9",  # a dotless i: upper() makes it I
        "DR-7K2Q9" + "0" * 5,  # over MAX_INPUT
        "x" * 10_000,
    ],
)
def test_parse_refuses_non_codes(raw: str) -> None:
    assert parse(raw) is None


def test_a_word_of_five_crockford_letters_is_a_code() -> None:
    """`GET /drops/by-code/share` is a lookup of DR-SHARE (plan criterion 9), not the share route."""
    assert parse("share") == "DR-SHARE"
    assert parse("bids") is None and parse("result") is None


codes = st.text(alphabet=ALPHABET, min_size=LENGTH, max_size=LENGTH)


@st.composite
def spellings(draw: st.DrawFn) -> tuple[str, str]:
    body = draw(codes)
    look = {"0": "0Oo", "1": "1IiLl"}
    typed = "".join(draw(st.sampled_from(look.get(c, c + c.lower()))) for c in body)
    prefix = draw(st.sampled_from(["", "DR-", "dr-", "Dr-", "dR-", "DR", "dr"]))
    return prefix + typed, PREFIX + body


@given(spellings())
def test_parse_of_any_spelling_is_the_code(case: tuple[str, str]) -> None:
    raw, code = case
    assert parse(raw) == code
    assert PATTERN.fullmatch(code)


@given(st.text(max_size=20))
def test_parse_answers_a_code_or_none(raw: str) -> None:
    out = parse(raw)
    assert out is None or (PATTERN.fullmatch(out) is not None and parse(out) == out)


def test_parse_takes_only_str() -> None:
    with pytest.raises(TypeError):
        parse(b"7K2Q9")  # type: ignore[arg-type]


def test_pattern_is_anchored() -> None:
    assert re.fullmatch(PATTERN, "DR-7K2Q9") and not PATTERN.match("xDR-7K2Q9")
