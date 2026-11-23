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
- `POST /mock/v1/settlement` `{day}` → `{appId, day, rows}`: what was paid that Addis day.
- Query and settlement answers are signed with the mock telebirr key, 404 included.
- `POST /simulate/pay/{merchOrderId}?outcome=success|fail&deliver=true|false`. Marks the order PAID or
  FAILED and, unless `deliver=false` (a lost notify, for reconciliation tests), POSTs a signed notify to the
  order's `notifyUrl`. `MOCK_NOTIFY_URL` overrides that, e.g. `http://host.docker.internal:8000/...`.
- `POST /simulate/query-fault/{merchOrderId}?count=1`: the next `count` queries of that order answer 503,
  unsigned (B09b: telebirr failing one query). `POST /simulate/query-latency?ms=300`: every query answers
  that much later (B09b: telebirr's latency).
- `GET /healthz`.

State is in memory. It refuses to run unless `DROP_ENV` is dev or test. It never logs request bodies: they
hold auth codes and phone numbers.
"""

from __future__ import annotations

import asyncio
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


@dataclass
class MockState:
    telebirr_private_key: rsa.RSAPrivateKey | None = None
    merchant_public_key: rsa.RSAPublicKey | None = None
    orders: dict[str, _Order] = field(default_factory=dict)
    nonces: dict[str, int] = field(default_factory=dict)  # seen, with their timestamp
    notifies_sent: int = 0
    query_faults: dict[str, int] = field(default_factory=dict)  # merch order id → queries left to fail
    query_latency_s: float = 0.0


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
        if state.query_latency_s:
            await asyncio.sleep(state.query_latency_s)
        if state.query_faults.get(merch_id, 0) > 0:
            state.query_faults[merch_id] -= 1
            return _error(503, "SERVICE_UNAVAILABLE")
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
        ]
        report = {
            "responseType": "SETTLEMENT",
            "nonce": fields["nonce"],
            "appId": fields["appId"],
            "day": day,
            "rows": json.dumps(rows),
        }
        return signed_answer(200, report)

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

    @app.post("/simulate/query-fault/{merch_order_id}")
    async def simulate_query_fault(merch_order_id: str, count: int = 1) -> JSONResponse:
        state.query_faults[merch_order_id] = max(0, count)
        return JSONResponse({"merchOrderId": merch_order_id, "failing": state.query_faults[merch_order_id]})

    @app.post("/simulate/query-latency")
    async def simulate_query_latency(ms: int = 0) -> JSONResponse:
        state.query_latency_s = max(0, min(ms, 10_000)) / 1000
        return JSONResponse({"latencyMs": int(state.query_latency_s * 1000)})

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
