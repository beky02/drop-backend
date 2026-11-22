"""tools/telebirr_mock_server.py through `MockTelebirr` (the adapter) — no sockets."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime

import httpx
import pytest

from app.adapters.telebirr.signing import sign_fields
from app.shared.ports import (
    CreateOrderRequest,
    InvalidNotifySignature,
    RefundRequest,
    TelebirrAuthError,
    TelebirrError,
    TelebirrOrderNotFound,
    TelebirrUnavailable,
)
from tests._keys import APP_ID, KeySet, MockTelebirrRig, mock_telebirr
from tools.telebirr_mock_server import create_mock_app, identity_for

LATER = datetime(2099, 1, 1, tzinfo=UTC)  # an expiry that hasn't passed


@pytest.fixture
def rig(telebirr_keys: KeySet) -> MockTelebirrRig:
    return mock_telebirr(telebirr_keys)


async def _order(rig: MockTelebirrRig, amount: int = 5000) -> uuid.UUID:
    order_id = uuid.uuid4()
    await rig.adapter.create_order(
        CreateOrderRequest(order_id, amount, "DROP top-up", "http://api/notify", LATER)
    )
    return order_id


# ---------------------------------------------------------------- auth
async def test_auth_code_maps_to_stable_identity(rig: MockTelebirrRig) -> None:
    first = await rig.adapter.exchange_auth_code("test-251912345642")
    again = await rig.adapter.exchange_auth_code("test-251912345642")
    other = await rig.adapter.exchange_auth_code("test-251712345607")
    assert first == again
    assert first.open_id.startswith("mock-") and first.open_id != other.open_id
    assert (first.msisdn, first.kyc_level, first.dob) == ("251912345642", 2, date(1994, 5, 17))
    assert first.name and " " in first.name
    assert "251912345642" not in repr(first) and first.name not in repr(first)  # PII kept out of repr


async def test_auth_code_modifiers(rig: MockTelebirrRig) -> None:
    minor = await rig.adapter.exchange_auth_code("test-251912345642-minor")
    assert minor.dob == date(2012, 6, 1)
    no_dob = await rig.adapter.exchange_auth_code("test-251912345642-nodob-l1")
    assert (no_dob.dob, no_dob.kyc_level) == (None, 1)
    assert minor.open_id == no_dob.open_id  # same MSISDN → same person


@pytest.mark.parametrize(
    "code", ["", "test-", "test-0912345642", "test-251812345642", "prod-251912345642", "x" * 300]
)
async def test_bad_auth_codes_401(rig: MockTelebirrRig, code: str) -> None:
    with pytest.raises(TelebirrAuthError):
        await rig.adapter.exchange_auth_code(code)
    assert identity_for(code) is None


async def test_unsigned_request_refused(rig: MockTelebirrRig, telebirr_keys: KeySet) -> None:
    async with rig.server_client() as client:
        resp = await client.post(
            "/mock/v1/auth/token", json={"authCode": "test-251912345642", "appId": APP_ID}
        )
        assert resp.status_code == 400
        forged = sign_fields(
            telebirr_keys.telebirr_private(), {"authCode": "test-251912345642", "appId": APP_ID}
        )
        assert (await client.post("/mock/v1/auth/token", json=forged)).status_code == 400  # wrong key
        assert (await client.post("/mock/v1/auth/token", content=b"nope")).status_code == 400


# ---------------------------------------------------------------- orders, notify, query, refunds
async def test_create_order_payload_and_idempotency(rig: MockTelebirrRig) -> None:
    order_id = uuid.uuid4()
    request = CreateOrderRequest(order_id, 5000, "DROP top-up", "http://api/notify", LATER)
    payload = await rig.adapter.create_order(request)
    assert payload.merch_order_id == order_id and payload.prepay_id.startswith("prepay-")
    assert payload.bridge_payload["amount"] == "50.00"
    assert await rig.adapter.create_order(request) == payload
    with pytest.raises(TelebirrError):
        await rig.adapter.create_order(
            CreateOrderRequest(order_id, 6000, "DROP top-up", "http://api/notify", LATER)
        )


async def test_simulate_pay_sends_notify_that_verifies(rig: MockTelebirrRig) -> None:
    order_id = await _order(rig)
    async with rig.server_client() as client:
        resp = await client.post(f"/simulate/pay/{order_id}")
    assert resp.json()["notify"] == {"delivered": True, "httpStatus": 200}
    event = rig.adapter.verify_notify(rig.sink.raw[-1])
    assert (event.kind, event.merch_order_id, event.state, event.amount_santim) == (
        "PAYMENT",
        order_id,
        "PAID",
        5000,
    )
    assert event.trade_no and event.trade_no.startswith("MOCK")
    status = await rig.adapter.query_order(order_id)
    assert (status.state, status.amount_santim, status.trade_no) == ("PAID", 5000, event.trade_no)
    assert status.paid_at is not None


async def test_tampered_or_foreign_notify_rejected(rig: MockTelebirrRig, telebirr_keys: KeySet) -> None:
    order_id = await _order(rig)
    async with rig.server_client() as client:
        await client.post(f"/simulate/pay/{order_id}")
    body = json.loads(rig.sink.raw[-1])
    bad_bodies = [
        json.dumps({**body, "amount": "5000.00"}).encode(),
        b"not json",
        json.dumps([body]).encode(),
        json.dumps({**body, "amount": 5000}).encode(),
        json.dumps(sign_fields(telebirr_keys.merchant_private(), dict(body.items()))).encode(),
        json.dumps(sign_fields(telebirr_keys.telebirr_private(), {**body, "appId": "someone-else"})).encode(),
        json.dumps(sign_fields(telebirr_keys.telebirr_private(), {**body, "status": "WEIRD"})).encode(),
        json.dumps(sign_fields(telebirr_keys.telebirr_private(), {**body, "merchOrderId": "x"})).encode(),
        json.dumps(
            sign_fields(telebirr_keys.telebirr_private(), {k: v for k, v in body.items() if k != "amount"})
        ).encode(),
    ]
    for raw in bad_bodies:
        with pytest.raises(InvalidNotifySignature):
            rig.adapter.verify_notify(raw)


async def test_failed_payment_and_lost_notify(rig: MockTelebirrRig) -> None:
    failed = await _order(rig)
    lost = await _order(rig)
    async with rig.server_client() as client:
        assert (await client.post(f"/simulate/pay/{failed}?outcome=fail")).json()["status"] == "FAILED"
        resp = await client.post(f"/simulate/pay/{lost}?deliver=false")
        assert resp.json() == {
            "merchOrderId": str(lost),
            "status": "PAID",
            "notify": {"delivered": False, "httpStatus": None},
        }
        assert (await client.post(f"/simulate/pay/{lost}?outcome=maybe")).status_code == 400
        assert (await client.post(f"/simulate/pay/{uuid.uuid4()}")).status_code == 404
    assert rig.adapter.verify_notify(rig.sink.raw[-1]).state == "FAILED"
    assert len(rig.sink.raw) == 1  # the lost one sent nothing
    assert (await rig.adapter.query_order(lost)).state == "PAID"  # reconciliation can still see it (B09)


async def test_query_unknown_order(rig: MockTelebirrRig) -> None:
    with pytest.raises(TelebirrOrderNotFound):
        await rig.adapter.query_order(uuid.uuid4())


async def test_refunds_partial_over_and_idempotent(rig: MockTelebirrRig) -> None:
    order_id = await _order(rig, 5000)
    unpaid = await rig.adapter.refund(RefundRequest(order_id, uuid.uuid4(), 100, "return"))
    assert (unpaid.state, unpaid.failure_code) == ("FAILED", "NOT_PAID")
    async with rig.server_client() as client:
        await client.post(f"/simulate/pay/{order_id}")
    first_id = uuid.uuid4()
    first = await rig.adapter.refund(RefundRequest(order_id, first_id, 3000, "return"))
    assert first.state == "SUCCEEDED" and first.refund_no
    assert await rig.adapter.refund(RefundRequest(order_id, first_id, 3000, "return")) == first  # replay
    over = await rig.adapter.refund(RefundRequest(order_id, uuid.uuid4(), 2001, "return"))
    assert (over.state, over.failure_code) == ("FAILED", "EXCEEDS_REFUNDABLE")
    rest = await rig.adapter.refund(RefundRequest(order_id, uuid.uuid4(), 2000, "return"))
    assert rest.state == "SUCCEEDED"
    with pytest.raises(TelebirrOrderNotFound):
        await rig.adapter.refund(RefundRequest(uuid.uuid4(), uuid.uuid4(), 100, "return"))


# ---------------------------------------------------------------- transport failures, env guard
class _Boom(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)


class _Status(httpx.AsyncBaseTransport):
    def __init__(self, status: int, content: bytes = b"{}") -> None:
        self.status, self.content = status, content

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(self.status, content=self.content)


async def test_unreachable_and_5xx_are_unavailable(telebirr_keys: KeySet) -> None:
    for transport in (_Boom(), _Status(503)):
        rig = mock_telebirr(telebirr_keys, transport=transport)
        with pytest.raises(TelebirrUnavailable) as err:
            await rig.adapter.exchange_auth_code("test-251912345642")
        assert "251912345642" not in str(err.value)
        await rig.adapter.aclose()


@pytest.mark.parametrize(
    "content",
    [
        b"not json",
        b"[]",
        b'{"openId": "x"}',
        b'{"openId": 1, "msisdn": "m", "name": "n", "kycLevel": 2, "dob": null}',
    ],
)
async def test_malformed_answers_are_telebirr_errors(telebirr_keys: KeySet, content: bytes) -> None:
    rig = mock_telebirr(telebirr_keys, transport=_Status(200, content))
    with pytest.raises(TelebirrError):
        await rig.adapter.exchange_auth_code("test-251912345642")


@pytest.mark.parametrize("status", [400, 403, 418])
async def test_unexpected_status_codes(telebirr_keys: KeySet, status: int) -> None:
    rig = mock_telebirr(telebirr_keys, transport=_Status(status))
    with pytest.raises(TelebirrError) as err:
        await rig.adapter.exchange_auth_code("test-251912345642")
    assert not isinstance(err.value, TelebirrAuthError)  # 400 = our request was refused: ops, not the user
    with pytest.raises(TelebirrError):
        await rig.adapter.create_order(CreateOrderRequest(uuid.uuid4(), 100, "t", "http://n", LATER))
    with pytest.raises(TelebirrError):
        await rig.adapter.query_order(uuid.uuid4())
    with pytest.raises(TelebirrError):
        await rig.adapter.refund(RefundRequest(uuid.uuid4(), uuid.uuid4(), 100, "r"))


@pytest.mark.parametrize("env", ["", "staging", "production"])
def test_mock_refuses_outside_dev_test(env: str) -> None:
    with pytest.raises(RuntimeError, match="refuses"):
        create_mock_app(env=env)


async def test_notify_receiver_down_is_reported(telebirr_keys: KeySet) -> None:
    rig = mock_telebirr(telebirr_keys)
    rig.sink.status_code = 500
    order_id = await _order(rig)
    async with rig.server_client() as client:
        resp = await client.post(f"/simulate/pay/{order_id}")
    assert resp.json()["notify"] == {"delivered": False, "httpStatus": 500}


async def test_healthz(rig: MockTelebirrRig) -> None:
    async with rig.server_client() as client:
        assert (await client.get("/healthz")).json() == {"status": "ok", "service": "telebirr-mock"}


async def test_refund_modes_and_refund_notify(rig: MockTelebirrRig) -> None:
    """B09: the dev switches the refund tests rely on."""
    order_id = await _order(rig, 5000)
    async with rig.server_client() as client:
        await client.post(f"/simulate/pay/{order_id}?deliver=false")

        async def refund(amount: int, refund_id: uuid.UUID) -> object:
            return await rig.adapter.refund(RefundRequest(order_id, refund_id, amount, "r", "http://api/r"))

        await client.post("/simulate/refunds?mode=fail&code=BLOCKED_PAYER")
        blocked = await rig.adapter.refund(RefundRequest(order_id, uuid.uuid4(), 100, "r"))
        assert (blocked.state, blocked.failure_code) == ("FAILED", "BLOCKED_PAYER")
        await client.post("/simulate/refunds?mode=unavailable")
        with pytest.raises(TelebirrUnavailable):
            await refund(100, uuid.uuid4())
        await client.post("/simulate/refunds?mode=lost")
        lost = uuid.uuid4()
        with pytest.raises(TelebirrUnavailable):
            await refund(1000, lost)
        await client.post("/simulate/refunds?mode=pending")
        again = await rig.adapter.refund(RefundRequest(order_id, lost, 1000, "r"))
        assert again.state == "SUCCEEDED"  # it had gone through: the same id never pays twice
        slow = uuid.uuid4()
        assert (await rig.adapter.refund(RefundRequest(order_id, slow, 700, "r"))).state == "PENDING"
        done = await client.post(f"/simulate/refund/{slow}?outcome=fail&code=NOT_PAID")
        assert done.json()["status"] == "FAILED"
        assert (await client.post("/simulate/refunds?mode=sideways")).status_code == 400
    event = rig.adapter.verify_notify(rig.sink.raw[-1])
    assert (event.refund_request_id, event.refund_state, event.failure_code) == (slow, "FAILED", "NOT_PAID")
