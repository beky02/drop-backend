"""The phone login's pure rules (B16, ADR-018 Decision 3; contract `POST /auth/otp/*`, `GET /config` `otp`).

- **The code:** `CODE_LENGTH` (6) ASCII digits; the caller draws the number (`secrets.randbelow(10**6)`), so
  this module stays pure.
- **The SMS:** at most `SMS_MAX_CHARS` (70: one UCS-2 message, which Amharic needs) in the user's locale,
  ending with a blank line and the WebOTP line `@<web host> #<code>`. The copy is a first draft for the owner
  and drop-frontend to adjust (B16 report).
- **The caps** (plan §3.3, security review MAJOR 1): rolling windows over the sends of the last 24 hours. Per
  number **and client network**: `per_network_hour` an hour and `per_network_day` a day. Per number whatever
  the network: `per_number_day`, the SMS bill's ceiling, **except** that a network with fewer than
  `network_floor_hour` sends to the number in the last hour may always have one more (within its own caps): a
  stranger who fills the ceiling from other networks can't keep the owner's network out for more than an hour.
  `cap_retry_at` → None (allowed) or when the next code may be sent.
- **The lock** (O10): the `max_tries`-th wrong try in a row locks the number; the count starts again after.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from app.core.money import require_int

CODE_LENGTH: Final = 6
SMS_MAX_CHARS: Final = 70
# The code SMS's `purpose` (`SmsPort.send_sms`): a code for the outbound log, never the text. B16b: the SMS
# adapter counts it against the login codes' hourly budget, apart from the notices.
SMS_PURPOSE: Final = "OTP_LOGIN"
HOUR: Final = timedelta(hours=1)
DAY: Final = timedelta(hours=24)

# `{code}` once, in the first line; the WebOTP line is added by `sms_text`.
_SMS: Final[dict[str, str]] = {
    "am": "የDROP ኮድዎ {code} ነው",
    "en": "Your DROP code is {code}",
    "om": "Koodiin DROP keessanii {code}",
}
SMS_LOCALES: Final = tuple(_SMS)
_SAMPLE_CODE: Final = "0" * CODE_LENGTH


def format_code(number: int) -> str:
    """`number` (0 … 999 999) as the 6-digit code, zero-padded."""
    n = require_int(number, "number")
    if not 0 <= n < 10**CODE_LENGTH:
        raise ValueError("code number out of range")
    return f"{n:0{CODE_LENGTH}d}"


def _is_code(code: str) -> bool:
    return len(code) == CODE_LENGTH and code.isascii() and code.isdigit()


def sms_text(code: str, locale: str, web_host: str) -> str:
    """The login SMS. ValueError for an unknown locale, a code not of 6 ASCII digits, or a text over 70."""
    template = _SMS.get(locale)
    if template is None:
        raise ValueError("no SMS text for this locale")
    if not _is_code(code):
        raise ValueError("the code must be 6 ASCII digits")
    text = f"{template.format(code=code)}\n\n@{web_host} #{code}"
    if len(text) > SMS_MAX_CHARS:
        raise ValueError(f"the SMS would be over {SMS_MAX_CHARS} characters")
    return text


def max_web_host_length() -> int:
    """The longest web host every locale's SMS fits with (the settings check `WEB_HOST` against it)."""
    longest = max(len(sms_text(_SAMPLE_CODE, loc, "")) for loc in SMS_LOCALES)
    return SMS_MAX_CHARS - longest


@dataclass(frozen=True, slots=True)
class CapLimits:
    per_network_hour: int
    per_network_day: int
    per_number_day: int
    network_floor_hour: int = 1

    def __post_init__(self) -> None:
        for name in ("per_network_hour", "per_network_day", "per_number_day", "network_floor_hour"):
            if require_int(getattr(self, name), name) < 1:
                raise ValueError(f"{name} must be at least 1")
        if not self.per_network_hour <= self.per_network_day <= self.per_number_day:
            raise ValueError("caps must widen: an hour ≤ a day per network ≤ a day per number")
        if self.network_floor_hour > self.per_network_hour:
            raise ValueError("the network floor can't exceed the network's own hourly cap")


@dataclass(frozen=True, slots=True)
class Send:
    """One code SMS sent to the number; `same_network`: from the asking client's network."""

    sent_at: datetime
    same_network: bool


def _retry(times: list[datetime], now: datetime, window: timedelta, limit: int) -> datetime | None:
    inside = sorted(t for t in times if t > now - window)
    if len(inside) < limit:
        return None
    return inside[len(inside) - limit] + window  # when enough have left the window to be under the limit


def cap_retry_at(sends: Iterable[Send], now: datetime, limits: CapLimits) -> datetime | None:
    """None if one more code may be sent now, else the first instant it may (the latest of the caps hit)."""
    every = list(sends)
    mine = [s.sent_at for s in every if s.same_network]
    found = [
        _retry(mine, now, HOUR, limits.per_network_hour),
        _retry(mine, now, DAY, limits.per_network_day),
    ]
    ceiling = _retry([s.sent_at for s in every], now, DAY, limits.per_number_day)
    if ceiling is not None:
        # the ceiling holds only while this network is at its floor; it opens at the earlier of the two
        floor = _retry(mine, now, HOUR, limits.network_floor_hour)
        found.append(None if floor is None else min(ceiling, floor))
    hit = [t for t in found if t is not None]
    return max(hit) if hit else None


def wrong_try(tries: int, *, max_tries: int) -> tuple[int, int, bool]:
    """After a wrong code: (the new count, tries left, locked). The `max_tries`-th in a row locks, resets."""
    n = require_int(tries, "tries")
    top = require_int(max_tries, "max_tries")
    if top < 1 or not 0 <= n < top:
        raise ValueError("tries must be in [0, max_tries)")
    if n + 1 >= top:
        return 0, 0, True
    return n + 1, top - n - 1, False
