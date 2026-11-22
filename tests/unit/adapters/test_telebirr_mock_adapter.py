"""`MockTelebirr` believes only what telebirr signed, for the order it asked about (B09 plan D8, F11–F13)."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import httpx
import pytest

from app.adapters.telebirr.signing import sign_fields
from app.shared.ports import (
    TelebirrError,
    TelebirrOrderNotFound,
    TelebirrReportUnreadable,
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
RESPONSE_TYPES = {"query": "ORDER_QUERY", "settlement": "SETTLEMENT"}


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


async def test_signed_answers_are_read(telebirr_keys: KeySet) -> None:
    paid = await _answer(telebirr_keys, 200, QUERY_OK).query_order(ORDER)
    assert (paid.state, paid.amount_santim, paid.trade_no) == ("PAID", 5000, "T1")
    assert paid.evidence["merchOrderId"] == str(ORDER)


@pytest.mark.parametrize("state", ["PROCESSING", "", "paid", None])
async def test_query_unknown_state_is_not_a_payment(telebirr_keys: KeySet, state: str | None) -> None:
    fields = {k: v for k, v in QUERY_OK.items() if k != "status"}
    if state is not None:
        fields["status"] = state
    with pytest.raises(TelebirrError):
        await _answer(telebirr_keys, 200, fields).query_order(ORDER)


async def test_409_never_reads_as_paid(telebirr_keys: KeySet) -> None:
    with pytest.raises(TelebirrError):
        await _answer(telebirr_keys, 409, QUERY_OK).query_order(ORDER)


@pytest.mark.parametrize(
    "change", [{"merchOrderId": str(uuid.uuid4())}, {"appId": "someone-else"}, {"merchOrderId": "x"}]
)
async def test_query_wrong_id_refused(telebirr_keys: KeySet, change: dict[str, str]) -> None:
    """F13: another order's answer used to be taken as this order's payment."""
    with pytest.raises(TelebirrError):
        await _answer(telebirr_keys, 200, {**QUERY_OK, **change}).query_order(ORDER)


@pytest.mark.parametrize("key", ["none", "merchant"])
@pytest.mark.parametrize("status", [200, 404, 409])
async def test_unsigned_answer_refused(telebirr_keys: KeySet, key: str, status: int) -> None:
    """A query answer moves money: not even a refusal or a 404 counts unsigned."""
    for fields in (QUERY_OK, {**QUERY_OK, "status": "FAILED", "error": "ORDER_NOT_FOUND"}):
        with pytest.raises(TelebirrError) as err:
            await _answer(telebirr_keys, status, fields, key=key).query_order(ORDER)
        assert not isinstance(err.value, TelebirrOrderNotFound)


async def test_signed_404_is_not_found(telebirr_keys: KeySet) -> None:
    fields = {"appId": APP_ID, "merchOrderId": str(ORDER), "error": "ORDER_NOT_FOUND"}
    with pytest.raises(TelebirrOrderNotFound):
        await _answer(telebirr_keys, 404, fields).query_order(ORDER)


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_throttled_or_5xx_is_unavailable(telebirr_keys: KeySet, status: int) -> None:
    with pytest.raises(TelebirrUnavailable):
        await _answer(telebirr_keys, status, {}, key="none").query_order(ORDER)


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
    for broken in ("no json", "{}", "[" * 100_000):
        with pytest.raises(TelebirrReportUnreadable) as err:
            await _answer(telebirr_keys, 200, {**fields, "rows": broken}).fetch_settlement(DAY)
        assert err.value.evidence["rows"] == broken  # kept
    # B09g: one bad row doesn't discard the signed day
    mixed = json.dumps([{"kind": "OTHER"}, rows[0], {**rows[1], "id": "RF-1"}])
    report = await _answer(telebirr_keys, 200, {**fields, "rows": mixed}).fetch_settlement(DAY)
    assert [r.subject_id for r in report.rows] == [ORDER]
    assert report.bad_rows == (0, 2)
