"""SMS adapters (B10, B16b): `build_sms(settings)` → the dev/test sink (`SMS_MODE=sink`) or AfroMessage with
the global hourly budget (`SMS_MODE=afromessage`, ADR-018 D2). Called only from `app.entrypoints`."""

from __future__ import annotations

import httpx

from app.adapters.sms.afromessage import afromessage_from_settings
from app.adapters.sms.budget import budget_from_settings
from app.adapters.sms.sink import SinkSms
from app.shared.config import Settings
from app.shared.ports import SmsPort


def build_sms(settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> SmsPort:
    if settings.sms_mode == "afromessage":
        return afromessage_from_settings(settings, budget=budget_from_settings(settings), transport=transport)
    return SinkSms(settings.sms_sink_url, timeout_s=settings.notify_send_timeout_s, transport=transport)
