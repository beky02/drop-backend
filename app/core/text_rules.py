"""Text rules the app checks as you type and the server enforces: the handle (O13) and the claim's
recipient name (O16). `GET /config` serves them (B18); B16 enforces the handle rule, B23 the claim name.

A rule is lengths in characters and a regular expression that **Python's `re` and JavaScript's `u` flag
read the same way** (and the `v` flag an HTML `pattern` compiles with): anchored with `^…$` (Python callers
use `fullmatch`, so a trailing newline never passes), `\\uXXXX` ranges instead of `\\p{…}` property
escapes, no lookbehind. Every character allowed is in the Basic Multilingual Plane, so a length is the same
in code points and in UTF-16 units.

- **Handle:** 3–16 characters: Latin letters A–Z/a–z **or** Ethiopic letters (one script per name), digits
  and `_`; starts with a letter; at most 5 digits in all (a phone number never becomes a public name, not even
  split by `_`: the owner, 26 Nov 2026; O13 said "no run of 6").
  The server also refuses a handle taken ignoring case, or on the owner's blocked list (B16c:
  `handles.handle_reason`, which agrees with this rule when the list is empty; not expressible here).
- **Claim name:** 3–60 characters: Latin or Ethiopic letters, spaces and `. ' -`; starts with a letter.

Ethiopic letters are the **assigned** syllables of the Ethiopic block and its Supplement, Extended and
Extended-A blocks (Unicode category `Lo`), not the block's punctuation (፡ ። …), numerals (፩ …), combining
marks or its unassigned code points (B16c: a range over the gaps let through code points the bid log's
`hashchain.is_canonical_handle` refuses; `tests/unit/core/test_text_rules.py` pins the ranges to
`unicodedata`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

LATIN_LETTERS: Final = "A-Za-z"
ETHIOPIC_LETTERS: Final = (
    r"\u1200-\u1248\u124A-\u124D\u1250-\u1256\u1258\u125A-\u125D\u1260-\u1288\u128A-\u128D\u1290-\u12B0"
    r"\u12B2-\u12B5\u12B8-\u12BE\u12C0\u12C2-\u12C5\u12C8-\u12D6\u12D8-\u1310\u1312-\u1315\u1318-\u135A"
    r"\u1380-\u138F"
    r"\u2D80-\u2D96\u2DA0-\u2DA6\u2DA8-\u2DAE\u2DB0-\u2DB6\u2DB8-\u2DBE\u2DC0-\u2DC6\u2DC8-\u2DCE\u2DD0-\u2DD6"
    r"\u2DD8-\u2DDE"
    r"\uAB01-\uAB06\uAB09-\uAB0E\uAB11-\uAB16\uAB20-\uAB26\uAB28-\uAB2E"
)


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
    pattern=f"^(?!(?:[^0-9]*[0-9]){{6}})(?:{_script(LATIN_LETTERS)}|{_script(ETHIOPIC_LETTERS)})$",
)
CLAIM_NAME_RULE: Final = TextRule(
    min_length=3,
    max_length=60,
    # `\-`, not a trailing `-`: an HTML `pattern` compiles with the `v` flag, where that `-` is an error
    pattern=f"^[{LATIN_LETTERS}{ETHIOPIC_LETTERS}][{LATIN_LETTERS}{ETHIOPIC_LETTERS} .'\\-]{{2,59}}$",
)
