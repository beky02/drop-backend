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
    PostponeTold,
    SendResult,
    TickResult,
    fan_out,
    fan_out_reminders,
    handle_drop_events,
    postpone_notices,
    queue,
    queue_claim_notice,
    reminder_ref,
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
    "PostponeTold",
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
    "postpone_notices",
    "purge_inbox",
    "queue",
    "queue_claim_notice",
    "reminder_ref",
    "send",
    "send_due",
    "tick",
    "unread_count",
]
