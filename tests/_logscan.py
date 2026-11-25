"""B12 (rule 11): every load, chaos and ingress run ends with this scan of every process's log.

What counts as a hit, whatever the run:
- a phone number in any spelling `app.shared.redaction.MSISDN_RE` knows (the app redacts these, so a hit is
  text that bypassed the redaction: a third-party logger, a print, nginx);
- a JWT (`eyJ….….…`), an auth code of the telebirr mock (`test-2519…`), a `ticket=` that wasn't redacted;
- any of `secrets`: the access and refresh tokens, tickets and auth codes the run itself handed out.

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
_WORD: Final = re.compile(r"[A-Za-z0-9_.+-]{8,}")
_FRACTION: Final = re.compile(r"[0-9]\.$")  # "1.0912345678" is a timing, not a phone number


@dataclass(frozen=True)
class Hit:
    path: Path
    line: int
    kind: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}"


def _phone_numbers(text: str) -> bool:
    return any(not _FRACTION.search(text[: m.start()]) for m in MSISDN_RE.finditer(text))


def scan_text(text: str, *, secrets: frozenset[str] = frozenset()) -> list[str]:
    """The kinds of secret in one line of text (empty: clean)."""
    kinds = [kind for kind, pattern in PATTERNS.items() if pattern.search(text)]
    if _phone_numbers(text):
        kinds.append("msisdn")
    if secrets and any(word in secrets for word in _WORD.findall(text)):
        kinds.append("secret")
    return kinds


def scan(paths: Iterable[Path], *, secrets: Iterable[str] = ()) -> list[Hit]:
    known = frozenset(s for s in secrets if len(s) >= 8)
    hits: list[Hit] = []
    for path in paths:
        if not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            hits += [Hit(path, number, kind) for kind in scan_text(line, secrets=known)]
    return hits
