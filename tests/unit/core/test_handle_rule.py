"""`core.handles.handle_reason`: the O13 rule the server enforces at sign-up and in `GET /handles/check`
(B16c).

Written before the rule (CLAUDE.md "tests first for app/core"). The reasons are checked in the contract's
order (`Problem.reason` for HANDLE_INVALID): TOO_SHORT, TOO_LONG, BAD_CHARACTERS, MIXED_SCRIPTS, NOT_ALLOWED.
With no blocked words the rule says yes exactly when `text_rules.HANDLE_RULE` (what `GET /config` serves the
app) does.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.blocked_handles import BLOCKED_HANDLE_WORDS
from app.core.handles import (
    SUGGESTION_WORDS,
    handle_reason,
    suggestion,
    suggestion_number_range,
)
from app.core.hashchain import is_canonical_handle
from app.core.text_rules import HANDLE_RULE

NONE: frozenset[str] = frozenset()


@pytest.mark.parametrize("handle", ["Selam_42", "abc", "a1_", "abc12345", "A" + "b" * 15, "Zz_9_9_9"])
def test_latin_handles_pass(handle: str) -> None:
    assert handle_reason(handle, NONE) is None


@pytest.mark.parametrize("handle", ["ሰላም", "ሰላም_42", "ሰ12", "ሰ" * 16, "ⶀⶁⶂ", "ꬁꬂꬃ", "ሀ_1"])
def test_ethiopic_handles_pass(handle: str) -> None:
    assert handle_reason(handle, NONE) is None


@pytest.mark.parametrize(
    ("handle", "reason"),
    [
        ("", "TOO_SHORT"),
        ("a", "TOO_SHORT"),
        ("ab", "TOO_SHORT"),
        ("A" * 17, "TOO_LONG"),
        ("A" * 64, "TOO_LONG"),
        ("1abc", "BAD_CHARACTERS"),
        ("_abc", "BAD_CHARACTERS"),
        ("abc 12", "BAD_CHARACTERS"),
        (" abc", "BAD_CHARACTERS"),  # never trimmed
        ("abc-1", "BAD_CHARACTERS"),
        ("Café", "BAD_CHARACTERS"),  # Latin outside A–Z
        ("abc\n", "BAD_CHARACTERS"),
        ("ab​c", "BAD_CHARACTERS"),  # zero-width space
        ("Ａbc", "BAD_CHARACTERS"),  # full-width Latin
        ("ab١٢", "BAD_CHARACTERS"),  # Arabic-Indic digits aren't ASCII digits
        ("Привет", "BAD_CHARACTERS"),
    ],
)
def test_latin_reasons(handle: str, reason: str) -> None:
    assert handle_reason(handle, NONE) == reason


@pytest.mark.parametrize(
    ("handle", "reason"),
    [
        ("ሰላ", "TOO_SHORT"),
        ("ሰ" * 17, "TOO_LONG"),
        ("፩ሰላም", "BAD_CHARACTERS"),  # an Ethiopic numeral first
        ("ሰ፩፪", "BAD_CHARACTERS"),  # Ethiopic numerals aren't digits here
        ("ሰላም።", "BAD_CHARACTERS"),  # Ethiopic punctuation
        ("ሰላም፡", "BAD_CHARACTERS"),
        ("ሰላ፝", "BAD_CHARACTERS"),  # an Ethiopic combining mark
        ("_ሰላም", "BAD_CHARACTERS"),
        ("ሰላም123456", "NOT_ALLOWED"),
    ],
)
def test_ethiopic_reasons(handle: str, reason: str) -> None:
    assert handle_reason(handle, NONE) == reason


@pytest.mark.parametrize("handle", ["Selamሰላም", "ሰላምabc", "ሰ_a1", "a_ሰ_1"])
def test_mixed_scripts(handle: str) -> None:
    assert handle_reason(handle, NONE) == "MIXED_SCRIPTS"


@pytest.mark.parametrize("handle", ["abc123456", "ab123456c", "a1234567", "a_000000", "ሰ_9123456"])
def test_six_digit_run(handle: str) -> None:
    assert handle_reason(handle, NONE) == "NOT_ALLOWED"


@pytest.mark.parametrize(
    "handle",
    ["T09112_23344", "Call_0911_22334", "a1b2c3d4e5f6", "a12345_1", "ab12345c1", "ሰ1_2_3_4_5_6"],
)
def test_six_digits_anywhere(handle: str) -> None:
    """The owner (26 Nov 2026, security review M1): at most 5 digits in all, so a number split by `_` or
    letters never becomes a public name either."""
    assert handle_reason(handle, NONE) == "NOT_ALLOWED"


@pytest.mark.parametrize("handle", ["a12345", "a1_2_3_4_5", "ab12c345", "ሰ_12345", "Selam_42"])
def test_five_digits_pass(handle: str) -> None:
    assert handle_reason(handle, NONE) is None


def test_starts_with_a_letter() -> None:
    assert handle_reason("a__", NONE) is None
    assert handle_reason("0ab", NONE) == "BAD_CHARACTERS"


@pytest.mark.parametrize(
    "handle", ["Badword", "BADWORD_1", "x_b_a_d_w_o_r_d", "myBadWordX", "ባድቃል", "ሰ_ባድቃል_1"]
)
def test_blocked_words_ignore_case_and_underscores(handle: str) -> None:
    assert handle_reason(handle, frozenset({"badword", "ባድቃል"})) == "NOT_ALLOWED"


def test_blocked_words_do_not_reach_other_handles() -> None:
    blocked = frozenset({"badword"})
    assert handle_reason("Goodword", blocked) is None
    assert handle_reason("bad_1", blocked) is None


def test_reason_order() -> None:
    """The contract's order: length, then characters, then scripts, then not allowed."""
    assert handle_reason("1", NONE) == "TOO_SHORT"  # short and a bad first character
    assert handle_reason("-" * 20, NONE) == "TOO_LONG"
    assert handle_reason("aሰ-", NONE) == "BAD_CHARACTERS"  # bad character and mixed scripts
    assert handle_reason("aሰ123456", NONE) == "MIXED_SCRIPTS"  # mixed scripts and 6 digits
    assert handle_reason("Bad123456", frozenset({"bad"})) == "NOT_ALLOWED"


