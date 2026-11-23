"""The approved Ethio Telecom SMS gateway (B10, plan D10): **a placeholder**. Its API (endpoint, auth, short
code, delivery reports) isn't known yet (docs/telebirr.md Q10; TDD §11.4), so every send fails closed with
`SmsUnavailable`: rows wait, retry and then EXPIRE, and nothing is sent anywhere. Production requires
`SMS_MODE=gateway`, so production sends no SMS until this adapter is written.
"""

from __future__ import annotations

from app.shared.ports import SmsUnavailable


class GatewaySms:
    async def send_sms(self, msisdn: str, text: str, *, purpose: str, locale: str) -> str:
        raise SmsUnavailable("no SMS gateway is configured yet (docs/telebirr.md Q10)")

    async def aclose(self) -> None:
        return None
