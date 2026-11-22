"""Parse and verify a telebirr notify body (shared by the mock and real adapters).

Field names follow the mock wire format (`docs/telebirr.md` "Mock wire format"); the real ones are
TODO(docs/telebirr.md Q3).

- A body that doesn't verify (forged, not JSON, nested past the parser's limit, not a flat object of
  strings) raises `InvalidNotifySignature`: the caller stores it with `signature_valid=false` and does
  nothing else (TDD §7.2). These bodies come from anyone, so nothing here may raise anything else.
- So does one that verifies but is no notify of ours (another merchant's, or telebirr's answer to one of our
  calls: no notify type we know): it counts as unverified (B09 review R6).
- A notify of ours we can't use (an unknown status, a malformed id or amount) raises its subclass
  `SignedButMalformed`, with the fields: stored with `signature_valid=true`, not applied.
"""

from __future__ import annotations

from typing import Final, cast, get_args

from cryptography.hazmat.primitives.asymmetric import rsa

from app.adapters.telebirr.fields import failure_code, load_object, moment, order_id, reference
from app.adapters.telebirr.signing import amount_to_santim, verify_fields
from app.shared.ports import (
    InvalidNotifySignature,
    NotifyEvent,
    NotifyKind,
    OrderState,
    RefundState,
    SignedButMalformed,
)

REQUIRED: Final = ("notifyType", "appId", "merchOrderId", "status", "amount", "notifyTime")


def verify_notify_body(body: bytes, public_key: rsa.RSAPublicKey, app_id: str) -> NotifyEvent:
    try:
        loaded = load_object(body)
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        raise InvalidNotifySignature("notify body is not one JSON object") from None
    if not all(type(value) is str for value in loaded.values()):
        raise InvalidNotifySignature("notify body must be a flat object of strings")
    fields = cast(dict[str, str], loaded)
    if not verify_fields(public_key, fields):
        raise InvalidNotifySignature("notify signature does not verify")
    if fields.get("appId") != app_id or fields.get("notifyType") not in get_args(NotifyKind):
        raise InvalidNotifySignature("not a notify for this merchant")
    # from here on telebirr said it, to us
    if any(name not in fields for name in REQUIRED):
        raise SignedButMalformed("notify is missing fields", fields)
    kind, status = fields["notifyType"], fields["status"]
    try:
        merch_order_id = order_id(fields["merchOrderId"])
        amount = amount_to_santim(fields["amount"])
        notified_at = moment(fields["notifyTime"])
        if kind == "PAYMENT" and status in get_args(OrderState):
            return NotifyEvent(
                kind="PAYMENT",
                merch_order_id=merch_order_id,
                state=cast(OrderState, status),
                amount_santim=amount,
                trade_no=reference(fields.get("tradeNo")),
                notified_at=notified_at,
                fields=dict(fields),
            )
        if kind == "REFUND" and status in get_args(RefundState):
            return NotifyEvent(
                kind="REFUND",
                merch_order_id=merch_order_id,
                state=None,
                amount_santim=amount,
                trade_no=None,
                notified_at=notified_at,
                refund_request_id=order_id(fields.get("refundRequestNo")),
                refund_state=cast(RefundState, status),
                refund_no=reference(fields.get("refundNo")),
                failure_code=failure_code(fields.get("failureCode")),
                fields=dict(fields),
            )
    except ValueError:
        raise SignedButMalformed("notify id, amount or reference is malformed", fields) from None
    raise SignedButMalformed("notify status is unknown", fields)
