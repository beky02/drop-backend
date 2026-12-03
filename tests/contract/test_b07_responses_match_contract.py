"""B07 vs the contracts beyond path drift (the B05/B06 approach).

- Every response of the two-admin command route (202, 200 and its replay, 401, 403, 404, 409 INVALID_STATE and
  NEEDS_APPROVAL, 422, 503 + Retry-After) and the admin list with pending approvals validate against the
  schema the contract declares for that status, with ms UTC times and listed codes.
- Every WS payload the engine and the commands write (`started`, `phase.soon`, `paused`, `resumed`, `closed`
  with and without a winner, `cancelled`, `postponed`) validates against `ws-events.schema.json` once the
  gateway adds `serverTime` (B08).
- The command request schema accepts and refuses the same bodies as the code, for every action.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import text

from app.modules.admin import router as admin_router
from app.modules.lifecycle.interface import close_due, run_action
from app.shared.db import create_engine, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import live_drop, make_bidders, post_bid
from tests._db import ADMIN_A, ADMIN_B, DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests.contract.test_b05_responses_match_contract import _request_schema, _validator, check

pytestmark = pytest.mark.slow
ACTION = "/admin/drops/{dropId}/{action}"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=10, max_overflow=0)
    api, lifespan = await start_api(
        engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_bid_interval_ms=1,
        rate_limit_bid_user_count=1000,
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


async def test_b07_command_bodies_match_contract(
    rig: ApiRig, contract: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: set[str] = set()
    c = rig.client
    drop = await live_drop(rig.engine)
    key = uuid.uuid4()
    for _ in range(2):  # 202 and its replay
        asked = await rig.command(drop, "pause", sub=ADMIN_A, key=key)
        check(contract, "POST", ACTION, asked, seen)
    approval = asked.json()["approvalId"]
    check(contract, "POST", ACTION, await rig.command(drop, "pause", approval_id=approval, sub=ADMIN_A), seen)
    rows = await c.get("/v1/admin/drops", headers=rig.admin_headers("OPS"))
    check(contract, "GET", "/admin/drops", rows, seen)  # a row with a pending approval
    assert any(r["pendingApprovals"] for r in rows.json())
    key = uuid.uuid4()
    for _ in range(2):  # 200 and its replay
        done = await rig.command(drop, "pause", approval_id=approval, sub=ADMIN_B, key=key)
        check(contract, "POST", ACTION, done, seen)
    check(contract, "POST", ACTION, await rig.command(drop, "pause", sub=ADMIN_A), seen)  # 409 INVALID_STATE
    check(contract, "POST", ACTION, await rig.command(uuid.uuid4(), "cancel", sub=ADMIN_A), seen)  # 404
    check(
        contract, "POST", ACTION, await rig.command(drop, "resume", sub=ADMIN_A, role="SUPPORT"), seen
    )  # 403
    check(
        contract,
        "POST",
        ACTION,
        await c.post(f"/v1/admin/drops/{drop}/resume", json={"reason": "go on"}),
        seen,
    )
    check(
        contract,
        "POST",
        ACTION,
        await rig.command(drop, "resume", approval_id=uuid.uuid4(), sub=ADMIN_B),
        seen,
    )  # 422: no such approval
    # 503: a lock wait that times out (the route's lifecycle lock timeout made short)
    other = await live_drop(rig.engine)
    asked_other = (await rig.command(other, "pause", sub=ADMIN_A)).json()["approvalId"]
    monkeypatch.setattr(admin_router, "LIFECYCLE_LOCK_TIMEOUT_MS", 200)
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": other})
        busy = await rig.command(other, "pause", approval_id=asked_other, sub=ADMIN_B)
        await holder.rollback()
    check(contract, "POST", ACTION, busy, seen)
    assert int(busy.headers["Retry-After"]) >= 1
    expected = {
        *(f"POST {ACTION} {n}" for n in (200, 202, 401, 403, 404, 409, 422, 503)),
        f"POST {ACTION} 409 INVALID_STATE",
        f"POST {ACTION} 409 NEEDS_APPROVAL",
        f"POST {ACTION} 422 VALIDATION",
        "GET /admin/drops 200",
    }
    assert expected <= seen, expected - seen


async def test_b07_command_request_schema_matches_code(rig: ApiRig, contract: dict[str, Any]) -> None:
    validator = _validator(contract, _request_schema(contract, "POST", ACTION))
    for action in ("pause", "resume", "cancel"):
        for body in (
            {"reason": "ready to go"},
            {"reason": "ready to go", "approvalId": "a-1"},
            {"reason": "ready to go", "approvalId": str(uuid.uuid4())},
            {"reason": "ready to go", "approvalId": uuid.uuid4().hex},
            {"reason": "ready to go", "approvalId": None},
            {"reason": "go"},
            {"reason": "ready to go", "extra": 1},
            {},
        ):
            drop = await live_drop(rig.engine)
            allowed = validator.is_valid(body)
            resp = await rig.client.post(
                f"/v1/admin/drops/{drop}/{action}", json=body, headers=rig.admin_headers(sub=ADMIN_A)
            )
            body_out = resp.json()
            # a body the model refuses; an unknown approval (type "approval") is a well-formed body
            refused = (
                resp.status_code == 422
                and body_out["code"] == "VALIDATION"
                and all(e["type"] != "approval" for e in body_out.get("errors", []))
            )
            assert allowed != refused, f"{action} {body!r}: contract allows={allowed}, got {resp.status_code}"


# ------------------------------------------------------------------ WS payloads
def _ws_check(ws_schema: dict[str, Any], payload: dict[str, Any], seen: set[str]) -> None:
    message = {**payload, "serverTime": "2026-11-21T10:00:00.000Z"}
    Draft202012Validator(ws_schema, format_checker=Draft202012Validator.FORMAT_CHECKER).validate(message)
    seen.add(payload["type"])


async def test_b07_ws_payloads_match_schema(rig: ApiRig, ws_schema: dict[str, Any]) -> None:
    seen: set[str] = set()
    # started → bid → closed (with a winner), paused, resumed, cancelled
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(
            conn,
            await insert_product(conn),
            start_in=timedelta(seconds=-1),
            entry_fee_santim=0,
            min_registrations=0,
        )
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    assert (await run_action(rig.engine, "start", drop)).detail == "STARTED"
    assert (await post_bid(rig.client, a, drop, 1)).status_code == 201
    await rig.two_admins(drop, "pause")
    await rig.two_admins(drop, "resume")
    assert (await post_bid(rig.client, b, drop, 1)).status_code == 201
    async with tx(rig.engine) as conn:  # end it now
        await conn.execute(
            text(
                "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :d"
            ),
            {"d": drop},
        )
    assert (await close_due(rig.engine, drop)).status == "AWARDED"
    # closed without a winner, phase.soon, cancelled, postponed
    quiet = await live_drop(rig.engine, deadline_in=timedelta(seconds=-1))
    assert (await close_due(rig.engine, quiet)).status == "NO_WINNER"
    soon = await live_drop(rig.engine, started_ago=timedelta(seconds=1170), deadline_in=timedelta(minutes=5))
    assert (await run_action(rig.engine, "phase_soon", soon)).result == "DONE"
    cancelled = await live_drop(rig.engine)
    await rig.two_admins(cancelled, "cancel")
    async with tx(rig.engine) as conn:  # B25a: `postponed` comes from an admin's postpone only (no gate)
        postponed, start = await insert_drop(conn, await insert_product(conn), start_in=timedelta(hours=2))
    await rig.two_admin_postpone(postponed, start + timedelta(days=1))
    async with rig.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT payload FROM outbox WHERE topic LIKE 'drop.%' ORDER BY id"),
        )
        payloads = [r.payload if isinstance(r.payload, dict) else json.loads(r.payload) for r in rows]
    for payload in payloads:
        _ws_check(ws_schema, payload, seen)
    winners = [p["winnerHandle"] for p in payloads if p["type"] == "closed"]
    assert b.handle in winners and None in winners
    assert {"started", "bid", "paused", "resumed", "closed", "phase.soon", "cancelled", "postponed"} <= seen
