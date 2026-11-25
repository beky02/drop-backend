"""B12 (rule 11): every load, chaos and ingress run ends with this scan of every process's log.

What counts as a hit, whatever the run:
- a phone number in any spelling `app.shared.redaction.MSISDN_RE` knows (the app redacts these, so a hit is
  text that bypassed the redaction: a third-party logger, a print, nginx);
- a JWT (`eyJ….….…`), an auth code of the telebirr mock (`test-2519…`), a `ticket=` that wasn't redacted;
- any of `secrets`, the access and refresh tokens, tickets and auth codes the run itself handed out. Each part
  of one (a JWT's three segments) is indexed by its first 16 characters, every 16th window after them and its
  last 16, and looked for anywhere in a run of token characters: one cut short, glued to other text, split at
  a `.` or `+`, or any 31 characters of it are found (a part shorter than 16 characters is left to the
  patterns above);
- any of `phones`, the numbers the run's users signed up with, in every spelling, the bare 9 digits included
  (`MSISDN_RE` leaves those alone: too many other numbers look like one);
- a log that is missing or empty: a scan of nothing proves nothing.

A hit names the file, the line and the kind, never the text: the text is the secret.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from app.shared.redaction import MSISDN_RE

PATTERNS: Final = {
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    "auth_code": re.compile(r"test-\+?(?:251|0)[79]\d{8}"),
    "ticket": re.compile(r"[?&]ticket=(?!\[REDACTED\])[A-Za-z0-9_-]{16,}"),
}
WINDOW: Final = 16  # characters of a secret's part that identify it
_PART: Final = re.compile(r"[A-Za-z0-9_-]+")  # the token alphabet (base64url): a secret's parts
_LONG_PART: Final = re.compile(rf"[A-Za-z0-9_-]{{{WINDOW},}}")
_DIGITS: Final = re.compile(r"[0-9]+")
_FRACTION: Final = re.compile(r"[0-9]\.$")  # "1.0912345678" is a timing, not a phone number


@dataclass(frozen=True)
class Hit:
    path: Path
    line: int
    kind: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}"


@dataclass(frozen=True)
class Known:
    """What one run handed out, as the scan looks for it."""

    prefixes: frozenset[str] = frozenset()
    phones: frozenset[str] = frozenset()

    @classmethod
    def of(cls, secrets: Iterable[str] = (), phones: Iterable[str] = ()) -> Known:
        windows: set[str] = set()
        for secret in secrets:
            for part in _PART.findall(secret):
                if len(part) >= WINDOW:
                    windows.update(part[i : i + WINDOW] for i in range(0, len(part) - WINDOW + 1, WINDOW))
                    windows.add(part[-WINDOW:])
        return cls(frozenset(windows), frozenset(sp for number in phones for sp in spellings(number)))


def spellings(msisdn: str) -> set[str]:
    """`2519XXXXXXXX` (or `+251…`, `00251…`, `09…`) as the digit runs a log line could hold it in:
    `2519XXXXXXXX`, `09XXXXXXXX` and `9XXXXXXXX`."""
    digits = msisdn.removeprefix("+").removeprefix("00")
    national = digits.removeprefix("251") if digits.startswith("251") else digits.removeprefix("0")
    return {"251" + national, "0" + national, national}


def _phone_numbers(text: str) -> bool:
    return any(not _FRACTION.search(text[: m.start()]) for m in MSISDN_RE.finditer(text))


def _has_prefix(text: str, prefixes: frozenset[str]) -> bool:
    for word in _LONG_PART.findall(text):
        for start in range(len(word) - WINDOW + 1):
            if word[start : start + WINDOW] in prefixes:
                return True
    return False


def scan_text(text: str, *, known: Known = Known()) -> list[str]:
    """The kinds of secret in one line of text (empty: clean)."""
    kinds = [kind for kind, pattern in PATTERNS.items() if pattern.search(text)]
    if _phone_numbers(text) or (known.phones and any(d in known.phones for d in _DIGITS.findall(text))):
        kinds.append("msisdn")
    if known.prefixes and _has_prefix(text, known.prefixes):
        kinds.append("secret")
    return kinds


def scan(
    logs: Iterable[Path],
    *,
    secrets: Iterable[str] = (),
    phones: Iterable[str] = (),
    quiet: Iterable[Path] = (),
) -> list[Hit]:
    """Each of `logs` must exist and hold something. Each of `quiet` must exist and may be empty: a process
    that had nothing to log, what a client process printed."""
    known = Known.of(secrets, phones)
    hits: list[Hit] = []
    for path, must_hold in [*((p, True) for p in logs), *((p, False) for p in quiet)]:
        if not path.is_file():
            hits.append(Hit(path, 0, "missing"))
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if must_hold and not text.strip():
            hits.append(Hit(path, 0, "empty"))
            continue
        for number, line in enumerate(text.splitlines(), 1):
            hits += [Hit(path, number, kind) for kind in scan_text(line, known=known)]
    return hits
