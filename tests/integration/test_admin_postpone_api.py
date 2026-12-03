"""B25: the two-admin postpone, `POST /v1/admin/drops/{dropId}/postpone` (plan §5; ADR-013's amendment,
ADR-020 §5). Admin A requests a new start (202 `AdminApproval`, `action postpone`, `startAt`), admin B
approves it with the same start (200 `AdminDropRow`): the drop stays SCHEDULED at the new start with
`postponedFromStartAt`, no money moves, every ACTIVE registrant gets DROP_POSTPONED (inbox) and an SMS by
their switches, the drop's topic gets `postponed` with the new start, and the audit log names both admins.

No clock read against a deadline (B13a): every start is hours away, a start that has passed is set in SQL.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.core.hashchain import h0, iso_ms
from app.core.notices import render
from app.modules.drops.interface import lock_for_lifecycle
from app.modules.invariants.interface import check_all
from app.modules.lifecycle.interface import run_action, start_drop
from app.modules.lifecycle.service import _genesis
from app.shared.db import create_engine, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, snapshot_counts
from tests._db import ADMIN_A, ADMIN_B, DbUrls, set_test_flags
from tests._drops import legacy_gate_postpone, move_status
from tests._keys import KeySet
from tests.contract.test_b05_responses_match_contract import check as check_seen
from tools.admin_token import DEV_ADMIN_ID

pytestmark = pytest.mark.slow

OP = "/admin/drops/{dropId}/postpone"
ADMIN_C = uuid.UUID("0190c5a0-0000-7000-8000-00000000000c")
DAY = timedelta(days=1)


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=10, max_overflow=0)
    api, lifespan = await start_api(engine, telebirr_keys, clean_db, redis_url)
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


async def _row(engine: AsyncEngine, drop: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT * FROM drops WHERE id = :d"), {"d": drop})).one()


async def _approval(engine: AsyncEngine, approval_id: str) -> Any:
    async with engine.connect() as conn:
        return (
            await conn.execute(text("SELECT * FROM admin_approvals WHERE id = :id"), {"id": approval_id})
        ).one()


async def _payloads(engine: AsyncEngine, topic: str) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": topic}
        )
        return [r.payload if isinstance(r.payload, dict) else json.loads(r.payload) for r in rows]


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


async def _rows(engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with engine.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


async def _set(engine: AsyncEngine, sql: str, **params: Any) -> None:
    async with tx(engine) as conn:
        await conn.execute(text(sql), params)


def check(contract: dict[str, Any], method: str, path: str, resp: Any) -> None:
    """The response against the contract (B05's checker: inline and `$ref` schemas alike)."""
    check_seen(contract, method, path, resp, set())


def _problem(resp: Any, status: int, code: str) -> dict[str, Any]:
    assert resp.status_code == status, resp.text
    body: dict[str, Any] = resp.json()
    assert body["code"] == code, body
    assert resp.headers["content-type"].startswith("application/problem+json")
    return body


def _ws_valid(ws_schema: dict[str, Any], payload: dict[str, Any]) -> None:
    message = {**payload, "serverTime": "2026-12-01T10:00:00.000Z"}
    Draft202012Validator({"$ref": "#/$defs/postponed", "$defs": ws_schema["$defs"]}).validate(message)


async def _scheduled(
    rig: ApiRig, players: int = 0, **kwargs: Any
) -> tuple[uuid.UUID, datetime, list[Bidder]]:
    """A SCHEDULED drop (start in 2 h, registration open) with `players` paid registrants."""
    drop = await rig.scheduled_drop()
    bidders = await make_bidders(
        rig.engine, rig.jwt_keys, rig.settings, drop, players, entry_fee_santim=1000, **kwargs
    )
    return drop, (await _row(rig.engine, drop)).start_at, bidders


# ------------------------------------------------------------------ the flow
async def test_request_then_approve_moves_the_start(rig: ApiRig, contract: dict[str, Any]) -> None:
    drop, start, _ = await _scheduled(rig, 1)
    new_start = start + DAY
    before = await _row(rig.engine, drop)

    asked = await rig.postpone(drop, new_start, sub=ADMIN_A)
    assert asked.status_code == 202, asked.text
    check(contract, "POST", OP, asked)
    approval = asked.json()
    assert approval["action"] == "postpone" and approval["status"] == "PENDING"
    assert approval["startAt"] == iso_ms(new_start) and approval["requestedBy"] == str(ADMIN_A)
    after_request = await _row(rig.engine, drop)
    assert (after_request.start_at, after_request.version) == (before.start_at, before.version)  # nothing yet

    listed = await rig.client.get("/v1/admin/drops", headers=rig.admin_headers("FINANCE"))
    (row,) = [r for r in listed.json() if r["id"] == str(drop)]
    assert [(p["action"], p["startAt"]) for p in row["pendingApprovals"]] == [("postpone", iso_ms(new_start))]
    assert row["postponedFromStartAt"] is None

    done = await rig.postpone(
        drop,
        new_start,
        reason="approved by the second admin",
        approval_id=approval["approvalId"],
        sub=ADMIN_B,
    )
    assert done.status_code == 200, done.text
    check(contract, "POST", OP, done)
    body = done.json()
    assert body["status"] == "SCHEDULED" and body["startAt"] == iso_ms(new_start)
    assert body["postponedFromStartAt"] == iso_ms(start) and body["pendingApprovals"] == []

    moved = await _row(rig.engine, drop)
    assert moved.status == "SCHEDULED" and moved.start_at == new_start
    assert moved.postponed_from_start_at == start
    assert moved.funding_checked_at is None  # B25a: no funding gate to settle (B25 set it, the owner's Q3)
    stored = await _approval(rig.engine, approval["approvalId"])
    assert (stored.kind, stored.status, stored.start_at) == ("DROP_POSTPONE", "APPROVED", new_start)
    assert stored.approved_by == ADMIN_B and stored.approval_note == "approved by the second admin"

    detail = await rig.client.get(f"/v1/drops/{drop}")
    check(contract, "GET", "/drops/{dropId}", detail)
    shown = detail.json()
    assert shown["startAt"] == iso_ms(new_start) and shown["postponedFromStartAt"] == iso_ms(start)
    assert shown["status"] == "SCHEDULED" and shown["joinOpen"] is True


async def test_second_postpone_keeps_the_first_start(rig: ApiRig, ws_schema: dict[str, Any]) -> None:
    drop, start, (player,) = await _scheduled(rig, 1)
    await rig.two_admin_postpone(drop, start + DAY)
    second = await rig.two_admin_postpone(drop, start + 3 * DAY, requester=ADMIN_C, approver=ADMIN_A)
    assert second["startAt"] == iso_ms(start + 3 * DAY)
    assert second["postponedFromStartAt"] == iso_ms(start)  # the first start, never the one in between
    assert (await _row(rig.engine, drop)).postponed_from_start_at == start

    moves = [p for p in await _payloads(rig.engine, f"drop.{drop}") if p["type"] == "postponed"]
    assert [(m["startAt"], m["postponedFromStartAt"]) for m in moves] == [
        (iso_ms(start + DAY), iso_ms(start)),
        (iso_ms(start + 3 * DAY), iso_ms(start)),
    ]
    for m in moves:
        _ws_valid(ws_schema, m)
    told = await _rows(
        rig.engine,
        "SELECT params, ref_id FROM inbox_notifications WHERE user_id = :u AND type = 'DROP_POSTPONED' "
        "ORDER BY created_at",
        u=player.user_id,
    )
    assert [_json(t.params)["previousStartAt"] for t in told] == [iso_ms(start), iso_ms(start + DAY)]
    assert len({t.ref_id for t in told}) == 2  # one per postpone


async def test_approval_rules(rig: ApiRig, clean_db: DbUrls) -> None:
    drop, start, _ = await _scheduled(rig)
    new_start = start + DAY
    mine = (await rig.postpone(drop, new_start, sub=ADMIN_A)).json()
    _problem(
        await rig.postpone(drop, new_start, approval_id=mine["approvalId"], sub=ADMIN_A),
        409,
        "NEEDS_APPROVAL",
    )
    again = await rig.postpone(drop, new_start + DAY, sub=ADMIN_A)  # one pending postpone per admin and drop
    assert "already waiting" in _problem(again, 409, "INVALID_STATE")["detail"]

    other = await rig.postpone(
        drop, new_start + timedelta(seconds=1), approval_id=mine["approvalId"], sub=ADMIN_B
    )
    (error,) = _problem(other, 422, "VALIDATION")["errors"]  # never another start
    assert (error["loc"], error["type"]) == (["body", "startAt"], "approval.start_at")
    assert (await _approval(rig.engine, mine["approvalId"])).status == "PENDING"  # rolled back, still open

    theirs = (
        await rig.postpone(drop, new_start + 2 * DAY, sub=ADMIN_C)
    ).json()  # another admin's own request
    await rig.postpone(
        drop, new_start, reason="approved by the second admin", approval_id=mine["approvalId"], sub=ADMIN_B
    )
    assert (await _approval(rig.engine, theirs["approvalId"])).status == "SUPERSEDED"
    _problem(
        await rig.postpone(drop, new_start + 2 * DAY, approval_id=theirs["approvalId"], sub=ADMIN_B),
        409,
        "INVALID_STATE",
    )
    _problem(
        await rig.postpone(drop, new_start, approval_id=mine["approvalId"], sub=ADMIN_C), 409, "INVALID_STATE"
    )

    cancel = await rig.command(drop, "cancel", sub=ADMIN_A)  # a request for another command
    wrong = await rig.postpone(drop, new_start + DAY, approval_id=cancel.json()["approvalId"], sub=ADMIN_B)
    assert _problem(wrong, 422, "VALIDATION")["errors"][0]["loc"] == ["body", "approvalId"]
    _problem(
        await rig.postpone(drop, new_start + DAY, approval_id="not-a-uuid", sub=ADMIN_B), 422, "VALIDATION"
    )

    stale = (await rig.postpone(drop, new_start + DAY, sub=ADMIN_C)).json()
    engine = create_engine(clean_db.migrator, pool_size=1, max_overflow=0)
    async with engine.begin() as conn:  # make its time run out (0005's guard freezes expires_at: off here)
        await conn.execute(text("ALTER TABLE admin_approvals DISABLE TRIGGER admin_approvals_write_guard"))
        await conn.execute(
            text(
                "UPDATE admin_approvals SET requested_at = requested_at - interval '1 hour', "
                "expires_at = date_trunc('milliseconds', clock_timestamp()) - interval '1 second' "
                "WHERE id = :id"
            ),
            {"id": stale["approvalId"]},
        )
        await conn.execute(text("ALTER TABLE admin_approvals ENABLE TRIGGER admin_approvals_write_guard"))
    await engine.dispose()
    expired = await rig.postpone(drop, new_start + DAY, approval_id=stale["approvalId"], sub=ADMIN_B)
    assert "expired" in _problem(expired, 409, "INVALID_STATE")["detail"]


async def test_the_creator_may_approve(rig: ApiRig) -> None:
    """The owner, 1 Dec 2026: cancel's creator rule (D29) doesn't apply to a postpone."""
    drop, start, _ = await _scheduled(rig)  # created and published by DEV_ADMIN_ID
    out = await rig.two_admin_postpone(drop, start + DAY, requester=ADMIN_A, approver=DEV_ADMIN_ID)
    assert out["startAt"] == iso_ms(start + DAY)


@pytest.mark.parametrize("status", ["DRAFT", "LIVE", "CANCELLED", "POSTPONED"])
async def test_only_a_scheduled_drop(rig: ApiRig, status: str) -> None:
    if status == "DRAFT":
        drop = uuid.UUID((await rig.create_drop())["id"])
    elif status == "LIVE":
        drop = await live_drop(rig.engine)
    elif status == "POSTPONED":  # an old gate postpone (B25d: no transition makes one since 0024)
        drop = await rig.scheduled_drop()
        await legacy_gate_postpone(rig.engine, drop, events=False)
    else:
        drop = await rig.scheduled_drop()
        async with tx(rig.engine) as conn:
            await move_status(conn, drop, status)
    start = (await _row(rig.engine, drop)).start_at
    refused = await rig.postpone(drop, start + DAY)
    assert "SCHEDULED" in _problem(refused, 409, "INVALID_STATE")["detail"]


async def test_refusals(rig: ApiRig) -> None:
    drop, start, _ = await _scheduled(rig)
    for same_or_earlier in (start, start - timedelta(minutes=1)):
        body = _problem(await rig.postpone(drop, same_or_earlier), 422, "VALIDATION")
        assert body["errors"][0]["type"] == "guardrail.start_not_later"
    year = await rig.postpone(drop, start + timedelta(days=366))  # no cap (the owner, 1 Dec 2026)
    assert year.status_code == 202, year.text
    _problem(
        await rig.postpone(drop, start + DAY, reason="call 0911 22 33 44 now", sub=ADMIN_B), 422, "VALIDATION"
    )
    _problem(await rig.postpone(drop, start + DAY, reason="tiny", sub=ADMIN_B), 422, "VALIDATION")
    _problem(await rig.postpone(drop, start + DAY, role="FINANCE", sub=ADMIN_B), 403, "FORBIDDEN")
    _problem(await rig.postpone(uuid.uuid4(), start + DAY, sub=ADMIN_B), 404, "NOT_FOUND")

    soon = await rig.scheduled_drop()  # its start comes in 5 minutes: a later start can still be too soon
    await _set(
        rig.engine,
        "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
        "+ interval '5 minutes' WHERE id = :d",
        d=soon,
    )
    near = (await _row(rig.engine, soon)).start_at
    body = _problem(await rig.postpone(soon, near + timedelta(minutes=5)), 422, "VALIDATION")  # 10 min ahead
    assert body["errors"][0]["type"] == "guardrail.start_too_soon"
    assert "15 minutes" in body["detail"]  # B25a plan D2: players' notice, not the gate's 30 minutes
    twenty = await rig.postpone(
        soon, near + timedelta(minutes=15), sub=ADMIN_B
    )  # 20 min ahead: B07 refused it
    assert twenty.status_code == 202, twenty.text

    passed = await rig.scheduled_drop()  # SCHEDULED, its start passed, the engine not there yet
    await _set(
        rig.engine,
        "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
        "- interval '1 second' WHERE id = :d",
        d=passed,
    )
    late = await rig.postpone(passed, start + DAY)
    assert "start time has passed" in _problem(late, 409, "INVALID_STATE")["detail"]


async def test_checked_again_at_the_approval(rig: ApiRig) -> None:
    """The approval re-checks the drop and the start under the lock on the DB clock; a refusal leaves the
    request PENDING."""
    drop, start, _ = await _scheduled(rig)
    asked = (await rig.postpone(drop, start + DAY, sub=ADMIN_A)).json()
    # meanwhile the drop's start moved past the requested one (in SQL): the request no longer moves it later
    await _set(rig.engine, "UPDATE drops SET start_at = start_at + interval '2 days' WHERE id = :d", d=drop)
    stale = await rig.postpone(drop, start + DAY, approval_id=asked["approvalId"], sub=ADMIN_B)
    assert _problem(stale, 422, "VALIDATION")["errors"][0]["type"] == "guardrail.start_not_later"
    assert (await _approval(rig.engine, asked["approvalId"])).status == "PENDING"

    await _set(
        rig.engine,
        "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
        "- interval '1 second' WHERE id = :d",
        d=drop,
    )
    late = await rig.postpone(drop, start + DAY, approval_id=asked["approvalId"], sub=ADMIN_B)
    _problem(late, 409, "INVALID_STATE")
    assert (await _approval(rig.engine, asked["approvalId"])).status == "PENDING"


async def test_a_start_that_came_too_close_is_refused_at_the_approval(rig: ApiRig, clean_db: DbUrls) -> None:
    """Concurrency review MINOR 3: the approval re-checks the 15-minute rule (B25a; 30 before) on the DB
    clock. As the migrator (0023's guard off for that statement) the request's start is put 10 minutes ahead
    and the drop's 5: the approval answers 422 `guardrail.start_too_soon` and the request stays PENDING."""
    drop, start, _ = await _scheduled(rig)
    asked = (await rig.postpone(drop, start + DAY, sub=ADMIN_A)).json()
    migrator = create_engine(clean_db.migrator, pool_size=1, max_overflow=0)
    async with migrator.begin() as conn:
        await conn.execute(text("ALTER TABLE admin_approvals DISABLE TRIGGER admin_approvals_write_guard"))
        await conn.execute(
            text(
                "UPDATE admin_approvals SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                "+ interval '10 minutes' WHERE id = :id"
            ),
            {"id": asked["approvalId"]},
        )
        await conn.execute(text("ALTER TABLE admin_approvals ENABLE TRIGGER admin_approvals_write_guard"))
        await conn.execute(
            text(
                "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                "+ interval '5 minutes' WHERE id = :d"
            ),
            {"d": drop},
        )
    await migrator.dispose()
    requested = (await _approval(rig.engine, asked["approvalId"])).start_at
    late = await rig.postpone(drop, requested, approval_id=asked["approvalId"], sub=ADMIN_B)
    (error,) = _problem(late, 422, "VALIDATION")["errors"]
    assert (error["loc"], error["type"]) == (["body", "startAt"], "guardrail.start_too_soon")
    assert (await _approval(rig.engine, asked["approvalId"])).status == "PENDING"


async def test_replay_returns_the_stored_answer(rig: ApiRig) -> None:
    drop, start, _ = await _scheduled(rig, 1)
    key_a, key_b = uuid.uuid4(), uuid.uuid4()
    first = await rig.postpone(drop, start + DAY, sub=ADMIN_A, key=key_a)
    again = await rig.postpone(drop, start + DAY, sub=ADMIN_A, key=key_a)
    assert (again.status_code, again.json()) == (202, first.json())
    approval = first.json()["approvalId"]
    done = await rig.postpone(drop, start + DAY, approval_id=approval, sub=ADMIN_B, key=key_b)
    version = (await _row(rig.engine, drop)).version
    replayed = await rig.postpone(drop, start + DAY, approval_id=approval, sub=ADMIN_B, key=key_b)
    assert (replayed.status_code, replayed.json()) == (200, done.json())
    assert (await _row(rig.engine, drop)).version == version  # applied once
    n = await _rows(rig.engine, "SELECT count(*) FROM inbox_notifications WHERE type = 'DROP_POSTPONED'")
    assert n[0][0] == 1


async def test_no_money_moves(rig: ApiRig) -> None:
    drop, start, players = await _scheduled(rig, 3)
    before = await snapshot_counts(rig.engine, without=("outbox", "audit", "drops"))
    await rig.two_admin_postpone(drop, start + DAY)
    assert await snapshot_counts(rig.engine, without=("outbox", "audit", "drops")) == before
    regs = await _rows(
        rig.engine, "SELECT status, entry_fee_santim FROM registrations WHERE drop_id = :d", d=drop
    )
    assert sorted(regs) == [("ACTIVE", 1000)] * len(players)  # every entry carries over
    refunds = await _rows(rig.engine, "SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_REFUND'")
    assert refunds[0][0] == 0


async def test_registrants_are_told(rig: ApiRig, contract: dict[str, Any]) -> None:
    drop, start, players = await _scheduled(rig, 3)
    quiet = players[2]
    await _set(rig.engine, "UPDATE users SET sms_reminders = false WHERE id = :u", u=quiet.user_id)
    asked = (await rig.postpone(drop, start + DAY, sub=ADMIN_A)).json()
    await rig.postpone(
        drop, start + DAY, reason="approved by the second admin", approval_id=asked["approvalId"], sub=ADMIN_B
    )

    inbox = await _rows(
        rig.engine,
        "SELECT user_id, params, ref_id FROM inbox_notifications "
        "WHERE drop_id = :d AND type = 'DROP_POSTPONED'",
        d=drop,
    )
    assert {r.user_id for r in inbox} == {p.user_id for p in players}  # every ACTIVE registrant
    for r in inbox:
        assert _json(r.params) == {"startAt": iso_ms(start + DAY), "previousStartAt": iso_ms(start)}
        assert str(r.ref_id) == asked["approvalId"]

    sms = await _rows(
        rig.engine,
        "SELECT user_id, channel, params, ref_id, status, expires_at FROM notifications "
        "WHERE drop_id = :d AND kind = 'POSTPONED'",
        d=drop,
    )
    assert {r.user_id for r in sms} == {players[0].user_id, players[1].user_id}  # the switch off: none
    for r in sms:  # PUSH_MODE none in tests: the SMS only
        params = _json(r.params)
        assert (r.channel, r.status, str(r.ref_id)) == ("SMS", "PENDING", asked["approvalId"])
        assert params == {"product": params["product"], "refundSantim": 0, "startAt": to_ms(start + DAY)}
        assert r.expires_at <= start + DAY
        assert "carries over" in render("POSTPONED", "en", params)

    shown = await rig.client.get("/v1/me/notifications", headers=players[0].headers())
    check(contract, "GET", "/me/notifications", shown)
    (item,) = [n for n in shown.json()["items"] if n["type"] == "DROP_POSTPONED"]
    assert item["params"] == {"startAt": iso_ms(start + DAY), "previousStartAt": iso_ms(start)}


async def test_outbox_and_audit(rig: ApiRig, ws_schema: dict[str, Any]) -> None:
    drop, start, _ = await _scheduled(rig, 2)
    asked = (
        await rig.postpone(drop, start + DAY, reason="the supplier moved the delivery", sub=ADMIN_A)
    ).json()
    await rig.postpone(
        drop, start + DAY, reason="checked with the supplier", approval_id=asked["approvalId"], sub=ADMIN_B
    )

    (moved,) = [p for p in await _payloads(rig.engine, f"drop.{drop}") if p["type"] == "postponed"]
    assert moved == {
        "type": "postponed",
        "dropId": str(drop),
        "seq": 0,
        "startAt": iso_ms(start + DAY),
        "postponedFromStartAt": iso_ms(start),
    }
    _ws_valid(ws_schema, moved)
    drops_topic = [p["type"] for p in await _payloads(rig.engine, "drops") if p.get("dropId") == str(drop)]
    assert "drop.postponed" not in drops_topic  # the old funding gate's refund notice (none since B25a)

    audit = await _rows(
        rig.engine,
        "SELECT actor_type, actor_id, action, data FROM audit_log WHERE entity_id = :d "
        "AND action IN ('approval.requested', 'drop.rescheduled') ORDER BY id",
        d=drop,
    )
    (requested, rescheduled) = audit
    asked_data = _json(requested.data)
    assert (requested.actor_id, requested.action) == (ADMIN_A, "approval.requested")
    assert asked_data["command"] == "postpone" and asked_data["startAt"] == iso_ms(start + DAY)
    assert asked_data["previousStartAt"] == iso_ms(start)
    assert (rescheduled.actor_type, rescheduled.actor_id) == ("ADMIN", ADMIN_B)
    data = _json(rescheduled.data)
    assert data["requestedBy"] == str(ADMIN_A) and data["approvalId"] == asked["approvalId"]
    assert data["reason"] == "the supplier moved the delivery" and data["note"] == "checked with the supplier"
    assert (data["previousStartAt"], data["startAt"], data["postponedFromStartAt"]) == (
        iso_ms(start),
        iso_ms(start + DAY),
        iso_ms(start),
    )
    assert (data["registrations"], data["notices"], data["inbox"]) == (2, 2, 2)
    assert "fundingGateSettled" not in data  # B25a: no funding gate to settle


async def test_joins_stay_open(rig: ApiRig) -> None:
    drop, start, _ = await _scheduled(rig)
    await rig.two_admin_postpone(drop, start + DAY)
    (late,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    joined = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=late.headers())
    assert joined.status_code == 201, joined.text

    old = (
        await rig.scheduled_drop()
    )  # the old funding gate's POSTPONED (before B25a) is final: joining closed
    await legacy_gate_postpone(rig.engine, old, events=False)  # B25d: no transition makes one since 0024
    closed = await rig.client.post(f"/v1/drops/{old}/registrations", headers=late.headers())
    _problem(closed, 409, "JOIN_CLOSED")


async def test_engine_after_postpone(rig: ApiRig) -> None:
    """The engine needs no change: a start not due re-arms at the new start (B25a: no funding gate), and the
    genesis is computed from the stored (new) start."""
    drop, start, _ = await _scheduled(rig, 1)
    await rig.two_admin_postpone(drop, start + DAY)
    async with tx(rig.engine) as conn:
        started = await start_drop(conn, drop)
    assert (started.result, started.next_due) == ("NOT_DUE", start + DAY)
    async with tx(rig.engine) as conn:
        locked = await lock_for_lifecycle(conn, drop)
        assert locked is not None and locked.genesis_hash is None
        genesis = _genesis(locked)
    expected = h0(str(drop), iso_ms(start + DAY), locked.ladder, locked.phases)
    assert genesis.hex() == expected
    assert expected != h0(str(drop), iso_ms(start), locked.ladder, locked.phases)


async def test_a_moved_drop_starts_without_the_funding_gate(rig: ApiRig, clean_db: DbUrls) -> None:
    """Ledger-money review MINOR 2: a moved drop under `minRegistrations` (2; one player here) reaches its new
    start and the engine starts it: no gate, no `ENTRY_FEE_REFUND`, the registration still ACTIVE, the
    invariants clean (`moved_drop_postponed` among them, B12c's name; B25a: no drop is gated now). Its starts
    are set back in SQL as the migrator (0023's first-start guard off for that statement) so the start is due
    now; the CHECK holds (first < start). B26c:
    admin create stores no minimum (0), so the same statement gives it the old 2."""
    drop, start, (player,) = await _scheduled(rig, 1)
    await rig.two_admin_postpone(drop, start + DAY)
    migrator = create_engine(clean_db.migrator, pool_size=1, max_overflow=0)
    async with migrator.begin() as conn:
        await conn.execute(text("ALTER TABLE drops DISABLE TRIGGER drops_postponed_from_guard"))
        await conn.execute(
            text(
                "UPDATE drops SET postponed_from_start_at = date_trunc('milliseconds', clock_timestamp()) "
                "- interval '2 seconds', start_at = date_trunc('milliseconds', clock_timestamp()) "
                "- interval '1 second', min_registrations = 2 WHERE id = :d"
            ),
            {"d": drop},
        )
        await conn.execute(text("ALTER TABLE drops ENABLE TRIGGER drops_postponed_from_guard"))
    await migrator.dispose()
    started = await run_action(rig.engine, "start", drop)
    assert (started.result, started.detail) == ("DONE", "STARTED")
    assert (await _row(rig.engine, drop)).status == "LIVE"
    regs = await _rows(rig.engine, "SELECT user_id, status FROM registrations WHERE drop_id = :d", d=drop)
    assert [tuple(r) for r in regs] == [(player.user_id, "ACTIVE")]
    refunds = await _rows(rig.engine, "SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_REFUND'")
    assert refunds[0][0] == 0
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_views_carry_the_first_start(rig: ApiRig, contract: dict[str, Any]) -> None:
    drop, start, (player,) = await _scheduled(rig, 1)
    kept, _, _ = await _scheduled(rig)
    await rig.two_admin_postpone(drop, start + DAY)

    upcoming = await rig.client.get("/v1/drops", params={"status": "upcoming"})
    check(contract, "GET", "/drops", upcoming)
    firsts = {i["id"]: i["postponedFromStartAt"] for i in upcoming.json()["items"]}
    assert firsts == {str(drop): iso_ms(start), str(kept): None}

    mine = await rig.client.get("/v1/me/drops", params={"tab": "active"}, headers=player.headers())
    check(contract, "GET", "/me/drops", mine)
    (row,) = mine.json()["items"]
    assert (row["postponedFromStartAt"], row["startAt"]) == (iso_ms(start), iso_ms(start + DAY))

    admin = await rig.client.get("/v1/admin/drops", headers=rig.admin_headers("COMPLIANCE"))
    rows = {r["id"]: r["postponedFromStartAt"] for r in admin.json()}
    assert rows[str(drop)] == iso_ms(start) and rows[str(kept)] is None
