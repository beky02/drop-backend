"""Public API of modules/notifications. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.notifications.inbox import (
    OutbidResult,
    PurgeResult,
    claim_update_row,
    demo_credit_row,
    mark_read,
    outbid_pass,
    page,
    unread_count,
)
from app.modules.notifications.inbox import purge as purge_inbox
from app.modules.notifications.schemas import InboxOut, NotificationOut, ReadIn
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
    "InboxOut",
    "Notice",
    "NotificationOut",
    "NotifyConfig",
    "OutbidResult",
    "PurgeResult",
    "ReadIn",
    "SendResult",
    "TickResult",
    "claim_update_row",
    "demo_credit_row",
    "fan_out",
    "fan_out_reminders",
    "handle_drop_events",
    "mark_read",
    "outbid_pass",
    "page",
    "purge_inbox",
    "queue",
    "queue_claim_notice",
    "send",
    "send_due",
    "tick",
    "unread_count",
]
