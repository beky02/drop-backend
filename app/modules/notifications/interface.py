"""Public API of modules/notifications. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.notifications.service import (
    Notice,
    NotifyConfig,
    SendResult,
    TickResult,
    fan_out,
    fan_out_reminders,
    handle_drop_events,
    queue,
    queue_claim_notice,
    send,
    send_due,
    tick,
)

__all__ = [
    "Notice",
    "NotifyConfig",
    "SendResult",
    "TickResult",
    "fan_out",
    "fan_out_reminders",
    "handle_drop_events",
    "queue",
    "queue_claim_notice",
    "send",
    "send_due",
    "tick",
]
