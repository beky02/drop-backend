"""Review X7 (S-M3, S-L1, S-L5, S-L6): telebirr's signature counts only for the question it answers, and ours
only for the operation it asks. Also X9 (S-L7) for the dev mock's switches.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import date
from typing import Any

import httpx
import pytest

from app.adapters.telebirr import build_telebirr
from app.adapters.telebirr.notify import verify_notify_body
from app.adapters.telebirr.signing import sign_fields
from app.shared.config import Settings
from app.shared.ports import InvalidNotifySignature, RefundRequest, TelebirrError, TelebirrOrderNotFound
from tests._keys import APP_ID, KeySet, mock_telebirr

ORDER, REFUND = uuid.UUID(int=1), uuid.UUID(int=2)
DAY = date(2026, 11, 21)
ECHO = "<the request's nonce>"
QUERY_OK = {
    "responseType": "ORDER_QUERY",
    "nonce": ECHO,
    "appId": APP_ID,
    "merchOrderId": str(ORDER),
    "status": "PAID",
    "amount": "50.00",
}
REFUND_OK = {
    "responseType": "REFUND",
    "nonce": ECHO,
    "appId": APP_ID,
    "merchOrderId": str(ORDER),
    "refundRequestNo": str(REFUND),
    "amount": "30.00",
    "status": "SUCCEEDED",
}
SETTLEMENT_OK = {
    "responseType": "SETTLEMENT",
    "nonce": ECHO,
    "appId": APP_ID,
    "day": DAY.isoformat(),
    "rows": "[]",
}


def _answering(keys: KeySet, status: int, fields: dict[str, str], encode: Any = None) -> Any:
    def answer(request: httpx.Request) -> httpx.Response:
        asked = json.loads(request.content)["nonce"]
        body = sign_fields(keys.telebirr_private(), {k: asked if v == ECHO else v for k, v in fields.items()})
        content = json.dumps(body).encode() if encode is None else encode(body)
        return httpx.Response(status, content=content)

    return mock_telebirr(keys, transport=httpx.MockTransport(answer)).adapter


async def _ask(adapter: Any, what: str) -> Any:
    if what == "query":
        return await adapter.query_order(ORDER)
    if what == "refund":
        return await adapter.refund(RefundRequest(ORDER, REFUND, 3000, "return"))
    return await adapter.fetch_settlement(DAY)


GOOD = {"query": QUERY_OK, "refund": REFUND_OK, "settlement": SETTLEMENT_OK}
TYPES = {"query": "ORDER_QUERY", "refund": "REFUND", "settlement": "SETTLEMENT"}


@pytest.mark.parametrize("what", sorted(GOOD))
async def test_answer_to_this_question_is_read(telebirr_keys: KeySet, what: str) -> None:
    assert await _ask(_answering(telebirr_keys, 200, GOOD[what]), what)


@pytest.mark.parametrize("what", sorted(GOOD))
@pytest.mark.parametrize("flaw", ["no_type", "other_type", "no_nonce", "other_nonce"])
async def test_answer_is_bound_to_its_question(telebirr_keys: KeySet, what: str, flaw: str) -> None:
    fields = dict(GOOD[what])
    if flaw == "no_type":
        del fields["responseType"]
    elif flaw == "other_type":
        fields["responseType"] = next(t for t in TYPES.values() if t != TYPES[what])
    elif flaw == "no_nonce":
        del fields["nonce"]
    else:
        fields["nonce"] = "0" * 32  # a genuine answer, replayed
    with pytest.raises(TelebirrError) as err:
        await _ask(_answering(telebirr_keys, 200, fields), what)
    assert not isinstance(err.value, TelebirrOrderNotFound)


@pytest.mark.parametrize("what", ["query", "refund"])
async def test_notify_is_never_an_answer(telebirr_keys: KeySet, what: str) -> None:
    fields = {k: v for k, v in GOOD[what].items() if k not in ("responseType", "nonce")}
    fields |= {"notifyType": "REFUND", "notifyTime": "2020-01-01T00:00:00+00:00"}
    with pytest.raises(TelebirrError):
        await _ask(_answering(telebirr_keys, 200, fields), what)


@pytest.mark.parametrize("what", ["query", "refund"])
@pytest.mark.parametrize("flaw", ["success_body", "no_error", "other_error", "error_and_status"])
async def test_404_needs_a_signed_not_found(telebirr_keys: KeySet, what: str, flaw: str) -> None:
    """S-M3: a signed PAID with HTTP 404 around it expired the order."""
    fields = dict(GOOD[what])
    if flaw != "success_body":
        del fields["status"]
    if flaw == "other_error":
        fields["error"] = "BUSY"
    elif flaw == "error_and_status":
        fields |= {"error": "ORDER_NOT_FOUND", "status": "FAILED"}
    with pytest.raises(TelebirrError) as err:
        await _ask(_answering(telebirr_keys, 404, fields), what)
    assert not isinstance(err.value, TelebirrOrderNotFound)


@pytest.mark.parametrize("what", ["query", "refund"])
async def test_signed_not_found_carries_its_evidence(telebirr_keys: KeySet, what: str) -> None:
    fields = {k: v for k, v in GOOD[what].items() if k != "status"} | {"error": "ORDER_NOT_FOUND"}
    with pytest.raises(TelebirrOrderNotFound) as err:
        await _ask(_answering(telebirr_keys, 404, fields), what)
    assert err.value.evidence["error"] == "ORDER_NOT_FOUND"
    assert "sign" in err.value.evidence


def _duplicated(body: dict[str, str]) -> bytes:
    return b'{"amount":"999.00",' + json.dumps(body).encode()[1:]


ENCODINGS: dict[str, Any] = {
    "bom": lambda body: json.dumps(body).encode("utf-8-sig"),
    "utf16": lambda body: json.dumps(body).encode("utf-16"),
    "utf32": lambda body: json.dumps(body).encode("utf-32"),
    "duplicate_key": _duplicated,
}


@pytest.mark.parametrize("encoding", sorted(ENCODINGS))
async def test_answers_have_one_reading(telebirr_keys: KeySet, encoding: str) -> None:
    with pytest.raises(TelebirrError):
        await _ask(_answering(telebirr_keys, 200, QUERY_OK, ENCODINGS[encoding]), "query")


@pytest.mark.parametrize("encoding", sorted(ENCODINGS))
def test_notifies_have_one_reading(telebirr_keys: KeySet, encoding: str) -> None:
    """S-L1: the stored bytes said FAILED to a first-wins reader and PAID to us."""
    fields = {
        "notifyType": "PAYMENT",
        "appId": APP_ID,
        "merchOrderId": str(ORDER),
        "status": "PAID",
        "amount": "50.00",
        "notifyTime": "2026-11-22T07:00:00+00:00",
    }
    body = ENCODINGS[encoding](sign_fields(telebirr_keys.telebirr_private(), fields))
    with pytest.raises(InvalidNotifySignature):
        verify_notify_body(body, telebirr_keys.telebirr_public(), APP_ID)


def test_refuses_our_own_key_as_telebirrs(telebirr_keys: KeySet) -> None:
    """S-L6: with it, anything we sign would be telebirr's word."""
    settings = Settings(
        _env_file=None,
        drop_env="test",
        telebirr_app_id=APP_ID,
        telebirr_private_key_path=telebirr_keys.merchant_private_path,
        telebirr_public_key_path=telebirr_keys.dir / "merchant_dev_public.pem",
    )
    with pytest.raises(RuntimeError, match="own key"):
        build_telebirr(settings)


