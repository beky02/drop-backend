"""The dev/test SMS sink adapter (B10): posts each SMS to `tools/sms_sink.py` (`POST /messages`), which keeps
the last 200 in memory. Never in production (`SMS_MODE=afromessage` is required there).

Errors become `SmsUnavailable` with a fixed message: never the number, the text or the sink's answer.
"""

from __future__ import annotations

import httpx

from app.shared.ports import SmsUnavailable


class SinkSms:
    def __init__(self, base_url: str, *, timeout_s: float, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout_s, transport=transport)

    async def send_sms(self, msisdn: str, text: str, *, purpose: str, locale: str) -> str:
        body = {"to": msisdn, "text": text, "locale": locale, "purpose": purpose}
        try:
            resp = await self._client.post("/messages", json=body)
        except (httpx.ConnectError, httpx.ConnectTimeout):  # never reached it: surely not sent
            raise SmsUnavailable("the SMS sink could not be reached") from None
        except httpx.HTTPError:  # the request may have gone out (a read or write timeout, a dropped answer)
            raise SmsUnavailable("the SMS sink did not answer", maybe_sent=True) from None
        if resp.status_code != 202:
            raise SmsUnavailable("the SMS sink refused the message")
        try:
            queued = resp.json()["queued"]
        except (ValueError, KeyError, TypeError):  # it took the message (202) but answered oddly
            raise SmsUnavailable("the SMS sink answered something else", maybe_sent=True) from None
        return f"sink-{queued}"

    async def aclose(self) -> None:
        await self._client.aclose()
