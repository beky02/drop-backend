"""Text rules the app checks as you type and the server enforces: the handle (O13) and the claim's
recipient name (O16). `GET /config` serves them (B18); B16 enforces the handle rule, B23 the claim name.

A rule is lengths in characters and a regular expression that **Python's `re` and JavaScript's `u` flag
read the same way** (and the `v` flag an HTML `pattern` compiles with): anchored with `^…$` (Python callers
use `fullmatch`, so a trailing newline never passes), `\\uXXXX` ranges instead of `\\p{…}` property
escapes, no lookbehind. Every character allowed is in the Basic Multilingual Plane, so a length is the same
in code points and in UTF-16 units.

- **Handle:** 3–16 characters: Latin letters A–Z/a–z **or** Ethiopic letters (one script per name), digits
  and `_`; starts with a letter; no run of 6 or more digits (a phone number never becomes a public name).
  The server also refuses a handle taken ignoring case, or on the owner's blocked list (B16; not
  expressible here).
- **Claim name:** 3–60 characters: Latin or Ethiopic letters, spaces and `. ' -`; starts with a letter.

Ethiopic letters are the syllables of the Ethiopic block and its Supplement, Extended and Extended-A
blocks, not the block's punctuation (፡ ። …), numerals (፩ …) or combining marks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

LATIN_LETTERS: Final = "A-Za-z"
ETHIOPIC_LETTERS: Final = r"\u1200-\u135A\u1380-\u138F\u2D80-\u2DDE\uAB01-\uAB2E"


@dataclass(frozen=True)
class TextRule:
    min_length: int
    max_length: int
    pattern: str
    _compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_compiled", re.compile(self.pattern))

    def matches(self, text: str) -> bool:
        return self.min_length <= len(text) <= self.max_length and self._compiled.fullmatch(text) is not None


def _script(letters: str) -> str:
    return f"[{letters}][{letters}0-9_]{{2,15}}"


HANDLE_RULE: Final = TextRule(
    min_length=3,
    max_length=16,
    pattern=f"^(?!.*[0-9]{{6}})(?:{_script(LATIN_LETTERS)}|{_script(ETHIOPIC_LETTERS)})$",
)
CLAIM_NAME_RULE: Final = TextRule(
    min_length=3,
    max_length=60,
    # `\-`, not a trailing `-`: an HTML `pattern` compiles with the `v` flag, where that `-` is an error
    pattern=f"^[{LATIN_LETTERS}{ETHIOPIC_LETTERS}][{LATIN_LETTERS}{ETHIOPIC_LETTERS} .'\\-]{{2,59}}$",
)
