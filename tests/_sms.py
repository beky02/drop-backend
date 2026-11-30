"""B16: an in-memory `SmsPort` for the API rig. It keeps what the phone login sent (the number, the text, the
purpose and the locale), so a test reads the code the way a phone would, and can be told to fail
(`SmsUnavailable`) for the 503 path. Test-only: the real adapters never keep a message."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.shared.ports import SmsUnavailable

_WEBOTP = re.compile(r"\n\n@\S+ #([0-9]{6})\Z")


@dataclass(frozen=True, slots=True)
class SentSms:
    msisdn: str
    text: str
    purpose: str
    locale: str

    @property
    def code(self) -> str:
        found = _WEBOTP.search(self.text)
        assert found is not None, "not a login code SMS"
        return found.group(1)


@dataclass
class FakeSms:
    sent: list[SentSms] = field(default_factory=list)
    fail_next: int = 0  # the next N sends raise SmsUnavailable
    maybe_sent: bool = False  # …as a timeout after the request went out would (the code may still arrive)
    retry_after_s: int | None = None  # B16b: …as a spent hourly budget does (its wait)

    async def send_sms(self, msisdn: str, text: str, *, purpose: str, locale: str) -> str:
        if self.fail_next > 0:
            self.fail_next -= 1
            if self.maybe_sent:  # it went out, the answer didn't come back
                self.sent.append(SentSms(msisdn, text, purpose, locale))
            raise SmsUnavailable(
                "test: the SMS gateway is down", maybe_sent=self.maybe_sent, retry_after_s=self.retry_after_s
            )
        self.sent.append(SentSms(msisdn, text, purpose, locale))
        return f"fake-{len(self.sent)}"

    async def aclose(self) -> None:
        return None

    def to(self, msisdn: str) -> list[SentSms]:
        return [m for m in self.sent if m.msisdn == msisdn]

    def last_code(self, msisdn: str) -> str:
        mine = self.to(msisdn)
        assert mine, "no SMS sent to that number"
        return mine[-1].code
