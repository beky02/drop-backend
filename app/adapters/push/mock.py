"""Push adapters (B10, plan D10). telebirr hasn't said whether merchants may push to mini-app users (Q6), so:

- `NoPush` (`PUSH_MODE=none`, the default and production's): `available` is False, so no push row is queued.
- `MockPush` (`PUSH_MODE=mock`, dev and tests): keeps the last 200 pushes in memory (`sent`) and, when a sink
  URL is given, also posts them to `tools/sms_sink.py` (`POST /push`) for developers to look at.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import httpx

from app.shared.ports import PushUnavailable


@dataclass(frozen=True, slots=True)
class SentPush:
    open_id: str
    title: str
    body: str
    deep_link: str | None


class NoPush:
    available = False

    async def push(self, open_id: str, title: str, body: str, *, deep_link: str | None = None) -> str:
        raise PushUnavailable("there is no push channel (docs/telebirr.md Q6)")

    async def aclose(self) -> None:
        return None


class MockPush:
    available = True

    def __init__(
        self,
        sink_url: str | None = None,
        *,
        timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.sent: deque[SentPush] = deque(maxlen=200)
        self._client = (
            None
            if sink_url is None
            else httpx.AsyncClient(base_url=sink_url, timeout=timeout_s, transport=transport)
        )

    async def push(self, open_id: str, title: str, body: str, *, deep_link: str | None = None) -> str:
        if self._client is not None:
            try:
                resp = await self._client.post(
                    "/push", json={"to": open_id, "title": title, "body": body, "deepLink": deep_link}
                )
            except httpx.HTTPError:
                raise PushUnavailable("the push sink could not be reached") from None
            if resp.status_code != 202:
                raise PushUnavailable("the push sink refused the message")
        self.sent.append(SentPush(open_id, title, body, deep_link))
        return f"push-{len(self.sent)}"

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
