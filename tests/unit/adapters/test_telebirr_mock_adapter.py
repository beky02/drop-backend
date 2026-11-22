"""`MockTelebirr` believes only what telebirr signed, for the order it asked about (B09 plan D8, F11–F13)."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import httpx
import pytest

from app.adapters.telebirr.signing import sign_fields
from app.core.payments import refund_outcome
from app.shared.ports import (
    RefundRequest,
    TelebirrError,
    TelebirrOrderNotFound,
    TelebirrUnavailable,
)
from tests._keys import APP_ID, KeySet, mock_telebirr

ORDER, REFUND = uuid.uuid4(), uuid.uuid4()
DAY = date(2026, 11, 21)
QUERY_OK = {
    "appId": APP_ID,
    "merchOrderId": str(ORDER),
    "status": "PAID",
    "amount": "50.00",
    "tradeNo": "T1",
}
REFUND_OK = {
    "appId": APP_ID,
    "merchOrderId": str(ORDER),
    "refundRequestNo": str(REFUND),
    "amount": "30.00",
    "status": "SUCCEEDED",
    "refundNo": "RF1",
}


RESPONSE_TYPES = {"query": "ORDER_QUERY", "refunds": "REFUND", "settlement": "SETTLEMENT"}


def _answer(keys: KeySet, status: int, fields: dict[str, Any], *, key: str = "telebirr") -> Any:
    """telebirr's answer to whatever is asked (the binding itself: test_b09_review_adapter.py)."""

    def answer(request: httpx.Request) -> httpx.Response:
        asked = json.loads(request.content)
        full: dict[str, Any] = {"nonce": asked["nonce"], **fields}
        if response_type := RESPONSE_TYPES.get(request.url.path.rsplit("/", 1)[-1]):
            full = {"responseType": response_type, **full}
        if key != "none":
            signer = keys.telebirr_private() if key == "telebirr" else keys.merchant_private()
            full = dict(sign_fields(signer, full))
        return httpx.Response(status, content=json.dumps(full).encode())

    transport = httpx.MockTransport(answer)
    return mock_telebirr(keys, transport=transport).adapter


def _request() -> RefundRequest:
    return RefundRequest(ORDER, REFUND, 3000, "return")


async def test_signed_answers_are_read(telebirr_keys: KeySet) -> None:
    paid = await _answer(telebirr_keys, 200, QUERY_OK).query_order(ORDER)
    assert (paid.state, paid.amount_santim, paid.trade_no) == ("PAID", 5000, "T1")
    assert paid.evidence["merchOrderId"] == str(ORDER)
    done = await _answer(telebirr_keys, 200, REFUND_OK).refund(_request())
    assert (done.state, done.refund_no) == ("SUCCEEDED", "RF1")


@pytest.mark.parametrize(("state", "code"), [("FAILED", "NOT_PAID"), ("PENDING", None)])
async def test_refund_200_not_success(telebirr_keys: KeySet, state: str, code: str | None) -> None:
    """F11: any 200 used to count as a successful refund."""
    fields = {**REFUND_OK, "status": state}
    if code:
        fields["error"] = code
    got = await _answer(telebirr_keys, 200, fields).refund(_request())
    assert (got.state, got.failure_code) == (state, code)


@pytest.mark.parametrize("state", ["PROCESSING", "", "succeeded", None])
async def test_refund_unknown_state_is_not_success(telebirr_keys: KeySet, state: str | None) -> None:
    fields = {k: v for k, v in REFUND_OK.items() if k != "status"}
    if state is not None:
        fields["status"] = state
    with pytest.raises(TelebirrError):
        await _answer(telebirr_keys, 200, fields).refund(_request())


async def test_unknown_refusal_not_failed(telebirr_keys: KeySet) -> None:
    """F12: a refusal we don't know never reverses: the adapter passes it on, the core sends it to review."""
    fields = {**REFUND_OK, "status": "FAILED", "error": "DUPLICATE_REQUEST"}
    got = await _answer(telebirr_keys, 409, fields).refund(_request())
    assert (got.state, got.failure_code) == ("FAILED", "DUPLICATE_REQUEST")
    decided = refund_outcome(
        got.state, got.failure_code, status="SENT", attempts=1, reversible=True, success_seen=False
    )
    assert decided == "REVIEW"


