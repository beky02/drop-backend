"""B09 vs the contract beyond path drift (the B05–B07 approach): every answer of the wallet and webhook routes
validates against what `openapi.yaml` 0.7.0 declares for its status, and the request schemas accept and refuse
the same bodies as the code.

Stricter than the shared check (review X15): a success has no field the contract doesn't declare, every
date-time of these schemas has milliseconds and a Z, and a declared Retry-After is there."""

from __future__ import annotations

import copy
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.modules.topups.schemas import ReturnIn, TopupIn
from app.shared.db import db_now_ms, tx
from app.shared.ratelimit import InFlightCap
from tests._bidders import live_drop, register
from tests._db import DbUrls, set_test_flags
from tests._drops import DEFAULT_PHASES
from tests._keys import KeySet
from tests._payments import REFUND_HOOK, PayRig, pay_rig
from tests.contract.test_b04_responses_match_contract import _operation, _response_schema
from tests.contract.test_b05_responses_match_contract import MS_UTC, _validator, check

pytestmark = pytest.mark.slow

TOPUPS, TOPUP = "/wallet/topups", "/wallet/topups/{orderId}"
RETURNS, RETURN = "/wallet/returns", "/wallet/returns/{returnId}"
WALLET, LEDGER = "/wallet", "/wallet/ledger"
PAYMENT, REFUND = "/webhooks/telebirr/payment", "/webhooks/telebirr/refund"


DATES = {"createdAt", "payableUntil"}


def _closed(node: Any) -> Any:
    """The contract with no undeclared field allowed (only for success bodies: problems carry extensions)."""
    if isinstance(node, dict):
        out = {key: _closed(value) for key, value in node.items()}
        if isinstance(node.get("properties"), dict) and "additionalProperties" not in node:
            out["additionalProperties"] = False
        return out
    return [_closed(item) for item in node] if isinstance(node, list) else node


def _dates(body: Any) -> None:
    if isinstance(body, dict):
        for key, value in body.items():
            if key in DATES:
                assert isinstance(value, str) and MS_UTC.fullmatch(value), (key, value)
            _dates(value)
    elif isinstance(body, list):
        for item in body:
            _dates(item)


def strictly(contract: dict[str, Any], method: str, path: str, resp: httpx.Response, seen: set[str]) -> None:
    check(contract, method, path, resp, seen)
    declared = _operation(contract, method, path)["responses"][str(resp.status_code)]
    if "$ref" in declared:
        declared = contract["components"]["responses"][declared["$ref"].rsplit("/", 1)[-1]]
    if "Retry-After" in declared.get("headers", {}):
        assert int(resp.headers["retry-after"]) >= 1, (method, path, resp.status_code)
    if resp.status_code < 400 and resp.content:
        closed = _closed(copy.deepcopy(contract))
        schema = _response_schema(closed, method, path, resp.status_code)
        assert schema is not None
        _validator(closed, schema).validate(resp.json())
        _dates(resp.json())


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[PayRig]:
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_ip_count=2) as pay:
        yield pay


class _Down(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)


