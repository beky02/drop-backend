"""The lost-answer retry of a refresh token (B16g; contract 0.13.37, `POST /auth/refresh`; TDD §2.1).

A rotation stamps the presented token's `used_at` and its successor's `issued_at` from **one** database
`now` (ms-floored), so the link between a token and its successor is an exact equality. A token presented
again after its rotation is a lost-answer retry only when:
- `window_s > 0` (`REFRESH_RETRY_WINDOW_S`; 0 is the strict rule: every second presentation is reuse);
- the session's other tokens that are unused or were used at `rotated_at` (the caller's **candidates**) are
  exactly one;
- that one is unused and was issued at `rotated_at` (it is this token's own successor);
- `rotated_at <= now < rotated_at + window_s` (strict at the end; a database clock stepped back behind the
  rotation is reuse, so a step never lengthens the window: concurrency and security review NITs).

The caller replaces that successor by setting its `used_at` to its own `issued_at`. When the same old token
comes again, the replaced token is a second candidate (its `used_at` equals `rotated_at`): one retry per
rotation. A replaced token sent later never links either: the retry's token is issued after it, and when the
retry lands in the rotation's own millisecond (so the retry's token *is* issued at the replaced token's
`used_at`), the old token, used at that same time, is a second candidate. Two rotations in one millisecond
also give two candidates, so every edge falls back to reuse. The caller's candidate set must therefore keep
the `used_at = rotated_at` arm.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final, Protocol

from app.core.money import require_int

MAX_RETRY_WINDOW_S: Final = 60  # the setting's upper bound (spec: 0..60)


class TokenTimes(Protocol):
    """What the rule reads of a candidate token (the caller's row type passes through unchanged)."""

    @property
    def issued_at(self) -> datetime: ...

    @property
    def used_at(self) -> datetime | None: ...


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value


def retry_successor[T: TokenTimes](
    *, rotated_at: datetime, others: Sequence[T], now: datetime, window_s: int
) -> T | None:
    """The successor a lost-answer retry may replace, or None (reuse). `rotated_at` is the presented token's
    `used_at`; `others` are the session's other tokens that are unused or have `used_at = rotated_at`."""
    window = require_int(window_s, "window_s")
    if not 0 <= window <= MAX_RETRY_WINDOW_S:
        raise ValueError("window_s out of range")
    _aware(rotated_at, "rotated_at")
    _aware(now, "now")
    if window == 0 or len(others) != 1:
        return None
    (successor,) = others
    if successor.used_at is not None or successor.issued_at != rotated_at:
        return None
    return successor if rotated_at <= now < rotated_at + timedelta(seconds=window) else None
