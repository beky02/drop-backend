"""Push adapters (B10): `build_push(settings)` → `NoPush` (`PUSH_MODE=none`) or `MockPush` (`PUSH_MODE=mock`).
Called only from `app.entrypoints`."""

from __future__ import annotations

import httpx

from app.adapters.push.mock import MockPush, NoPush
from app.shared.config import Settings
from app.shared.ports import PushPort


def build_push(settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> PushPort:
    if settings.push_mode == "mock":
        sink = settings.sms_sink_url if settings.drop_env == "dev" else None
        return MockPush(sink, timeout_s=settings.notify_send_timeout_s, transport=transport)
    return NoPush()
