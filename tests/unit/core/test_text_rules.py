"""`app.core.text_rules`: the handle (O13) and claim-name (O16) rules `GET /config` serves (B18).

B16 enforces the handle rule and B23 the claim name with the same objects, so the app and the server can't
disagree. The patterns use `\\uXXXX` ranges (no `\\p{…}`), which Python's `re` and JavaScript's `u` flag
read alike.
"""

from __future__ import annotations

import re
import unicodedata

import pytest

from app.core.text_rules import CLAIM_NAME_RULE, ETHIOPIC_LETTERS, HANDLE_RULE, TextRule

LONG_LATIN = "A" + "b" * 15  # 16
LONG_ETHIOPIC = "ሰ" * 16


def test_rules_state_their_lengths() -> None:
    assert (HANDLE_RULE.min_length, HANDLE_RULE.max_length) == (3, 16)
    assert (CLAIM_NAME_RULE.min_length, CLAIM_NAME_RULE.max_length) == (3, 60)


@pytest.mark.parametrize(
    "handle",
    ["Selam_42", "abc", "a1_", "abc12345", LONG_LATIN, "ሰላም", "ሰላም_42", "ሰ12", LONG_ETHIOPIC, "ⶀⶁⶂ", "ꬁꬂꬃ"],
)
def test_handles_allowed(handle: str) -> None:
    assert HANDLE_RULE.matches(handle)


@pytest.mark.parametrize(
    ("handle", "why"),
    [
        ("ab", "too short"),
        (LONG_LATIN + "c", "too long"),
        (LONG_ETHIOPIC + "ሰ", "too long"),
        ("1abc", "starts with a digit"),
        ("_abc", "starts with _"),
        ("Selamሰላም", "two scripts"),
        ("ሰላምabc", "two scripts"),
        ("abc123456", "a run of 6 digits"),
        ("ab123456c", "a run of 6 digits inside"),
        ("T09112_23344", "6+ digits split by _ (B16c: at most 5 in all)"),
        ("a1b2c3d4e5f6", "6 digits split by letters"),
        ("abc 12", "a space"),
        ("abc-1", "a hyphen"),
        ("Café", "a Latin letter outside A–Z"),
        ("ሰላም።", "Ethiopic punctuation"),
        ("ሰ፩፪", "Ethiopic digits"),
        ("abc\n", "a newline"),
        ("", "empty"),
    ],
)
def test_handles_refused(handle: str, why: str) -> None:
    assert not HANDLE_RULE.matches(handle), why


@pytest.mark.parametrize(
    "name",
    ["Abebe Kebede", "O'Brien", "Ann-Marie", "J. R. Smith", "አበበ ከበደ", "Abe", "A" * 60, "ሰላም Selam"],
)
def test_claim_names_allowed(name: str) -> None:
    assert CLAIM_NAME_RULE.matches(name)


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("Ab", "too short"),
        ("A" * 61, "too long"),
        (" Abebe", "starts with a space"),
        ("-Abebe", "starts with a hyphen"),
        ("Abebe1", "a digit"),
        ("A_b c", "an underscore"),
        ("Abebe\nKebede", "a newline"),
    ],
)
def test_claim_names_refused(name: str, why: str) -> None:
    assert not CLAIM_NAME_RULE.matches(name), why


@pytest.mark.parametrize("rule", [HANDLE_RULE, CLAIM_NAME_RULE])
def test_patterns_are_portable(rule: TextRule) -> None:
    """Anchored, no Unicode property escapes or lookbehind (JavaScript's `u` flag reads the same), and every
    `\\u` escape has four hex digits (a BMP code point, one UTF-16 unit, so lengths count alike)."""
    assert rule.pattern.isascii()  # the escapes stay escapes in the JSON the app reads
    assert rule.pattern.startswith("^") and rule.pattern.endswith("$")
    assert "\\p{" not in rule.pattern and "(?<" not in rule.pattern
    assert "-]" not in rule.pattern.replace("\\-]", "")  # a bare `-` before `]` breaks the `v` flag
    assert re.findall(r"\\u(?![0-9A-F]{4})", rule.pattern) == []
    re.compile(rule.pattern)


ETHIOPIC_BLOCKS = ((0x1200, 0x137F), (0x1380, 0x139F), (0x2D80, 0x2DDF), (0xAB00, 0xAB2F))


def test_ethiopic_letters_are_exactly_the_assigned_letters() -> None:
    """B16c: the four Ethiopic blocks' letters (category `Lo`) and nothing else: no punctuation, numerals,
    marks or unassigned code points, which `hashchain.is_canonical_handle` refuses (a bid would then fail)."""
    letter = re.compile(f"[{ETHIOPIC_LETTERS}]")
    for low, high in ETHIOPIC_BLOCKS:
        for code in range(low, high + 1):
            char = chr(code)
            assert bool(letter.fullmatch(char)) == (unicodedata.category(char) == "Lo"), hex(code)


@pytest.mark.parametrize("code", [0x1249, 0x12D7, 0x2D97, 0xAB07, 0xAB27])
def test_unassigned_ethiopic_code_points_are_refused(code: int) -> None:
    assert not HANDLE_RULE.matches(f"ሰ{chr(code)}ም")
    assert not CLAIM_NAME_RULE.matches(f"ሰላ{chr(code)}ም")