def test_the_demo_list_is_empty() -> None:
    """D1 (the owner, 26 Nov 2026): no blocked words for the demo; only 6+ digits are NOT_ALLOWED."""
    assert not BLOCKED_HANDLE_WORDS
    assert handle_reason("Selam_42") is None


def test_handle_reason_takes_text_only() -> None:
    with pytest.raises(TypeError):
        handle_reason(b"abc", NONE)  # type: ignore[arg-type]


# ---------------------------------------------------------------- agreement with HANDLE_RULE
_ALPHABET = st.sampled_from(
    [*"abcXYZ019_", "ሰ", "ላ", "ም", "ⶀ", "ꬁ", "፩", "።", " ", "-", "é", "\n", "፝", "቉", "Ａ"]
)


@given(st.text())
def test_rule_agrees_with_handle_rule_on_any_text(text: str) -> None:
    assert (handle_reason(text, NONE) is None) == HANDLE_RULE.matches(text)


@given(st.text(alphabet=_ALPHABET, max_size=20))
def test_rule_agrees_with_handle_rule_near_valid(text: str) -> None:
    assert (handle_reason(text, NONE) is None) == HANDLE_RULE.matches(text)


@given(st.text(alphabet=_ALPHABET, max_size=20))
def test_a_valid_handle_is_canonical(text: str) -> None:
    """A handle the rule allows hashes to the same bytes wherever it is re-read (the bid log)."""
    if handle_reason(text, NONE) is None:
        assert is_canonical_handle(text)


# ---------------------------------------------------------------- suggestions
def test_suggestion_words_pass_the_rule() -> None:
    assert len(SUGGESTION_WORDS) >= 20
    assert len({w.casefold() for w in SUGGESTION_WORDS}) == len(SUGGESTION_WORDS)
    for word in SUGGESTION_WORDS:
        assert handle_reason(word) is None, word


@pytest.mark.parametrize("attempt", range(12))
def test_suggestions_pass_the_rule(attempt: int) -> None:
    low, high = suggestion_number_range(attempt)
    for index in range(len(SUGGESTION_WORDS)):
        for number in (low, high):
            handle = suggestion(index, number)
            assert handle_reason(handle) is None, handle
            assert handle.startswith(f"{SUGGESTION_WORDS[index]}_")


def test_suggestion_number_range_widens_and_stops_at_four_digits() -> None:
    assert suggestion_number_range(0) == (10, 99)
    assert suggestion_number_range(1) == (10, 99)
    assert suggestion_number_range(2) == (100, 999)
    assert suggestion_number_range(4) == (1000, 9999)
    assert suggestion_number_range(50) == (1000, 9999)


@pytest.mark.parametrize(("index", "number"), [(-1, 10), (0, 9), (0, 10_000), (len(SUGGESTION_WORDS), 10)])
def test_suggestion_refuses_out_of_range(index: int, number: int) -> None:
    with pytest.raises(ValueError):
        suggestion(index, number)


def test_suggestion_number_range_refuses_negative() -> None:
    with pytest.raises(ValueError):
        suggestion_number_range(-1)


def test_suggestion_takes_ints_only() -> None:
    with pytest.raises(TypeError):
        suggestion(True, 10)
