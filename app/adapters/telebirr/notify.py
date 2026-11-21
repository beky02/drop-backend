"""Parse and verify a telebirr notify body (shared by the mock and real adapters).

Field names follow the mock wire format (`docs/telebirr.md` "Mock wire format"); the real ones are
TODO(docs/telebirr.md Q3). Anything that doesn't verify or doesn't have the expected shape raises
`InvalidNotifySignature` with a fixed message: the caller stores the raw body with `signature_valid=false`
and does nothing else (TDD §7.2).
"""

from __future__ import annotations

import json
import uuid
from typing import Final, get_args

from cryptography.hazmat.primitives.asymmetric import rsa

from app.adapters.telebirr.signing import amount_to_santim, verify_fields
from app.shared.ports import InvalidNotifySignature, NotifyEvent, NotifyKind, OrderState

REQUIRED: Final = ("notifyType", "appId", "merchOrderId", "status", "amount", "notifyTime")


def verify_notify_body(body: bytes, public_key: rsa.RSAPublicKey, app_id: str) -> NotifyEvent:
    try:
        fields = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise InvalidNotifySignature("notify body is not JSON") from None
    if not isinstance(fields, dict) or not all(type(k) is str and type(v) is str for k, v in fields.items()):
        raise InvalidNotifySignature("notify body must be a flat object of strings")
    if not verify_fields(public_key, fields):
        raise InvalidNotifySignature("notify signature does not verify")
    if any(name not in fields for name in REQUIRED) or fields["appId"] != app_id:
        raise InvalidNotifySignature("notify is missing fields or is for another merchant")
    kind, state = fields["notifyType"], fields["status"]
    if kind not in get_args(NotifyKind) or state not in get_args(OrderState):
        raise InvalidNotifySignature("notify type or status is unknown")
    try:
        merch_order_id = uuid.UUID(fields["merchOrderId"])
        amount = amount_to_santim(fields["amount"])
    except ValueError:
        raise InvalidNotifySignature("notify order id or amount is malformed") from None
    return NotifyEvent(
        kind=kind,
        merch_order_id=merch_order_id,
        state=state,
        amount_santim=amount,
        trade_no=fields.get("tradeNo") or None,
        fields=dict(fields),
    )
