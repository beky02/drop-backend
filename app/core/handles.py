"""Public pseudonyms (`Selam_42`): the KYC first name plus a number (TDD §4 `users.handle`, B04).

Only the **first word** of the KYC name is used, never the surname: a handle is shown to every bidder and in
the public bid log. Letters and combining marks only (Latin, Ethiopic, …), NFC, first letter upper-cased,
at most `HANDLE_BASE_MAX` characters; `Player` when nothing usable is left. Every handle passes
`hashchain.is_canonical_handle`, so it hashes to the same bytes wherever it is re-read.

The number is chosen by the caller (random, `suffix_range(attempt)` grows the range after collisions), so this
module stays pure.
"""

from __future__ import annotations

import unicodedata
from typing import Final

from app.core.hashchain import is_canonical_handle
from app.core.money import require_int

HANDLE_BASE_MAX: Final = 12
FALLBACK_BASE: Final = "Player"
ATTEMPTS_PER_WIDTH: Final = 5  # collisions tolerated before the number gets one more digit
MIN_DIGITS: Final = 2
MAX_DIGITS: Final = 6


def _is_letter_or_mark(c: str) -> bool:
    return unicodedata.category(c)[0] in "LM"


def handle_base(display_name: str) -> str:
    """The handle prefix for a KYC name: first word, letters/marks only, capitalised, ≤ 12 chars."""
    if type(display_name) is not str:
        raise TypeError("display_name must be str")
    words = unicodedata.normalize("NFC", display_name).split()
    first = words[0] if words else ""
    kept = "".join(c for c in first if _is_letter_or_mark(c))
    kept = kept.lstrip("".join(c for c in kept if unicodedata.category(c)[0] == "M"))
    base = unicodedata.normalize("NFC", kept.capitalize())[:HANDLE_BASE_MAX]
    return base or FALLBACK_BASE


def suffix_range(attempt: int) -> tuple[int, int]:
    """Inclusive range for the number on try `attempt` (0-based): 10–99, then 100–999, … up to 6 digits."""
    n = require_int(attempt, "attempt")
    if n < 0:
        raise ValueError("attempt must be >= 0")
    digits = min(MIN_DIGITS + n // ATTEMPTS_PER_WIDTH, MAX_DIGITS)
    return 10 ** (digits - 1), 10**digits - 1


def make_handle(base: str, number: int) -> str:
    """`base` + `_` + `number`, e.g. `Selam_42`. Raises ValueError for a base `handle_base` can't produce."""
    n = require_int(number, "number")
    if n < 0:
        raise ValueError("number must be >= 0")
    if (
        not 1 <= len(base) <= HANDLE_BASE_MAX
        or unicodedata.normalize("NFC", base) != base
        or not all(_is_letter_or_mark(c) for c in base)
    ):
        raise ValueError("handle base must be 1-12 letters (NFC)")
    handle = f"{base}_{n}"
    if not is_canonical_handle(handle):  # pragma: no cover - letters, `_` and digits are always canonical
        raise ValueError("handle is not canonical")
    return handle
