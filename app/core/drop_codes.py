"""A drop's public code (B19a, contract 0.13.7 `DropSummary.code`): `DR-` and 5 Crockford base32 characters.

The database gives each drop its code (migration 0015's `drop_code()`, the same alphabet); this module reads a
code someone typed or a link carried (`GET /drops/by-code/{code}`). Pure: no I/O.

`parse` takes what the contract allows: any case, with or without `DR-` (also `DR` + 5 with no dash), and
Crockford's look-alikes read as such (O → 0, I and L → 1). Anything else is not a code (None): another length,
U, a space or any other punctuation, a character outside ASCII (`"ß".upper()` is two letters).
"""

from __future__ import annotations

import re
from typing import Final

ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O, U
PREFIX: Final = "DR-"
LENGTH: Final = 5
MAX_INPUT: Final = 12  # the contract's path maxLength: longer is never a code
PATTERN: Final = re.compile("^DR-[0-9A-HJKMNP-TV-Z]{5}$")
_LOOK_ALIKES: Final = str.maketrans({"O": "0", "I": "1", "L": "1"})
_SYMBOLS: Final = frozenset(ALPHABET)


def parse(raw: str) -> str | None:
    """The canonical code (`DR-7K2Q9`) that `raw` spells, or None when it isn't a code."""
    if type(raw) is not str:
        raise TypeError(f"raw must be str, got {type(raw).__name__}")
    if len(raw) > MAX_INPUT or not raw.isascii():
        return None
    text = raw.upper()
    if text.startswith(PREFIX):
        text = text[len(PREFIX) :]
    elif len(text) == len(PREFIX) - 1 + LENGTH and text.startswith(PREFIX[:-1]):
        text = text[len(PREFIX) - 1 :]
    body = text.translate(_LOOK_ALIKES)
    if len(body) != LENGTH or not _SYMBOLS.issuperset(body):
        return None
    return PREFIX + body
