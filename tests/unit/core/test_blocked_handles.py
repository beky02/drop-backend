"""`core.blocked_handles`: the owner's blocked words for handles (O13, B16c D1). Each entry must be able to
match: casefolded, no `_` (the rule removes them before matching), at least 2 characters, and only characters
a handle may hold (ASCII Latin letters, Ethiopic letters, ASCII digits)."""

from __future__ import annotations

import re

from app.core.blocked_handles import BLOCKED_HANDLE_WORDS
from app.core.text_rules import ETHIOPIC_LETTERS, LATIN_LETTERS

_MATCHABLE = re.compile(f"[{LATIN_LETTERS}{ETHIOPIC_LETTERS}0-9]{{2,16}}")


def test_every_entry_can_match() -> None:
    assert isinstance(BLOCKED_HANDLE_WORDS, frozenset)
    for word in BLOCKED_HANDLE_WORDS:
        assert word == word.casefold() and "_" not in word, word
        assert _MATCHABLE.fullmatch(word), word
