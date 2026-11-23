"""SMS adapters (B10): `build_sms(settings)` → the dev/test sink (`SMS_MODE=sink`) or the gateway placeholder
(`SMS_MODE=gateway`, plan D10). Called only from `app.entrypoints`."""

from __future__ import annotations

import httpx

from app.adapters.sms.gateway import GatewaySms
from app.adapters.sms.sink import SinkSms
from app.shared.config import Settings
from app.shared.ports import SmsPort


def build_sms(settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> SmsPort:
    if settings.sms_mode == "gateway":
        return GatewaySms()
    return SinkSms(settings.sms_sink_url, timeout_s=settings.notify_send_timeout_s, transport=transport)
