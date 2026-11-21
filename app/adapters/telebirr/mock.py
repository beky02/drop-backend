"""`MockTelebirr`: `TelebirrPort` against `tools/telebirr_mock_server.py` (TELEBIRR_MODE=mock, dev/test only).

Speaks the mock wire format (`docs/telebirr.md`): every request is a flat JSON object of strings signed with
our merchant key (`signing.sign_fields`); notifies are verified with the mock telebirr public key. Tests pass
an `httpx.ASGITransport` so no socket is opened.

Never logs or raises with request/response bodies: they carry auth codes, MSISDNs and names (rule 11).
"""

from __future__ import annotations

import secrets
import time
import uuid
from datetime import date, datetime
from typing import Any, Final, get_args

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa

from app.adapters.telebirr.notify import verify_notify_body
from app.adapters.telebirr.signing import amount_to_santim, santim_to_amount, sign_fields
from app.shared.ports import (
    CreateOrderRequest,
    NotifyEvent,
    OrderPayload,
    OrderState,
    OrderStatus,
    RefundRequest,
    RefundResult,
    TelebirrAuthError,
    TelebirrError,
    TelebirrIdentity,
    TelebirrOrderNotFound,
    TelebirrUnavailable,
)

AUTH_PATH: Final = "/mock/v1/auth/token"
ORDERS_PATH: Final = "/mock/v1/orders"
QUERY_PATH: Final = "/mock/v1/orders/query"
REFUNDS_PATH: Final = "/mock/v1/refunds"


class MockTelebirr:
    def __init__(
        self,
        *,
        base_url: str,
        app_id: str,
        short_code: str,
        merchant_private_key: rsa.RSAPrivateKey,
        telebirr_public_key: rsa.RSAPublicKey,
        timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._app_id = app_id
        self._short_code = short_code
        self._private_key = merchant_private_key
        self._public_key = telebirr_public_key
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout_s, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post(self, path: str, fields: dict[str, str]) -> tuple[int, dict[str, Any]]:
        body = sign_fields(
            self._private_key,
            {
                **fields,
                "appId": self._app_id,
                "nonce": secrets.token_hex(16),
                "timestamp": str(int(time.time())),
            },
        )
        try:
            resp = await self._client.post(path, json=body)
        except httpx.HTTPError:
            raise TelebirrUnavailable("telebirr request failed") from None
        if resp.status_code >= 500:
            raise TelebirrUnavailable("telebirr answered 5xx")
        try:
            data = resp.json()
        except ValueError:
            raise TelebirrError("telebirr answered non-JSON") from None
        if not isinstance(data, dict):
            raise TelebirrError("telebirr answered an unexpected shape")
        return resp.status_code, data

    async def exchange_auth_code(self, auth_code: str) -> TelebirrIdentity:
        status, data = await self._post(AUTH_PATH, {"authCode": auth_code})
        if status == 401:
            raise TelebirrAuthError("auth code rejected")
        # 400 = telebirr refused *our* request (bad merchant signature or format): an ops problem, not a bad
        # code, so it surfaces as 502 and a warning, not as a 401 the user can't fix.
        if status != 200:
            raise TelebirrError("unexpected status from auth exchange")
        try:
            dob_raw = data["dob"]
            identity = TelebirrIdentity(
                open_id=_str(data["openId"]),
                msisdn=_str(data["msisdn"]),
                name=_str(data["name"]),
                kyc_level=_int(data["kycLevel"]),
                dob=None if dob_raw is None else date.fromisoformat(_str(dob_raw)),
            )
        except (KeyError, TypeError, ValueError):
            raise TelebirrError("malformed identity from telebirr") from None
        return identity

    async def create_order(self, request: CreateOrderRequest) -> OrderPayload:
        status, data = await self._post(
            ORDERS_PATH,
            {
                "merchOrderId": str(request.merch_order_id),
                "shortCode": self._short_code,
                "amount": santim_to_amount(request.amount_santim),
                "title": request.title,
                "notifyUrl": request.notify_url,
            },
        )
        if status != 200:
            raise TelebirrError("create order refused")
        try:
            payload = data["bridgePayload"]
            if not isinstance(payload, dict) or not all(
                type(k) is str and type(v) is str for k, v in payload.items()
            ):
                raise TypeError("bridgePayload")
            return OrderPayload(request.merch_order_id, _str(data["prepayId"]), dict(payload))
        except (KeyError, TypeError):
            raise TelebirrError("malformed create-order answer") from None

    async def query_order(self, merch_order_id: uuid.UUID) -> OrderStatus:
        status, data = await self._post(QUERY_PATH, {"merchOrderId": str(merch_order_id)})
        if status == 404:
            raise TelebirrOrderNotFound("no such order at telebirr")
        if status != 200:
            raise TelebirrError("query order refused")
        try:
            state = _str(data["status"])
            if state not in get_args(OrderState):
                raise ValueError("status")
            paid_at = data.get("paidAt")
            return OrderStatus(
                merch_order_id=merch_order_id,
                state=state,  # type: ignore[arg-type]  # checked against OrderState above
                amount_santim=amount_to_santim(_str(data["amount"])),
                trade_no=data.get("tradeNo") or None,
                paid_at=None if paid_at is None else datetime.fromisoformat(_str(paid_at)),
            )
        except (KeyError, TypeError, ValueError):
            raise TelebirrError("malformed query answer") from None

    async def refund(self, request: RefundRequest) -> RefundResult:
        status, data = await self._post(
            REFUNDS_PATH,
            {
                "merchOrderId": str(request.merch_order_id),
                "refundRequestNo": str(request.refund_request_id),
                "amount": santim_to_amount(request.amount_santim),
                "reason": request.reason,
            },
        )
        if status == 404:
            raise TelebirrOrderNotFound("no such order at telebirr")
        if status == 409:
            code = data.get("error")
            return RefundResult(
                request.refund_request_id, "FAILED", None, code if isinstance(code, str) else None
            )
        if status != 200:
            raise TelebirrError("refund refused")
        refund_no = data.get("refundNo")
        return RefundResult(
            request.refund_request_id, "SUCCEEDED", refund_no if isinstance(refund_no, str) else None
        )

    def verify_notify(self, body: bytes) -> NotifyEvent:
        return verify_notify_body(body, self._public_key, self._app_id)


def _str(value: object) -> str:
    if type(value) is not str:
        raise TypeError("expected str")
    return value


def _int(value: object) -> int:
    if type(value) is not int:
        raise TypeError("expected int")
    return value