# ---------------------------------------------------------------- the mock checks what real telebirr must
def _request(keys: KeySet, **over: str) -> dict[str, str]:
    fields = {
        "operation": "CREATE_ORDER",
        "appId": APP_ID,
        "merchOrderId": str(uuid.uuid4()),
        "shortCode": "000000",
        "amount": "50.00",
        "title": "DROP top-up",
        "notifyUrl": "http://sink/x",
        "nonce": uuid.uuid4().hex,
        "timestamp": str(int(time.time())),
        **over,
    }
    return sign_fields(keys.merchant_private(), fields)


async def test_our_request_is_good_for_one_operation_once(telebirr_keys: KeySet) -> None:
    rig = mock_telebirr(telebirr_keys)
    body = _request(telebirr_keys)
    async with rig.server_client() as client:
        assert (await client.post("/mock/v1/orders", json=body)).status_code == 200
        assert (await client.post("/mock/v1/orders", json=body)).status_code == 400  # replayed
        as_refund = _request(telebirr_keys, refundRequestNo=str(uuid.uuid4()))
        assert (await client.post("/mock/v1/refunds", json=as_refund)).status_code == 400
        old = _request(telebirr_keys, timestamp=str(int(time.time()) - 301))
        assert (await client.post("/mock/v1/orders", json=old)).status_code == 400


# ---------------------------------------------------------------- X9
@pytest.mark.parametrize(
    "path", ["/simulate/refunds?mode=fail", f"/simulate/pay/{ORDER}", f"/simulate/refund/{REFUND}"]
)
@pytest.mark.parametrize(
    "headers",
    [{}, {"x-drop-dev": "0"}, {"x-drop-dev": "1", "host": "evil.example:9090"}, {"host": "localhost:9090"}],
)
async def test_mock_switches_need_the_dev_header_and_host(
    telebirr_keys: KeySet, path: str, headers: dict[str, str]
) -> None:
    server = mock_telebirr(telebirr_keys).server
    transport = httpx.ASGITransport(app=server)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:9090") as client:
        assert (await client.post(path, headers=headers)).status_code == 403


async def test_mock_switch_with_header_and_host_works(telebirr_keys: KeySet) -> None:
    transport = httpx.ASGITransport(app=mock_telebirr(telebirr_keys).server)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:9090") as client:
        resp = await client.post("/simulate/refunds?mode=fail", headers={"x-drop-dev": "1"})
        assert resp.status_code == 200
