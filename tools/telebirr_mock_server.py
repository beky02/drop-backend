"""Local fake telebirr (dev/test only). Run: `uvicorn tools.telebirr_mock_server:app --port 9090`.

Implements the **mock wire format** in `docs/telebirr.md` that `app.adapters.telebirr.mock.MockTelebirr`
speaks. Every request is a flat JSON object of strings, signed with our merchant key (checked here with
`MOCK_MERCHANT_PUBLIC_KEY_PATH`). Notifies are signed with the mock telebirr key
(`MOCK_TELEBIRR_PRIVATE_KEY_PATH`). Keys come from `make keys`.

A request also signs the `operation` it is for, a `timestamp` (at most 5 minutes off) and a `nonce` that is
used once. A signed answer names its `responseType` and echoes that nonce.

`/simulate/*` moves money in dev, so it needs the header `X-Drop-Dev: 1` and a local `Host` (a web page can
send neither).

- `POST /mock/v1/auth/token` `{authCode}`. Codes are `test-<msisdn>` with `msisdn` = `2519XXXXXXXX` or
  `2517XXXXXXXX`, optionally followed by `-minor` (DOB under 18) or `-nodob-l1` (no DOB, KYC level 1).
  The answer is `{openId, msisdn, name, kycLevel, dob}`: a stable open id, a test name and KYC level 2. Any
  other code → 401.
- `POST /mock/v1/orders` `{merchOrderId, shortCode, amount, title, notifyUrl, expiresAt}` →
  `{prepayId, bridgePayload}`. After `expiresAt` it takes no payment.
  The same merch order id again returns the same order (409 if the amount differs).
- `POST /mock/v1/orders/query` `{merchOrderId}` → `{appId, merchOrderId, status, amount, tradeNo?, paidAt?}`
  or 404.
- `POST /mock/v1/refunds` `{merchOrderId, refundRequestNo, amount, reason, notifyUrl}` → `{appId,
  merchOrderId, refundRequestNo, amount, status, refundNo?, error?}`: 200 SUCCEEDED or PENDING,
  or 409 FAILED with `error` (NOT_PAID, EXCEEDS_REFUNDABLE, …). A repeated `refundRequestNo`
  returns where that refund stands.
- `POST /mock/v1/settlement` `{day}` → `{appId, day, rows}`: what was paid and refunded that Addis day.
- Query, refund and settlement answers are signed with the mock telebirr key, 404 and 409 included.
- `POST /simulate/pay/{merchOrderId}?outcome=success|fail&deliver=true|false`. Marks the order PAID or
  FAILED and, unless `deliver=false` (a lost notify, for reconciliation tests), POSTs a signed notify to the
  order's `notifyUrl`. `MOCK_NOTIFY_URL` overrides that, e.g. `http://host.docker.internal:8000/...`.
- `POST /simulate/refunds?mode=…&code=…`: how refunds behave from now on. `success` (default), `fail` (409
  with `code`), `window` (409 REFUND_WINDOW_EXPIRED), `pending` (processing until simulated below),
  `unavailable` (503, nothing done), `lost` (done, but the answer is a 503).
- `POST /simulate/refund/{refundRequestNo}?outcome=success|fail&code=…&deliver=true|false`: finishes a
  processing refund and sends its signed REFUND notify.
- `GET /healthz`.

State is in memory. It refuses to run unless `DROP_ENV` is dev or test. It never logs request bodies: they
hold auth codes and phone numbers.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.adapters.telebirr.signing import (
    amount_to_santim,
    load_private_key,
    load_public_key,
    santim_to_amount,
    sign_fields,
    verify_fields,
)

ALLOWED_ENVS: Final = frozenset({"dev", "test"})
KEYS_DIR: Final = Path(__file__).resolve().parent / "keys"
_CODE: Final = re.compile(r"test-(251[79][0-9]{8})(-minor|-nodob-l1)?")
_TEST_NAMES: Final = (
    "Abebe Kebede",
    "Selam Tesfaye",
    "Hana Girma",
    "Dawit Bekele",
    "Meron Alemu",
    "Yonas Tadesse",
    "Liya Haile",
    "Samuel Wolde",
)
ADULT_DOB: Final = "1994-05-17"
MINOR_DOB: Final = "2012-06-01"
MAX_REQUEST_AGE_S: Final = 300
DEV_HEADER: Final = "x-drop-dev"
DEV_HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1", "telebirr", "telebirr-mock"})
REFUND_MODES: Final = frozenset({"success", "fail", "window", "pending", "unavailable", "lost"})
WINDOW_EXPIRED: Final = "REFUND_WINDOW_EXPIRED"
_ADDIS_OFFSET: Final = timedelta(hours=3)


@dataclass
class _Order:
    merch_order_id: str
    app_id: str
    amount_santim: int
    notify_url: str
    expires_at: datetime | None = None
    status: str = "PENDING"
    trade_no: str | None = None
    paid_at: str | None = None
    refunded_santim: int = 0


@dataclass
class _Refund:
    request_no: str
    order: _Order
    amount_santim: int
    notify_url: str
    refund_no: str
    status: str
    at: str
    error: str | None = None


@dataclass
class MockState:
    telebirr_private_key: rsa.RSAPrivateKey | None = None
    merchant_public_key: rsa.RSAPublicKey | None = None
    orders: dict[str, _Order] = field(default_factory=dict)
    refunds: dict[str, _Refund] = field(default_factory=dict)
    nonces: dict[str, int] = field(default_factory=dict)  # seen, with their timestamp
    refund_mode: str = "success"
    refund_code: str = "NOT_PAID"
    notifies_sent: int = 0


def identity_for(auth_code: str) -> dict[str, Any] | None:
    """The fake telebirr user behind a `test-…` auth code (None for anything else)."""
    m = _CODE.fullmatch(auth_code)
    if m is None:
        return None
    msisdn, modifier = m.group(1), m.group(2)
    digest = hashlib.sha256(f"drop-mock|{msisdn}".encode()).hexdigest()
    return {
        "openId": f"mock-{digest[:24]}",
        "msisdn": msisdn,
        "name": _TEST_NAMES[int(digest[:8], 16) % len(_TEST_NAMES)],
        "kycLevel": 1 if modifier == "-nodob-l1" else 2,
        "dob": None if modifier == "-nodob-l1" else (MINOR_DOB if modifier == "-minor" else ADULT_DOB),
    }


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def _addis_day(iso: str) -> str:
    return (datetime.fromisoformat(iso).astimezone(UTC) + _ADDIS_OFFSET).date().isoformat()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def create_mock_app(
    *,
    telebirr_private_key: rsa.RSAPrivateKey | None = None,
    merchant_public_key: rsa.RSAPublicKey | None = None,
    notify_client: httpx.AsyncClient | None = None,
    notify_url_override: str | None = None,
    env: str | None = None,
) -> FastAPI:
    """The mock as an ASGI app. Keys default to `tools/keys/` (loaded at startup) when not passed."""
    drop_env = env if env is not None else os.environ.get("DROP_ENV", "")
    if drop_env not in ALLOWED_ENVS:
        raise RuntimeError(f"telebirr mock refuses to run with DROP_ENV={drop_env!r} (allowed: dev, test)")
    state = MockState(telebirr_private_key, merchant_public_key)
    override = notify_url_override if notify_url_override is not None else os.environ.get("MOCK_NOTIFY_URL")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if state.telebirr_private_key is None:
            path = os.environ.get(
                "MOCK_TELEBIRR_PRIVATE_KEY_PATH", str(KEYS_DIR / "telebirr_mock_private.pem")
            )
            state.telebirr_private_key = load_private_key(Path(path))
        if state.merchant_public_key is None:
            path = os.environ.get("MOCK_MERCHANT_PUBLIC_KEY_PATH", str(KEYS_DIR / "merchant_dev_public.pem"))
            state.merchant_public_key = load_public_key(Path(path))
        yield

    app = FastAPI(title="telebirr mock (dev only)", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.mock = state

    @app.middleware("http")
    async def dev_switches(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if request.url.path.startswith("/simulate") and (
            request.headers.get(DEV_HEADER) != "1" or request.url.hostname not in DEV_HOSTS
        ):
            return _error(403, "DEV_ONLY")
        return await call_next(request)

    def first_use(fields: Mapping[str, str]) -> bool:
        nonce, sent = fields.get("nonce", ""), fields.get("timestamp", "")
        now = int(time.time())
        if not nonce or nonce in state.nonces or not (sent.isascii() and sent.isdigit()):
            return False
        if abs(now - int(sent)) > MAX_REQUEST_AGE_S:
            return False
        for old in [n for n, at in state.nonces.items() if at < now - MAX_REQUEST_AGE_S]:
            del state.nonces[old]  # too old to pass again anyway
        state.nonces[nonce] = int(sent)
        return True

    async def signed_fields(request: Request, operation: str) -> dict[str, str] | None:
        try:
            body = await request.json()
        except ValueError:
            return None
        if state.merchant_public_key is None or not isinstance(body, dict):
            return None
        if not verify_fields(state.merchant_public_key, body) or not isinstance(body.get("appId"), str):
            return None
        fields = {str(k): str(v) for k, v in body.items()}
        return fields if fields.get("operation") == operation and first_use(fields) else None

    def signed_answer(status: int, fields: Mapping[str, str]) -> JSONResponse:
        if state.telebirr_private_key is None:  # pragma: no cover - set at startup or by the caller
            raise RuntimeError("mock telebirr key not loaded")
        return JSONResponse(sign_fields(state.telebirr_private_key, fields), status_code=status)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "telebirr-mock"}

    @app.post("/mock/v1/auth/token")
    async def auth_token(request: Request) -> JSONResponse:
        fields = await signed_fields(request, "AUTH_TOKEN")
        if fields is None:
            return _error(400, "BAD_SIGNATURE")
        identity = identity_for(fields.get("authCode", ""))
        if identity is None:
            return _error(401, "INVALID_AUTH_CODE")
        return JSONResponse(identity)

    @app.post("/mock/v1/orders")
    async def create_order(request: Request) -> JSONResponse:
        fields = await signed_fields(request, "CREATE_ORDER")
        if fields is None:
            return _error(400, "BAD_SIGNATURE")
        try:
            order_id = str(uuid.UUID(fields["merchOrderId"]))
            amount = amount_to_santim(fields["amount"])
            notify_url = fields["notifyUrl"]
            expires_at = datetime.fromisoformat(fields["expiresAt"]) if "expiresAt" in fields else None
            if expires_at is not None and expires_at.utcoffset() is None:
                raise ValueError("expiresAt")
        except (KeyError, ValueError):
            return _error(400, "BAD_REQUEST")
        existing = state.orders.get(order_id)
        if existing is not None and existing.amount_santim != amount:
            return _error(409, "ORDER_EXISTS")
        order = existing or _Order(order_id, fields["appId"], amount, notify_url, expires_at)
        state.orders[order_id] = order
        prepay_id = f"prepay-{hashlib.sha256(order_id.encode()).hexdigest()[:20]}"
        return JSONResponse(
            {
                "prepayId": prepay_id,
                "bridgePayload": {
                    "appId": order.app_id,
                    "merchOrderId": order_id,
                    "prepayId": prepay_id,
                    "amount": santim_to_amount(amount),
                    "payUrl": f"/simulate/pay/{order_id}",
                },
            }
        )

    @app.post("/mock/v1/orders/query")
    async def query_order(request: Request) -> JSONResponse:
        fields = await signed_fields(request, "ORDER_QUERY")
        if fields is None:
            return _error(400, "BAD_SIGNATURE")
        merch_id = fields.get("merchOrderId", "")
        order = state.orders.get(merch_id)
        answer = {
            "responseType": "ORDER_QUERY",
            "nonce": fields["nonce"],
            "appId": fields["appId"],
            "merchOrderId": merch_id,
        }
        if order is None:
            return signed_answer(404, {**answer, "error": "ORDER_NOT_FOUND"})
        answer |= {"status": order.status, "amount": santim_to_amount(order.amount_santim)}
        if order.trade_no:
            answer["tradeNo"] = order.trade_no
        if order.paid_at:
            answer["paidAt"] = order.paid_at
        return signed_answer(200, answer)

    @app.post("/mock/v1/refunds")
    async def refund(request: Request) -> JSONResponse:
        fields = await signed_fields(request, "REFUND")
        if fields is None:
            return _error(400, "BAD_SIGNATURE")
        answer = {k: fields.get(k, "") for k in ("appId", "merchOrderId", "refundRequestNo", "amount")}
        answer |= {"responseType": "REFUND", "nonce": fields["nonce"]}
        order = state.orders.get(answer["merchOrderId"])
        if order is None:
            return signed_answer(404, {**answer, "error": "ORDER_NOT_FOUND"})
        try:
            amount = amount_to_santim(answer["amount"])
        except ValueError:
            return _error(400, "BAD_REQUEST")

        def refused(code: str) -> JSONResponse:
            return signed_answer(409, {**answer, "status": "FAILED", "error": code})

        if state.refund_mode == "unavailable":
            return _error(503, "UNAVAILABLE")
        known = state.refunds.get(answer["refundRequestNo"])
        if known is None:
            if state.refund_mode == "fail":
                return refused(state.refund_code)
            if state.refund_mode == "window":
                return refused(WINDOW_EXPIRED)
            if order.status != "PAID":
                return refused("NOT_PAID")
            if amount <= 0 or order.refunded_santim + amount > order.amount_santim:
                return refused("EXCEEDS_REFUNDABLE")
            order.refunded_santim += amount
            known = _Refund(
                request_no=answer["refundRequestNo"],
                order=order,
                amount_santim=amount,
                notify_url=fields.get("notifyUrl", ""),
                refund_no=f"RF{secrets.token_hex(8).upper()}",
                status="PENDING" if state.refund_mode == "pending" else "SUCCEEDED",
                at=_now_iso(),
            )
            state.refunds[known.request_no] = known
        elif known.amount_santim != amount or known.order is not order:
            return refused("IDEMPOTENCY_CONFLICT")
        if state.refund_mode == "lost":
            return _error(503, "UNAVAILABLE")
        if known.status == "FAILED":
            return refused(known.error or "REFUND_FAILED")
        return signed_answer(200, {**answer, "status": known.status, "refundNo": known.refund_no})

    @app.post("/mock/v1/settlement")
    async def settlement(request: Request) -> JSONResponse:
        fields = await signed_fields(request, "SETTLEMENT")
        if fields is None:
            return _error(400, "BAD_SIGNATURE")
        day = fields.get("day", "")
        rows = [
            {
                "kind": "PAYMENT",
                "id": o.merch_order_id,
                "amount": santim_to_amount(o.amount_santim),
                "tradeNo": o.trade_no,
            }
            for o in state.orders.values()
            if o.status == "PAID" and o.paid_at and _addis_day(o.paid_at) == day
        ] + [
            {
                "kind": "REFUND",
                "id": r.request_no,
                "amount": santim_to_amount(r.amount_santim),
                "tradeNo": r.refund_no,
            }
            for r in state.refunds.values()
            if r.status == "SUCCEEDED" and _addis_day(r.at) == day
        ]
        report = {
            "responseType": "SETTLEMENT",
            "nonce": fields["nonce"],
            "appId": fields["appId"],
            "day": day,
            "rows": json.dumps(rows),
        }
        return signed_answer(200, report)

    @app.post("/simulate/refunds")
    async def simulate_refunds(mode: str, code: str = "NOT_PAID") -> JSONResponse:
        if mode not in REFUND_MODES:
            return _error(400, "BAD_MODE")
        state.refund_mode, state.refund_code = mode, code
        return JSONResponse({"mode": mode, "code": code})

    @app.post("/simulate/refund/{request_no}")
    async def simulate_refund(
        request_no: str, outcome: str = "success", code: str = "REFUND_FAILED", deliver: bool = True
    ) -> JSONResponse:
        known = state.refunds.get(request_no)
        if known is None:
            return _error(404, "REFUND_NOT_FOUND")
        if outcome not in ("success", "fail"):
            return _error(400, "BAD_OUTCOME")
        if known.status == "PENDING":
            known.at = _now_iso()
            if outcome == "success":
                known.status = "SUCCEEDED"
            else:
                known.status, known.error = "FAILED", code
                known.order.refunded_santim -= known.amount_santim
        delivered: dict[str, Any] = {"delivered": False, "httpStatus": None}
        if deliver:
            # MOCK_NOTIFY_URL points at the payment webhook; the refund one is next to it
            url = override.replace("/payment", "/refund") if override else known.notify_url
            delivered = await _deliver_notify(refund_notify_fields(known), url, notify_client, state)
        return JSONResponse({"refundRequestNo": request_no, "status": known.status, "notify": delivered})

    @app.post("/simulate/pay/{merch_order_id}")
    async def simulate_pay(
        merch_order_id: str, outcome: str = "success", deliver: bool = True
    ) -> JSONResponse:
        order = state.orders.get(merch_order_id)
        if order is None:
            return _error(404, "ORDER_NOT_FOUND")
        if outcome not in ("success", "fail"):
            return _error(400, "BAD_OUTCOME")
        if order.status == "PENDING":
            if outcome == "success" and order.expires_at and datetime.now(UTC) > order.expires_at:
                return _error(409, "ORDER_EXPIRED")
            if outcome == "success":
                order.status, order.trade_no = "PAID", f"MOCK{secrets.token_hex(8).upper()}"
                order.paid_at = datetime.now(UTC).isoformat(timespec="milliseconds")
            else:
                order.status = "FAILED"
        delivered: dict[str, Any] = {"delivered": False, "httpStatus": None}
        if deliver:
            url = override or order.notify_url
            delivered = await _deliver_notify(notify_fields(order), url, notify_client, state)
        return JSONResponse(
            {"merchOrderId": order.merch_order_id, "status": order.status, "notify": delivered}
        )

    return app


def notify_fields(order: _Order) -> dict[str, str]:
    fields: dict[str, str] = {
        "notifyType": "PAYMENT",
        "appId": order.app_id,
        "merchOrderId": order.merch_order_id,
        "status": order.status,
        "amount": santim_to_amount(order.amount_santim),
        "notifyTime": datetime.now(UTC).isoformat(timespec="milliseconds"),
    }
    if order.trade_no:
        fields["tradeNo"] = order.trade_no
    return fields


def refund_notify_fields(refund: _Refund) -> dict[str, str]:
    fields = {
        "notifyType": "REFUND",
        "appId": refund.order.app_id,
        "merchOrderId": refund.order.merch_order_id,
        "refundRequestNo": refund.request_no,
        "status": refund.status,
        "amount": santim_to_amount(refund.amount_santim),
        "notifyTime": _now_iso(),
        "refundNo": refund.refund_no,
    }
    if refund.error:
        fields["failureCode"] = refund.error
    return fields


async def _deliver_notify(
    fields: Mapping[str, str], url: str, client: httpx.AsyncClient | None, state: MockState
) -> dict[str, Any]:
    if state.telebirr_private_key is None:  # pragma: no cover - set at startup or by the caller
        raise RuntimeError("mock telebirr key not loaded")
    body: Mapping[str, str] = sign_fields(state.telebirr_private_key, fields)
    owned = client is None
    http = client or httpx.AsyncClient(timeout=5.0)
    try:
        resp = await http.post(url, json=dict(body))
        state.notifies_sent += 1
        return {"delivered": resp.status_code == 200, "httpStatus": resp.status_code}
    except httpx.HTTPError:
        return {"delivered": False, "httpStatus": None}
    finally:
        if owned:
            await http.aclose()


# Importing this module outside dev/test raises (create_mock_app checks DROP_ENV); keys load at startup.
app = create_mock_app()
