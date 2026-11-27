"""Public pseudonyms (`Selam_42`): the KYC first name plus a number (TDD §4 `users.handle`, B04), and the O13
rule a handle a person picks must follow (B16c).

Only the **first word** of the KYC name is used, never the surname: a handle is shown to every bidder and in
the public bid log. Letters and combining marks only (Latin, Ethiopic, …), NFC, first letter upper-cased,
at most `HANDLE_BASE_MAX` characters; `Player` when nothing usable is left. Every handle passes
`hashchain.is_canonical_handle`, so it hashes to the same bytes wherever it is re-read.

The number is chosen by the caller (random, `suffix_range(attempt)` grows the range after collisions), so this
module stays pure.

**B16c, the O13 rule** (`handle_reason`): what sign-up, `GET /handles/check` and the rename (B16e) refuse, as
the contract's `Problem.reason` for HANDLE_INVALID, in its order:
- `TOO_SHORT` (< 3 code points), `TOO_LONG` (> 16);
- `BAD_CHARACTERS`: anything but ASCII Latin letters, Ethiopic letters (`text_rules.ETHIOPIC_LETTERS`), ASCII
  digits and `_`, or a first character that isn't a letter;
- `MIXED_SCRIPTS`: Latin and Ethiopic letters in one name;
- `NOT_ALLOWED`: 6 or more digits anywhere (the owner, 26 Nov 2026: O13's "no run of 6" let a number
  split by `_` through), or a blocked word (`blocked_handles`).

Nothing is trimmed or normalised: a handle the rule allows is NFC already and canonical for the bid log. With
no blocked words it says yes exactly when `text_rules.HANDLE_RULE` (what `GET /config` serves the app) does.
Telebirr-made handles (`Name_NN`) aren't re-checked: the rule is for handles a person picks.

**B16e, the rename's 30 days** (`next_handle_change`): a handle may change once per 30 days (O13), on integer
ms of the database clock; never renamed (`handle_changed_at` NULL, as sign-up leaves it) means at once.

**Suggestions** (`GET /handles/suggest`): `suggestion(word, number)` → `Word_NN` from `SUGGESTION_WORDS`, the
number from `suggestion_number_range(attempt)` (2 digits, then 3, then 4: never 6 digits, never over 16).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Set
from typing import Final, Literal

from app.core.blocked_handles import BLOCKED_HANDLE_WORDS
from app.core.hashchain import is_canonical_handle
from app.core.money import require_int
from app.core.text_rules import ETHIOPIC_LETTERS, HANDLE_RULE, LATIN_LETTERS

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


# ---------------------------------------------------------------- B16c: the O13 rule
HandleReason = Literal["TOO_SHORT", "TOO_LONG", "BAD_CHARACTERS", "MIXED_SCRIPTS", "NOT_ALLOWED"]

_ALLOWED: Final = re.compile(f"[{LATIN_LETTERS}{ETHIOPIC_LETTERS}][{LATIN_LETTERS}{ETHIOPIC_LETTERS}0-9_]*")
_LATIN: Final = re.compile(f"[{LATIN_LETTERS}]")
_ETHIOPIC: Final = re.compile(f"[{ETHIOPIC_LETTERS}]")
HANDLE_MAX_DIGITS: Final = 5  # a 6th digit anywhere is NOT_ALLOWED: a phone number never becomes a name


def handle_reason(handle: str, blocked: Set[str] = BLOCKED_HANDLE_WORDS) -> HandleReason | None:
    """None when `handle` follows O13, else the first reason it breaks (the contract's order)."""
    if type(handle) is not str:
        raise TypeError("handle must be str")
    if len(handle) < HANDLE_RULE.min_length:
        return "TOO_SHORT"
    if len(handle) > HANDLE_RULE.max_length:
        return "TOO_LONG"
    if _ALLOWED.fullmatch(handle) is None:
        return "BAD_CHARACTERS"
    if _LATIN.search(handle) is not None and _ETHIOPIC.search(handle) is not None:
        return "MIXED_SCRIPTS"
    if sum(c in "0123456789" for c in handle) > HANDLE_MAX_DIGITS:
        return "NOT_ALLOWED"
    folded = handle.casefold().replace("_", "")
    if any(word in folded for word in blocked):
        return "NOT_ALLOWED"
    return None


# ---------------------------------------------------------------- B16c: suggestions
SUGGESTION_WORDS: Final[tuple[str, ...]] = (
    "Lion",
    "Falcon",
    "Eagle",
    "Gelada",
    "Ibex",
    "Zebra",
    "Cheetah",
    "Leopard",
    "Kestrel",
    "Acacia",
    "Buna",
    "Teff",
    "Tana",
    "Abay",
    "Nile",
    "Entoto",
    "Simien",
    "Axum",
    "Lalibela",
    "Harar",
    "Gondar",
    "River",
    "Comet",
    "Star",
)
SUGGESTION_MIN_DIGITS: Final = 2
SUGGESTION_MAX_DIGITS: Final = 4  # a word of ≤ 11 letters + `_` + 4 digits ≤ 16, and never 6 digits
SUGGESTION_ATTEMPTS_PER_WIDTH: Final = 2


def suggestion_number_range(attempt: int) -> tuple[int, int]:
    """Inclusive range for a suggestion's number on round `attempt` (0-based): 10–99 twice, then 100–999
    twice, then 1000–9999."""
    n = require_int(attempt, "attempt")
    if n < 0:
        raise ValueError("attempt must be >= 0")
    digits = min(SUGGESTION_MIN_DIGITS + n // SUGGESTION_ATTEMPTS_PER_WIDTH, SUGGESTION_MAX_DIGITS)
    return 10 ** (digits - 1), 10**digits - 1


def suggestion(word_index: int, number: int) -> str:
    """`SUGGESTION_WORDS[word_index]` + `_` + `number` (10–9999), e.g. `Falcon_42`."""
    i, n = require_int(word_index, "word_index"), require_int(number, "number")
    if not 0 <= i < len(SUGGESTION_WORDS):
        raise ValueError("word_index out of range")
    if not 10 ** (SUGGESTION_MIN_DIGITS - 1) <= n < 10**SUGGESTION_MAX_DIGITS:
        raise ValueError("number out of range")
    return f"{SUGGESTION_WORDS[i]}_{n}"


# ---------------------------------------------------------------- B16e: the rename's 30 days
HANDLE_CHANGE_INTERVAL_MS: Final = 30 * 86_400_000  # O13: once per 30 days


def next_handle_change(changed_at_ms: int | None, now_ms: int) -> int | None:
    """None when a rename is allowed at `now_ms`: never renamed, or at least 30 days since `changed_at_ms`.
    Else the instant (ms) from which it is (the contract's `Problem.nextChangeAt`)."""
    now = require_int(now_ms, "now_ms")
    if changed_at_ms is None:
        return None
    allowed_from = require_int(changed_at_ms, "changed_at_ms") + HANDLE_CHANGE_INTERVAL_MS
    return None if now >= allowed_from else allowed_from


def handle_changeable_at(now_ms: int) -> int:
    """When the next rename is allowed after one at `now_ms` (the 200's `handleChangeableAt`)."""
    return require_int(now_ms, "now_ms") + HANDLE_CHANGE_INTERVAL_MS
