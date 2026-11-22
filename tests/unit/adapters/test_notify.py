"""adapters/telebirr/notify.py (B09 F5, F14): an unauthenticated body never raises anything but a refusal."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.adapters.telebirr.notify import verify_notify_body
from app.adapters.telebirr.signing import sign_fields
from app.shared.ports import InvalidNotifySignature, NotifyEvent, SignedButMalformed
from tests._keys import APP_ID, KeySet

ORDER, REFUND = uuid.uuid4(), uuid.uuid4()
PAYMENT = {
    "notifyType": "PAYMENT",
    "appId": APP_ID,
    "merchOrderId": str(ORDER),
    "status": "PAID",
    "amount": "50.00",
    "notifyTime": "2026-11-22T10:00:00.000+03:00",
    "tradeNo": "MOCK123",
}
REFUNDED = {
    "notifyType": "REFUND",
    "appId": APP_ID,
    "merchOrderId": str(ORDER),
    "refundRequestNo": str(REFUND),
    "status": "SUCCEEDED",
    "amount": "30.00",
    "notifyTime": "2026-11-22T10:00:00.000+03:00",
    "refundNo": "RF1",
}


def _verify(keys: KeySet, body: bytes) -> NotifyEvent:
    return verify_notify_body(body, keys.telebirr_public(), APP_ID)


def _signed(keys: KeySet, fields: dict[str, Any]) -> bytes:
    return json.dumps(sign_fields(keys.telebirr_private(), fields)).encode()


@pytest.mark.parametrize("depth", [8000, 16_384, 100_000])
def test_deep_nesting_is_invalid_not_500(telebirr_keys: KeySet, depth: int) -> None:
    for body in (b"[" * depth, b"[" * depth + b"]" * depth, b'{"a":' * depth):
        with pytest.raises(InvalidNotifySignature):
            _verify(telebirr_keys, body)


@pytest.mark.parametrize(
    "body",
    [
        b"\xff\xfe\x00",
        b"9" * 8000,
        b'{"a":"\\ud800","sign":"x","sign_type":"SHA256WithRSA-PSS"}',
        b'{"a":"\\u0000"}',
        b'{"a":NaN}',
        '{"sign":"é","sign_type":"SHA256WithRSA-PSS"}'.encode(),
    ],
)
def test_junk_is_invalid(telebirr_keys: KeySet, body: bytes) -> None:
    with pytest.raises(InvalidNotifySignature) as err:
        _verify(telebirr_keys, body)
    assert not isinstance(err.value, SignedButMalformed)


def test_refund_notify_names_its_refund(telebirr_keys: KeySet) -> None:
    """F5: two partial refunds of one order are told apart."""
    event = _verify(telebirr_keys, _signed(telebirr_keys, REFUNDED))
    assert (event.kind, event.merch_order_id, event.refund_request_id) == ("REFUND", ORDER, REFUND)
    assert (event.refund_state, event.state, event.amount_santim, event.refund_no) == (
        "SUCCEEDED",
        None,
        3000,
        "RF1",
    )


def test_refund_failure_code(telebirr_keys: KeySet) -> None:
    fields = {**REFUNDED, "status": "FAILED", "failureCode": "NOT_PAID"}
    assert _verify(telebirr_keys, _signed(telebirr_keys, fields)).failure_code == "NOT_PAID"


def test_notify_time_parsed(telebirr_keys: KeySet) -> None:
    event = _verify(telebirr_keys, _signed(telebirr_keys, PAYMENT))
    assert event.notified_at == datetime(2026, 11, 22, 7, 0, tzinfo=UTC)
    for bad in ("yesterday", "2026-11-22T10:00:00", ""):  # unreadable or naive: undated, not refused
        assert (
            _verify(telebirr_keys, _signed(telebirr_keys, {**PAYMENT, "notifyTime": bad})).notified_at is None
        )


@pytest.mark.parametrize(
    "fields",
    [
        {**PAYMENT, "status": "PAYING"},
        {**PAYMENT, "merchOrderId": "nope"},
        {**PAYMENT, "amount": "50"},
        {**PAYMENT, "tradeNo": "T\u00001"},
        {**PAYMENT, "tradeNo": "T" * 129},
        {k: v for k, v in PAYMENT.items() if k != "amount"},
        {**REFUNDED, "refundRequestNo": "nope"},
        {k: v for k, v in REFUNDED.items() if k != "refundRequestNo"},
        {**REFUNDED, "status": "PAID"},
    ],
)
def test_signed_but_malformed(telebirr_keys: KeySet, fields: dict[str, str]) -> None:
    with pytest.raises(SignedButMalformed) as err:
        _verify(telebirr_keys, _signed(telebirr_keys, fields))
    assert err.value.fields["appId"] == fields["appId"]


@pytest.mark.parametrize(
    "fields",
    [
        {**PAYMENT, "appId": "someone-else"},
        {k: v for k, v in PAYMENT.items() if k != "appId"},
        {k: v for k, v in PAYMENT.items() if k != "notifyType"},
        {**PAYMENT, "notifyType": "MARKETING"},
    ],
)
def test_signed_but_no_notify_of_ours_counts_as_unverified(
    telebirr_keys: KeySet, fields: dict[str, str]
) -> None:
    """Review R6: telebirr's signature alone doesn't buy unlimited storage."""
    with pytest.raises(InvalidNotifySignature) as err:
        _verify(telebirr_keys, _signed(telebirr_keys, fields))
    assert not isinstance(err.value, SignedButMalformed)


def test_forged_is_not_signed_but_malformed(telebirr_keys: KeySet) -> None:
    body = json.dumps(sign_fields(telebirr_keys.merchant_private(), {**PAYMENT, "status": "X"})).encode()
    with pytest.raises(InvalidNotifySignature) as err:
        _verify(telebirr_keys, body)
    assert not isinstance(err.value, SignedButMalformed)