async def test_b09_bodies_match_contract(rig: PayRig, contract: dict[str, Any]) -> None:
    seen: set[str] = set()
    c, api = rig.api.client, rig.api

    def saw(method: str, path: str, resp: httpx.Response) -> httpx.Response:
        strictly(contract, method, path, resp, seen)
        return resp

    session, user = await rig.user()
    unconsented = await api.login("251911000901")
    key = uuid.uuid4()
    created = saw("POST", TOPUPS, await rig.topup(session, 5000, key))
    saw("POST", TOPUPS, await rig.topup(session, 5000, key))  # replay
    order = uuid.UUID(created.json()["id"])
    saw("GET", TOPUP, await rig.poll(session, order))  # PENDING
    saw("POST", PAYMENT, await rig.pay(order))
    saw("GET", TOPUP, await rig.poll(session, order))  # PAID, credited
    saw("GET", TOPUP, await rig.poll(session, uuid.uuid4()))
    saw("GET", TOPUP, await rig.poll(session, "nope"))
    saw("GET", TOPUP, await c.get(f"/v1/wallet/topups/{order}"))

    big = await rig.order(session, 50_000)
    await rig.fund(user, 60_000)
    await rig.pay(big)
    saw("GET", TOPUP, await rig.poll(session, big))  # PAID, notCreditedReason
    saw("POST", TOPUPS, await rig.topup(session, 100_000))  # BALANCE_CAP
    saw("POST", TOPUPS, await rig.topup(session, 1))
    saw("POST", TOPUPS, await c.post("/v1/wallet/topups", json={"amountSantim": 500}))
    consent = {"json": {"amountSantim": 500}, "headers": api.write_headers(unconsented)}
    saw("POST", TOPUPS, await c.post("/v1/wallet/topups", **consent))  # type: ignore[arg-type]
    client = api.telebirr.adapter._client
    working = client._transport
    client._transport = _Down()
    saw("POST", TOPUPS, await rig.topup(session, 500))  # 502
    client._transport = working
    await set_test_flags(rig.urls, TOPUP_ENABLED=False)
    saw("POST", TOPUPS, await rig.topup(session, 500))  # FLAG_OFF
    await set_test_flags(rig.urls, TOPUP_ENABLED=True)
    late, late_user = await rig.user(1)
    drop = await live_drop(
        rig.engine, phases=DEFAULT_PHASES, started_ago=timedelta(minutes=46), deadline_in=timedelta(minutes=5)
    )
    async with tx(rig.engine) as conn:
        await register(conn, drop, late_user, 0, await db_now_ms(conn))
    saw("POST", TOPUPS, await rig.topup(late, 500))  # TOPUP_CLOSED_FINAL_PHASE
    for n, column in ((2, "break_until"), (3, "excluded_until")):
        resting, resting_user = await rig.user(n)
        await rig.restrict(resting_user, column)
        saw("POST", TOPUPS, await rig.topup(resting, 500))  # ON_BREAK, EXCLUDED

    return_key = uuid.uuid4()
    accepted = saw("POST", RETURNS, await rig.give_back(session, 3000, return_key))
    saw("POST", RETURNS, await rig.give_back(session, 3000, return_key))  # replay
    saw("POST", RETURNS, await rig.give_back(session, 150_000))  # INSUFFICIENT_FUNDS
    saw("POST", RETURNS, await rig.give_back(session, 20_000))  # INSUFFICIENT_REFUNDABLE
    saw("POST", RETURNS, await rig.give_back(session, 1))
    saw("POST", RETURNS, await c.post("/v1/wallet/returns", json={"amountSantim": 500}))
    saw("POST", RETURNS, await c.post("/v1/wallet/returns", **consent))  # type: ignore[arg-type]
    return_id = accepted.json()["returnId"]
    bearer = api.bearer(session)
    saw("GET", RETURN, await c.get(f"/v1/wallet/returns/{return_id}", headers=bearer))
    await rig.send_refunds()
    saw("GET", RETURN, await c.get(f"/v1/wallet/returns/{return_id}", headers=bearer))  # DONE
    saw("GET", RETURN, await c.get(f"/v1/wallet/returns/{uuid.uuid4()}", headers=bearer))
    saw("GET", RETURN, await c.get("/v1/wallet/returns/nope", headers=bearer))
    saw("GET", RETURN, await c.get(f"/v1/wallet/returns/{return_id}"))

    saw("GET", WALLET, await c.get("/v1/wallet", headers=bearer))
    saw("GET", WALLET, await c.get("/v1/wallet"))
    saw("GET", LEDGER, await c.get("/v1/wallet/ledger", headers=bearer))
    saw("GET", LEDGER, await c.get("/v1/wallet/ledger", headers=bearer, params={"cursor": "x"}))
    saw("GET", LEDGER, await c.get("/v1/wallet/ledger"))

    (refund, *_) = [r for r in await rig.refunds() if r.kind == "RETURN"]
    saw("POST", REFUND, await rig.hook(rig.signed(await rig.refund_fields(refund)), REFUND_HOOK))
    saw("POST", PAYMENT, await rig.hook(b"forged"))  # 400
    saw("POST", REFUND, await rig.hook(b"forged", REFUND_HOOK))  # 400
    saw("POST", PAYMENT, await rig.hook(b"forged"))  # 429
    saw("POST", REFUND, await rig.hook(b"forged", REFUND_HOOK))  # 429

    waiting_session, waiting_user = await rig.user(9)
    waiting = await rig.order(waiting_session, 500)
    body = await rig.pay_notify(waiting)
    await rig.fund(waiting_user, 100)
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": waiting_user})
        saw("POST", RETURNS, await rig.give_back(waiting_session, 100))  # 503
        saw("POST", PAYMENT, await rig.hook(body))  # 503
        await holder.rollback()

    async with rig.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": user})
    saw("POST", TOPUPS, await rig.topup(session, 500))
    saw("GET", TOPUP, await rig.poll(session, order))
    saw("POST", RETURNS, await rig.give_back(session, 500))
    saw("GET", RETURN, await c.get(f"/v1/wallet/returns/{return_id}", headers=bearer))
    saw("GET", WALLET, await c.get("/v1/wallet", headers=bearer))
    saw("GET", LEDGER, await c.get("/v1/wallet/ledger", headers=bearer))

    expected = {
        *(f"POST {TOPUPS} {n}" for n in (201, 401, 403, 409, 422, 502)),
        *(
            f"POST {TOPUPS} 409 {code}"
            for code in ("FLAG_OFF", "BALANCE_CAP", "TOPUP_CLOSED_FINAL_PHASE", "ON_BREAK", "EXCLUDED")
        ),
        *(f"GET {TOPUP} {n}" for n in (200, 401, 403, 404, 422)),
        *(f"POST {RETURNS} {n}" for n in (202, 401, 403, 409, 422, 503)),
        f"POST {RETURNS} 409 INSUFFICIENT_FUNDS",
        f"POST {RETURNS} 409 INSUFFICIENT_REFUNDABLE",
        *(f"GET {RETURN} {n}" for n in (200, 401, 403, 404, 422)),
        *(f"GET {WALLET} {n}" for n in (200, 401, 403)),
        *(f"GET {LEDGER} {n}" for n in (200, 401, 403, 422)),
        *(f"POST {PAYMENT} {n}" for n in (200, 400, 429, 503)),
        *(f"POST {REFUND} {n}" for n in (200, 400, 429)),
    }
    assert expected <= seen, sorted(expected - seen)


