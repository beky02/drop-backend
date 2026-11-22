"""`MockTelebirr`: `TelebirrPort` against `tools/telebirr_mock_server.py` (TELEBIRR_MODE=mock, dev/test only).

Speaks the mock wire format (`docs/telebirr.md`): every request is a flat JSON object of strings signed with
our merchant key (`signing.sign_fields`); notifies are verified with the mock telebirr public key. Tests pass
an `httpx.ASGITransport` so no socket is opened.

Answers that move money (query, refund, settlement: B09 plan D8) count only if telebirr signed them **and**
they answer exactly what we asked (the response type, our request's nonce, merchant, order, refund, amount,
day). That includes a refusal, and a 404, which counts only as a signed ORDER_NOT_FOUND with no status.
Anything else raises: the outcome is then unknown, and the callers never credit or reverse on an exception.
Every request signs the operation it is for, so it can't be replayed as another (review X7).

Never logs or raises with request/response bodies: they carry auth codes, MSISDNs and names (rule 11).
"""

from __future__ import annotations

import asyncio
import secrets
import time
import uuid
from datetime import date
from typing import Any, Final, NoReturn, cast, get_args

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa

from app.adapters.telebirr.fields import failure_code, load_json, load_object, moment, order_id, reference
from app.adapters.telebirr.notify import verify_notify_body
from app.adapters.telebirr.signing import amount_to_santim, santim_to_amount, sign_fields, verify_fields
from app.shared.ports import (
    CreateOrderRequest,
    NotifyEvent,
    OrderPayload,
    OrderState,
    OrderStatus,
    RefundRequest,
    RefundResult,
    RefundState,
    SettlementKind,
    SettlementReport,
    SettlementRow,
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
SETTLEMENT_PATH: Final = "/mock/v1/settlement"
AUTH_OP: Final = "AUTH_TOKEN"  # the operations, and the response types of the signed answers
CREATE_ORDER: Final = "CREATE_ORDER"
ORDER_QUERY: Final = "ORDER_QUERY"
REFUND: Final = "REFUND"
SETTLEMENT: Final = "SETTLEMENT"
NOT_FOUND: Final = "ORDER_NOT_FOUND"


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
        self._timeout_s = timeout_s
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout_s, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post(
        self, path: str, operation: str, fields: dict[str, str]
    ) -> tuple[int, dict[str, Any], str]:
        """(status, body, the request's nonce)."""
        nonce = secrets.token_hex(16)
        body = sign_fields(
            self._private_key,
            {
                **fields,
                "operation": operation,
                "appId": self._app_id,
                "nonce": nonce,
                "timestamp": str(int(time.time())),
            },
        )
        try:
            async with asyncio.timeout(self._timeout_s):  # in total: httpx's timeout is per phase
                resp = await self._client.post(path, json=body)
        except (httpx.HTTPError, TimeoutError):
            raise TelebirrUnavailable("telebirr request failed") from None
        if resp.status_code >= 500 or resp.status_code == 429:
            raise TelebirrUnavailable("telebirr answered 5xx or throttled us")
        try:
            data = load_object(resp.content)
        except (ValueError, RecursionError):
            raise TelebirrError("telebirr answered no single JSON object") from None
        return resp.status_code, data, nonce

    async def exchange_auth_code(self, auth_code: str) -> TelebirrIdentity:
        status, data, _ = await self._post(AUTH_PATH, AUTH_OP, {"authCode": auth_code})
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
        status, data, _ = await self._post(
            ORDERS_PATH,
            CREATE_ORDER,
            {
                "merchOrderId": str(request.merch_order_id),
                "shortCode": self._short_code,
                "amount": santim_to_amount(request.amount_santim),
                "title": request.title,
                "notifyUrl": request.notify_url,
                "expiresAt": request.expires_at.isoformat(),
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

    def _signed_answer(
        self, data: dict[str, Any], response_type: str, nonce: str, asked: dict[str, str]
    ) -> dict[str, str]:
        """`data`, if telebirr signed it for this merchant as the answer to exactly this request."""
        expected = {"appId": self._app_id, "responseType": response_type, "nonce": nonce, **asked}
        if not all(type(k) is str and type(v) is str for k, v in data.items()):
            raise TelebirrError("telebirr answered an unexpected shape")
        if not verify_fields(self._public_key, data):
            raise TelebirrError("telebirr's answer is not signed")
        if any(data.get(k) != v for k, v in expected.items()):
            raise TelebirrError("telebirr answered about something else")
        return data

    async def query_order(self, merch_order_id: uuid.UUID) -> OrderStatus:
        asked = {"merchOrderId": str(merch_order_id)}
        status, data, nonce = await self._post(QUERY_PATH, ORDER_QUERY, dict(asked))
        if status not in (200, 404):
            raise TelebirrError("query order refused")
        fields = self._signed_answer(data, ORDER_QUERY, nonce, asked)
        if status == 404:
            _not_found(fields)
        try:
            state = fields["status"]
            if state not in get_args(OrderState):
                raise ValueError("status")
            return OrderStatus(
                merch_order_id=merch_order_id,
                state=cast(OrderState, state),
                amount_santim=amount_to_santim(fields["amount"]),
                trade_no=reference(fields.get("tradeNo")),
                paid_at=moment(fields.get("paidAt")),
                evidence=dict(fields),
            )
        except (KeyError, ValueError):
            raise TelebirrError("malformed query answer") from None

    async def refund(self, request: RefundRequest) -> RefundResult:
        asked = {
            "merchOrderId": str(request.merch_order_id),
            "refundRequestNo": str(request.refund_request_id),
        }
        amount = santim_to_amount(request.amount_santim)
        sent = {**asked, "amount": amount, "reason": request.reason, "notifyUrl": request.notify_url}
        status, data, nonce = await self._post(REFUNDS_PATH, REFUND, sent)
        if status == 404:
            _not_found(self._signed_answer(data, REFUND, nonce, asked))
        if status not in (200, 409):
            raise TelebirrError("refund refused")
        fields = self._signed_answer(data, REFUND, nonce, {**asked, "amount": amount})
        state = fields.get("status")
        if state not in get_args(RefundState) or (status == 409 and state != "FAILED"):
            raise TelebirrError("refund answer has no known state")
        try:
            refund_no = reference(fields.get("refundNo"))
        except ValueError:
            raise TelebirrError("malformed refund answer") from None
        return RefundResult(
            request.refund_request_id,
            cast(RefundState, state),
            refund_no,
            failure_code(fields.get("error")),
            evidence=dict(fields),
        )

    async def fetch_settlement(self, day: date) -> SettlementReport:
        asked = {"day": day.isoformat()}
        status, data, nonce = await self._post(SETTLEMENT_PATH, SETTLEMENT, dict(asked))
        if status != 200:
            raise TelebirrError("settlement report refused")
        fields = self._signed_answer(data, SETTLEMENT, nonce, asked)
        try:
            raw = load_json(fields["rows"])
            if not isinstance(raw, list):
                raise ValueError("rows")
            rows = tuple(_settlement_row(row) for row in raw)
        except (KeyError, TypeError, ValueError, RecursionError):
            raise TelebirrError("malformed settlement report") from None
        return SettlementReport(day, rows, evidence=dict(fields))

    def verify_notify(self, body: bytes) -> NotifyEvent:
        return verify_notify_body(body, self._public_key, self._app_id)


def _not_found(fields: dict[str, str]) -> NoReturn:
    if fields.get("error") != NOT_FOUND or "status" in fields:
        raise TelebirrError("a 404 that doesn't say not found")
    raise TelebirrOrderNotFound("no such order at telebirr", fields)


def _settlement_row(row: dict[str, Any]) -> SettlementRow:
    kind = row["kind"]
    if kind not in get_args(SettlementKind):
        raise ValueError("kind")
    return SettlementRow(
        kind=cast(SettlementKind, kind),
        subject_id=order_id(row["id"]),
        amount_santim=amount_to_santim(row["amount"]),
        trade_no=reference(row.get("tradeNo")),
    )


def _str(value: object) -> str:
    if type(value) is not str:
        raise TypeError("expected str")
    return value


def _int(value: object) -> int:
    if type(value) is not int:
        raise TypeError("expected int")
    return value