async def test_409_never_reads_as_success(telebirr_keys: KeySet) -> None:
    with pytest.raises(TelebirrError):
        await _answer(telebirr_keys, 409, REFUND_OK).refund(_request())


async def test_free_text_failure_code_is_not_kept(telebirr_keys: KeySet) -> None:
    """Codes end up in finance cases and logs: never free text (rule 11)."""
    fields = {**REFUND_OK, "status": "FAILED", "error": "payer Abebe 0911223344 blocked"}
    got = await _answer(telebirr_keys, 409, fields).refund(_request())
    assert got.failure_code is None


@pytest.mark.parametrize(
    "change", [{"merchOrderId": str(uuid.uuid4())}, {"appId": "someone-else"}, {"merchOrderId": "x"}]
)
async def test_query_wrong_id_refused(telebirr_keys: KeySet, change: dict[str, str]) -> None:
    """F13: another order's answer used to be taken as this order's payment."""
    with pytest.raises(TelebirrError):
        await _answer(telebirr_keys, 200, {**QUERY_OK, **change}).query_order(ORDER)


@pytest.mark.parametrize(
    "change",
    [
        {"merchOrderId": str(uuid.uuid4())},
        {"refundRequestNo": str(uuid.uuid4())},
        {"amount": "29.99"},
        {"appId": "someone-else"},
    ],
)
async def test_refund_answer_for_another_refund_refused(
    telebirr_keys: KeySet, change: dict[str, str]
) -> None:
    with pytest.raises(TelebirrError):
        await _answer(telebirr_keys, 200, {**REFUND_OK, **change}).refund(_request())


@pytest.mark.parametrize("key", ["none", "merchant"])
@pytest.mark.parametrize("status", [200, 404, 409])
async def test_unsigned_answer_refused(telebirr_keys: KeySet, key: str, status: int) -> None:
    """Query and refund answers move money: not even a refusal or a 404 counts unsigned."""
    adapter = _answer(telebirr_keys, status, {**REFUND_OK, "status": "FAILED", "error": "NOT_PAID"}, key=key)
    with pytest.raises(TelebirrError) as err:
        await adapter.refund(_request())
    assert not isinstance(err.value, TelebirrOrderNotFound)
    with pytest.raises(TelebirrError) as err:
        await _answer(telebirr_keys, status, QUERY_OK, key=key).query_order(ORDER)
    assert not isinstance(err.value, TelebirrOrderNotFound)


async def test_signed_404_is_not_found(telebirr_keys: KeySet) -> None:
    fields = {"appId": APP_ID, "merchOrderId": str(ORDER), "error": "ORDER_NOT_FOUND"}
    with pytest.raises(TelebirrOrderNotFound):
        await _answer(telebirr_keys, 404, fields).query_order(ORDER)


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_throttled_or_5xx_is_unavailable(telebirr_keys: KeySet, status: int) -> None:
    with pytest.raises(TelebirrUnavailable):
        await _answer(telebirr_keys, status, {}, key="none").refund(_request())


async def test_total_timeout(telebirr_keys: KeySet) -> None:
    import asyncio

    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200, json={})

    adapter = mock_telebirr(telebirr_keys, transport=httpx.MockTransport(slow), timeout_s=0.05).adapter
    with pytest.raises(TelebirrUnavailable):
        await adapter.query_order(ORDER)


async def test_settlement_read_and_checked(telebirr_keys: KeySet) -> None:
    rows = [
        {"kind": "PAYMENT", "id": str(ORDER), "amount": "50.00", "tradeNo": "T1"},
        {"kind": "REFUND", "id": str(REFUND), "amount": "30.00"},
    ]
    fields = {"appId": APP_ID, "day": DAY.isoformat(), "rows": json.dumps(rows)}
    report = await _answer(telebirr_keys, 200, fields).fetch_settlement(DAY)
    assert [(r.kind, r.subject_id, r.amount_santim) for r in report.rows] == [
        ("PAYMENT", ORDER, 5000),
        ("REFUND", REFUND, 3000),
    ]
    with pytest.raises(TelebirrError):  # another day's report
        await _answer(telebirr_keys, 200, fields).fetch_settlement(date(2026, 11, 20))
    for broken in ("no json", "{}", '[{"kind":"OTHER"}]', "[" * 100_000):
        with pytest.raises(TelebirrError):
            await _answer(telebirr_keys, 200, {**fields, "rows": broken}).fetch_settlement(DAY)