async def test_b09_failed_busy_and_limited_match_contract(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, contract: dict[str, Any]
) -> None:
    seen: set[str] = set()
    async with pay_rig(
        clean_db,
        telebirr_keys,
        redis_url,
        topup_new_orders_window_max=3,  # failed, credited, and the one the 503 left
        rate_limit_returns_count=2,
    ) as rig:
        session, user = await rig.user()
        bearer = rig.api.bearer(session)
        failed = await rig.order(session, 1000)
        await rig.pay(failed, "fail")
        expired = await rig.order(session, 1000)
        await rig.age_order(expired, 25 * 3600)
        await rig.reconcile()
        for order, status in ((failed, "FAILED"), (expired, "EXPIRED")):
            polled = await rig.poll(session, order)
            strictly(contract, "GET", TOPUP, polled, seen)
            assert polled.json()["status"] == status

        await rig.credited(session, 5000)
        accepted = await rig.give_back(session, 5000)
        strictly(contract, "POST", RETURNS, accepted, seen)
        (refund,) = await rig.refunds()
        await rig.simulate("/simulate/refunds?mode=pending")
        await rig.send_refunds()
        notify = rig.signed(await rig.refund_fields(refund, "FAILED", failureCode="NOT_PAID"))
        async with rig.engine.connect() as holder:
            await holder.begin()
            await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
            strictly(contract, "POST", REFUND, await rig.hook(notify, REFUND_HOOK), seen)  # 503
            await holder.rollback()
        strictly(contract, "POST", REFUND, await rig.hook(notify, REFUND_HOOK), seen)
        url = f"/v1/wallet/returns/{accepted.json()['returnId']}"
        followed = await rig.api.client.get(url, headers=bearer)
        strictly(contract, "GET", RETURN, followed, seen)
        assert (followed.json()["status"], followed.json()["reversedSantim"]) == ("FAILED", 5000)
        ledger = await rig.api.client.get("/v1/wallet/ledger", headers=bearer)
        strictly(contract, "GET", LEDGER, ledger, seen)  # createdAt of real entries

        app = rig.api.client._transport.app  # type: ignore[attr-defined]
        full = InFlightCap(1)
        app.state.topup_in_flight = full
        async with full.slot():
            strictly(contract, "POST", TOPUPS, await rig.topup(session, 1000), seen)  # 503
        strictly(contract, "POST", TOPUPS, await rig.topup(session, 1000), seen)  # 429: too many new orders
        for _ in range(2):
            limited = await rig.give_back(session, 100)
        strictly(contract, "POST", RETURNS, limited, seen)  # 429

    expected = {
        f"GET {TOPUP} 200",
        f"GET {RETURN} 200",
        f"GET {LEDGER} 200",
        f"POST {REFUND} 503",
        f"POST {REFUND} 200",
        f"POST {TOPUPS} 503",
        f"POST {TOPUPS} 429 RATE_LIMITED",
        f"POST {RETURNS} 429 RATE_LIMITED",
    }
    assert expected <= seen, sorted(expected - seen)


BODIES: list[Any] = [
    {"amountSantim": 100},
    {"amountSantim": 99},
    {"amountSantim": 1},
    {"amountSantim": 0},
    {"amountSantim": 100_000},
    {"amountSantim": 100_001},
    {"amountSantim": 200_000},
    {"amountSantim": 200_001},
    {"amountSantim": "5000"},
    {"amountSantim": 5000.5},
    {"amountSantim": True},
    {"amountSantim": None},
    {"amountSantim": 5000, "currency": "ETB"},
    {"amount_santim": 5000},
    {},
    [],
]


@pytest.mark.parametrize(("path", "model"), [(TOPUPS, TopupIn), (RETURNS, ReturnIn)])
@pytest.mark.parametrize("body", BODIES, ids=repr)
def test_request_bodies_match_contract(
    contract: dict[str, Any], path: str, model: type[TopupIn] | type[ReturnIn], body: Any
) -> None:
    schema = contract["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"]
    allowed = _validator(contract, schema).is_valid(body)
    try:
        model.model_validate(body)
        accepted = True
    except ValueError:
        accepted = False
    assert accepted is allowed
