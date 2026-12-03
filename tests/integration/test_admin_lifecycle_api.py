"""B07: two-admin pause / resume / cancel through `/v1/admin/drops/{dropId}/{action}` (plan D8–D10, ADR-013),
and criterion 5: a 5-minute pause is excluded from the phases (`clock_cases.csv: paused_shifts_phase`).

Admin A requests (202 `AdminApproval`), admin B approves with the `approvalId` (200 `AdminDropRow`). The
request changes nothing; the approval and the change commit together.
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

from app.core.clock import Phase, new_deadline, phase_index, reset_seconds, resume_deadline, to_ms
from app.core.hashchain import iso_ms
from app.modules.invariants.interface import check_all
from app.shared.db import create_engine, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import live_drop, make_bidders, post_bid
from tests._db import ADMIN_A, ADMIN_B, DbUrls, set_test_flags
from tests._drops import legacy_gate_postpone
from tests._keys import KeySet
from tools.admin_token import DEV_ADMIN_ID

pytestmark = pytest.mark.slow

ADMIN_C = uuid.UUID("0190c5a0-0000-7000-8000-00000000000c")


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


async def _row(engine: AsyncEngine, drop: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT * FROM drops WHERE id = :d"), {"d": drop})).one()


async def _approval(engine: AsyncEngine, approval_id: str) -> Any:
    async with engine.connect() as conn:
        return (
            await conn.execute(text("SELECT * FROM admin_approvals WHERE id = :id"), {"id": approval_id})
        ).one()


async def _events(engine: AsyncEngine, drop: uuid.UUID) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": f"drop.{drop}"}
        )
        return [r.payload if isinstance(r.payload, dict) else json.loads(r.payload) for r in rows]


async def _audit(engine: AsyncEngine, drop: uuid.UUID) -> list[Any]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT actor_type, actor_id, action, data FROM audit_log WHERE entity_id = :d ORDER BY id"),
            {"d": drop},
        )
        return list(rows)


def _problem(resp: Any, status: int, code: str) -> dict[str, Any]:
    assert resp.status_code == status, resp.text
    body: dict[str, Any] = resp.json()
    assert body["code"] == code, body
    assert resp.headers["content-type"].startswith("application/problem+json")
    return body


def _ws_valid(ws_schema: dict[str, Any], payload: dict[str, Any], kind: str) -> None:
    message = {**payload, "serverTime": "2026-11-21T10:00:00.000Z"}
    Draft202012Validator({"$ref": f"#/$defs/{kind}", "$defs": ws_schema["$defs"]}).validate(message)


async def _expire(clean_db: DbUrls, approval_id: str) -> None:
    """Make a request's time run out (its `expires_at` is frozen by the 0005 guard: switched off here)."""
    engine = create_engine(clean_db.migrator, pool_size=1, max_overflow=0)
    async with engine.begin() as conn:
        await conn.execute(text("ALTER TABLE admin_approvals DISABLE TRIGGER admin_approvals_write_guard"))
        await conn.execute(
            text(
                "UPDATE admin_approvals SET requested_at = requested_at - interval '1 hour', "
                "expires_at = date_trunc('milliseconds', clock_timestamp()) - interval '1 second' "
                "WHERE id = :id"
            ),
            {"id": approval_id},
        )
        await conn.execute(text("ALTER TABLE admin_approvals ENABLE TRIGGER admin_approvals_write_guard"))
    await engine.dispose()


# ------------------------------------------------------------------ pause
async def test_pause_needs_a_second_admin(rig: ApiRig, ws_schema: Any) -> None:
    drop = await live_drop(rig.engine)
    (bidder,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    asked = await rig.command(drop, "pause", reason="supplier asked us to wait", sub=ADMIN_A)
    assert asked.status_code == 202, asked.text
    approval = asked.json()
    assert approval["action"] == "pause" and approval["status"] == "PENDING"
    assert approval["requestedBy"] == str(ADMIN_A) and approval["approvedBy"] is None
    assert approval["reason"] == "supplier asked us to wait"
    assert (await _row(rig.engine, drop)).status == "LIVE"  # a request changes nothing
    assert await _events(rig.engine, drop) == []
    own = await rig.command(drop, "pause", approval_id=approval["approvalId"], sub=ADMIN_A)
    _problem(own, 409, "NEEDS_APPROVAL")
    done = await rig.command(
        drop, "pause", reason="ok, pausing", approval_id=approval["approvalId"], sub=ADMIN_B
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "PAUSED" and done.json()["pendingApprovals"] == []
    row = await _row(rig.engine, drop)
    assert row.status == "PAUSED" and row.paused_at is not None
    stored = await _approval(rig.engine, approval["approvalId"])
    assert (stored.status, stored.approved_by, stored.approval_note) == ("APPROVED", ADMIN_B, "ok, pausing")
    (event,) = await _events(rig.engine, drop)
    left = to_ms(row.deadline_at) - to_ms(
        row.paused_at
    )  # B21b (criterion 3): the pause and the time left then
    assert event == {
        "type": "paused",
        "dropId": str(drop),
        "seq": 0,
        "reason": "supplier asked us to wait",
        "pausedAt": iso_ms(row.paused_at),
        "remainingMs": left,
    }
    assert left > 0 and row.paused_at >= row.started_at  # no bid yet: the floor is the start
    _ws_valid(ws_schema, event, "paused")
    _problem(await post_bid(rig.client, bidder, drop, 1), 409, "NOT_LIVE")
    requested, paused = await _audit(rig.engine, drop)
    assert (requested.actor_id, requested.action) == (ADMIN_A, "approval.requested")
    assert (paused.actor_id, paused.action) == (ADMIN_B, "drop.paused")
    assert paused.data["requestedBy"] == str(ADMIN_A) and paused.data["approvalId"] == approval["approvalId"]
    assert paused.data["reason"] == "supplier asked us to wait" and paused.data["note"] == "ok, pausing"
    assert (paused.data["pausedAt"], paused.data["leftMs"]) == (event["pausedAt"], left)  # the same values


async def test_resume_needs_a_second_admin(rig: ApiRig, ws_schema: Any) -> None:
    drop = await live_drop(rig.engine)
    await rig.two_admins(drop, "pause")
    asked = await rig.command(drop, "resume", reason="supplier is ready again", sub=ADMIN_B)
    assert asked.status_code == 202
    _problem(
        await rig.command(drop, "resume", approval_id=asked.json()["approvalId"], sub=ADMIN_B),
        409,
        "NEEDS_APPROVAL",
    )
    done = await rig.command(drop, "resume", approval_id=asked.json()["approvalId"], sub=ADMIN_A)
    assert done.status_code == 200 and done.json()["status"] == "LIVE"
    event = (await _events(rig.engine, drop))[-1]
    row = await _row(rig.engine, drop)
    assert event == {
        "type": "resumed",
        "dropId": str(drop),
        "seq": 0,
        "deadlineAt": iso_ms(row.deadline_at),
        "pausedTotalMs": row.paused_total_ms,
    }
    _ws_valid(ws_schema, event, "resumed")
    assert row.paused_at is None and row.paused_total_ms >= 0


# ------------------------------------------------------------------ criterion 5
async def test_pause_5_min_then_resume_excludes_paused_time(rig: ApiRig) -> None:
    """`paused_shifts_phase`: started 0, paused 5 min, a bid at wall time 23:20 is at live 18:20 → phase 1,
    reset 5:00 (without the exclusion it would be phase 2's 3:00)."""
    drop = await live_drop(rig.engine, started_ago=timedelta(seconds=1100), deadline_in=timedelta(minutes=2))
    (bidder,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    await rig.two_admins(drop, "pause")
    async with tx(
        rig.engine
    ) as conn:  # the pause lasted 5 minutes: shift its history (the DB clock still decides)
        await conn.execute(
            text(
                "UPDATE drops SET started_at = started_at - interval '5 minutes', "
                "paused_at = paused_at - interval '5 minutes', "
                "deadline_at = deadline_at - interval '5 minutes' "
                "WHERE id = :d"
            ),
            {"d": drop},
        )
    paused = await _row(rig.engine, drop)
    phases = tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in paused.phases)
    at_pause = to_ms(paused.paused_at) - to_ms(paused.started_at)
    assert 1_100_000 <= at_pause < 1_110_000  # paused at live 18:20 (plus the test's own ms)
    await rig.two_admins(drop, "resume")
    resumed = await _row(rig.engine, drop)
    audit = (await _audit(rig.engine, drop))[-1]
    assert audit.action == "drop.resumed"
    now_r = to_ms(paused.paused_at) + audit.data["pausedMs"]  # the DB clock of the resume
    assert 300_000 <= resumed.paused_total_ms == audit.data["pausedMs"] < 300_000 + 60_000
    expected = resume_deadline(
        to_ms(paused.started_at), 0, to_ms(paused.paused_at), to_ms(paused.deadline_at), now_r, phases
    )
    assert (resumed.paused_total_ms, to_ms(resumed.deadline_at)) == expected
    resp = await post_bid(rig.client, bidder, drop, 1)
    assert resp.status_code == 201, resp.text
    bid_event = (await _events(rig.engine, drop))[-1]
    accepted = to_ms(datetime.fromisoformat(resp.json()["acceptedAt"]))
    wall = accepted - to_ms(paused.started_at)
    live = wall - resumed.paused_total_ms
    assert 1_400_000 <= wall < 1_400_000 + 60_000 and 1_100_000 <= live < 1_200_000  # the golden row's moment
    assert (bid_event["resetS"], bid_event["phaseIndex"]) == (300, 0)  # phase 1, 5:00
    assert (
        reset_seconds(wall, phases) == 180 and phase_index(wall, phases) == 1
    )  # what ignoring the pause gives
    assert (
        to_ms(datetime.fromisoformat(resp.json()["deadlineAt"]))
        == new_deadline(
            to_ms(paused.started_at),
            resumed.paused_total_ms,
            to_ms(resumed.deadline_at),
            accepted,
            phases,
        )[1]
    )
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


# ------------------------------------------------------------------ cancel and who may approve it
async def test_cancel_not_approved_by_its_scheduler(rig: ApiRig) -> None:
    """PRD §8: nobody can both schedule a drop and approve its cancellation (plan D9)."""
    drop = await rig.scheduled_drop(entry_fee_santim=0)  # created and published by DEV_ADMIN_ID
    asked = await rig.command(drop, "cancel", reason="the product failed its check", sub=ADMIN_A)
    assert asked.status_code == 202
    body = _problem(
        await rig.command(drop, "cancel", approval_id=asked.json()["approvalId"], sub=DEV_ADMIN_ID),
        409,
        "NEEDS_APPROVAL",
    )
    assert "you created this drop" in body["detail"]
    assert (await _approval(rig.engine, asked.json()["approvalId"])).status == "PENDING"
    done = await rig.command(drop, "cancel", approval_id=asked.json()["approvalId"], sub=ADMIN_B)
    assert done.status_code == 200 and done.json()["status"] == "CANCELLED"
    assert (await _row(rig.engine, drop)).cancel_reason == "the product failed its check"


async def _created_by_a_published_by_b(rig: ApiRig) -> str:
    created = await rig.client.post(
        "/v1/admin/drops",
        json=await rig.drop_body(entry_fee_santim=0),
        headers=rig.admin_headers(sub=ADMIN_A),
    )
    assert created.status_code == 201, created.text
    drop = str(created.json()["id"])
    published = await rig.client.post(
        f"/v1/admin/drops/{drop}/publish",
        json={"reason": "scheduled by B"},
        headers=rig.admin_headers(sub=ADMIN_B),
    )
    assert published.status_code == 200, published.text
    return drop


async def test_two_admins_who_split_create_and_publish_can_cancel(rig: ApiRig) -> None:
    """Plan D29: the creator scheduled the drop and may not approve its cancel; the publisher may. So two
    admins can always cancel one: the creator requests, the other approves (no third admin needed)."""
    drop = await _created_by_a_published_by_b(rig)
    asked = await rig.command(drop, "cancel", reason="the product failed its check", sub=ADMIN_A)
    assert asked.status_code == 202  # the creator may ask
    done = await rig.command(drop, "cancel", approval_id=asked.json()["approvalId"], sub=ADMIN_B)
    assert (done.status_code, done.json()["status"]) == (200, "CANCELLED")


async def test_cancel_not_approved_by_its_creator_when_the_publisher_asks(rig: ApiRig) -> None:
    drop = await _created_by_a_published_by_b(rig)
    asked = await rig.command(drop, "cancel", reason="the product failed its check", sub=ADMIN_B)
    assert asked.status_code == 202
    body = _problem(
        await rig.command(drop, "cancel", approval_id=asked.json()["approvalId"], sub=ADMIN_A),
        409,
        "NEEDS_APPROVAL",
    )
    assert "you created this drop" in body["detail"]
    done = await rig.command(drop, "cancel", approval_id=asked.json()["approvalId"], sub=ADMIN_C)
    assert (done.status_code, done.json()["status"]) == (200, "CANCELLED")


async def test_scheduler_may_request_a_cancel(rig: ApiRig) -> None:
    drop = await rig.scheduled_drop(entry_fee_santim=0)
    asked = await rig.command(drop, "cancel", reason="I scheduled it by mistake", sub=DEV_ADMIN_ID)
    assert asked.status_code == 202
    done = await rig.command(drop, "cancel", approval_id=asked.json()["approvalId"], sub=ADMIN_A)
    assert done.status_code == 200


# ------------------------------------------------------------------ approvals that don't fit
async def test_expired_approval_409(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await live_drop(rig.engine)
    asked = (await rig.command(drop, "pause", sub=ADMIN_A)).json()
    await _expire(clean_db, asked["approvalId"])
    body = _problem(
        await rig.command(drop, "pause", approval_id=asked["approvalId"], sub=ADMIN_B), 409, "INVALID_STATE"
    )
    assert "expired" in body["detail"]
    assert (await _row(rig.engine, drop)).status == "LIVE"
    again = await rig.command(drop, "pause", sub=ADMIN_A)  # an expired request frees the slot
    assert again.status_code == 202 and again.json()["approvalId"] != asked["approvalId"]
    assert (await _approval(rig.engine, asked["approvalId"])).status == "EXPIRED"


async def test_approval_for_another_drop_or_action_422(rig: ApiRig) -> None:
    drop, other = await live_drop(rig.engine), await live_drop(rig.engine)
    asked = (await rig.command(drop, "pause", sub=ADMIN_A)).json()
    for target, action in ((other, "pause"), (drop, "cancel")):
        body = _problem(
            await rig.command(target, action, approval_id=asked["approvalId"], sub=ADMIN_B), 422, "VALIDATION"
        )
        assert body["errors"][0]["loc"] == ["body", "approvalId"]
    _problem(await rig.command(drop, "pause", approval_id=str(uuid.uuid4()), sub=ADMIN_B), 422, "VALIDATION")
    _problem(await rig.command(drop, "pause", approval_id="not-a-uuid", sub=ADMIN_B), 422, "VALIDATION")
    assert (await _row(rig.engine, drop)).status == "LIVE"


async def test_used_approval_409(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    asked = (await rig.command(drop, "pause", sub=ADMIN_A)).json()
    assert (await rig.command(drop, "pause", approval_id=asked["approvalId"], sub=ADMIN_B)).status_code == 200
    body = _problem(
        await rig.command(drop, "pause", approval_id=asked["approvalId"], sub=ADMIN_C), 409, "INVALID_STATE"
    )
    assert "already used" in body["detail"]


async def test_second_request_while_one_is_pending_409(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    assert (await rig.command(drop, "pause", sub=ADMIN_A)).status_code == 202
    body = _problem(await rig.command(drop, "pause", sub=ADMIN_A), 409, "INVALID_STATE")
    assert "already waiting" in body["detail"]
    assert (
        await rig.command(drop, "cancel", sub=ADMIN_A)
    ).status_code == 202  # another command is its own slot


async def test_each_admin_has_their_own_request_and_one_apply_sets_the_others_aside(rig: ApiRig) -> None:
    """Security review: one admin (or a stolen admin token) can't hold a command for everyone. Each admin has
    one pending request per command and drop; once one is applied, the others can't apply a stale intent."""
    drop = await live_drop(rig.engine)
    squatted = await rig.command(drop, "pause", reason="holding this pause slot", sub=ADMIN_C)
    assert squatted.status_code == 202
    mine = await rig.command(drop, "pause", reason="supplier asked us to wait", sub=ADMIN_A)
    assert mine.status_code == 202  # A's own request, not blocked by C's
    rows = (await rig.client.get("/v1/admin/drops", headers=rig.admin_headers("OPS"))).json()
    (row,) = [r for r in rows if r["id"] == str(drop)]
    assert {a["requestedBy"] for a in row["pendingApprovals"]} == {str(ADMIN_A), str(ADMIN_C)}
    done = await rig.command(drop, "pause", approval_id=mine.json()["approvalId"], sub=ADMIN_B)
    assert (done.status_code, done.json()["status"]) == (200, "PAUSED")
    assert done.json()["pendingApprovals"] == []  # C's request was set aside
    await rig.two_admins(drop, "resume")
    stale = _problem(
        await rig.command(drop, "pause", approval_id=squatted.json()["approvalId"], sub=ADMIN_B),
        409,
        "INVALID_STATE",
    )
    assert "was applied" in stale["detail"]
    async with rig.engine.connect() as conn:
        status = (
            await conn.execute(
                text("SELECT status FROM admin_approvals WHERE id = :id"),
                {"id": squatted.json()["approvalId"]},
            )
        ).scalar_one()
        live = (await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop})).scalar_one()
    assert (status, live) == ("SUPERSEDED", "LIVE")


@pytest.mark.parametrize(
    ("setup", "action", "detail"),
    [
        ("scheduled", "pause", "only a LIVE drop"),
        ("past_deadline", "pause", "the deadline has passed"),
        ("live", "resume", "only a PAUSED drop"),
        ("postponed", "cancel", "only a SCHEDULED, LIVE or PAUSED"),
        ("awarded", "cancel", "only a SCHEDULED, LIVE or PAUSED"),
        ("past_deadline", "cancel", "the deadline has passed"),
    ],
)
async def test_wrong_state_409(rig: ApiRig, setup: str, action: str, detail: str) -> None:
    drop = await _drop_in(rig, setup)
    body = _problem(await rig.command(drop, action, sub=ADMIN_A), 409, "INVALID_STATE")
    assert detail in body["detail"]


async def _drop_in(rig: ApiRig, setup: str) -> uuid.UUID:
    if setup == "scheduled":
        return await rig.scheduled_drop(entry_fee_santim=0)
    if setup == "past_deadline":
        return await live_drop(rig.engine, deadline_in=timedelta(seconds=-1))
    drop = await live_drop(rig.engine)
    if setup == "postponed":
        drop = await rig.scheduled_drop(entry_fee_santim=0)
        await legacy_gate_postpone(rig.engine, drop, events=False)  # B25d: no transition makes one since 0024
    if setup == "awarded":
        async with tx(rig.engine) as conn:
            await conn.execute(text("UPDATE drops SET status = 'NO_WINNER' WHERE id = :d"), {"d": drop})
    return drop


async def test_failed_apply_leaves_the_approval_pending(rig: ApiRig) -> None:
    """Requested while LIVE; by the approval the deadline has passed (the drop is ending): 409, PENDING."""
    drop = await live_drop(rig.engine, deadline_in=timedelta(seconds=30))
    asked = (await rig.command(drop, "pause", sub=ADMIN_A)).json()
    async with tx(rig.engine) as conn:
        await conn.execute(
            text(
                "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :d"
            ),
            {"d": drop},
        )
    _problem(
        await rig.command(drop, "pause", approval_id=asked["approvalId"], sub=ADMIN_B), 409, "INVALID_STATE"
    )
    assert (await _approval(rig.engine, asked["approvalId"])).status == "PENDING"
    assert (await _row(rig.engine, drop)).status == "LIVE" and await _events(rig.engine, drop) == []


# ------------------------------------------------------------------ idempotency, roles, reasons, the list
async def test_same_key_replays_202_and_200(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    key = uuid.uuid4()
    first = await rig.command(drop, "pause", sub=ADMIN_A, key=key)
    again = await rig.command(drop, "pause", sub=ADMIN_A, key=key)
    assert (first.status_code, again.status_code) == (202, 202) and first.json() == again.json()
    approve_key = uuid.uuid4()
    done = await rig.command(
        drop, "pause", approval_id=first.json()["approvalId"], sub=ADMIN_B, key=approve_key
    )
    replay = await rig.command(
        drop, "pause", approval_id=first.json()["approvalId"], sub=ADMIN_B, key=approve_key
    )
    assert (done.status_code, replay.status_code) == (200, 200) and done.json() == replay.json()
    assert [r.action for r in await _audit(rig.engine, drop)] == ["approval.requested", "drop.paused"]
    reused = await rig.command(drop, "resume", sub=ADMIN_A, key=key)  # same key, another request
    _problem(reused, 422, "VALIDATION")


@pytest.mark.parametrize("role", ["FINANCE", "SUPPORT", "COMPLIANCE"])
async def test_roles_403(rig: ApiRig, role: str) -> None:
    drop = await live_drop(rig.engine)
    _problem(await rig.command(drop, "pause", sub=ADMIN_A, role=role), 403, "FORBIDDEN")


@pytest.mark.parametrize(
    "reason",
    [
        "call +251 911 223 344",
        "mail ops@example.com",
        "id 1234567",
        "call 0911,234,567",  # B07 security review: separators the B05 rule missed
        "call 0911*234*567",
        "call 0911    234    567",
        "call ０９１１２３４５６７",  # full-width digits
        "mail ops＠example.com",  # full-width @
        "mail ops (at) example dot com",
        "see https://t.me/someone",
        "see www.example.com",
        "pause \u202edesrever",  # a bidi override
        "pause now\x00please",  # NUL: a 422, not a database error
    ],
)
async def test_reason_with_personal_data_422(rig: ApiRig, reason: str) -> None:
    drop = await live_drop(rig.engine)
    _problem(await rig.command(drop, "pause", reason=reason, sub=ADMIN_A), 422, "VALIDATION")
    async with rig.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM admin_approvals"))).scalar_one() == 0


async def test_pending_approvals_in_the_admin_list(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await live_drop(rig.engine)
    pause = (await rig.command(drop, "pause", reason="pause it please", sub=ADMIN_A)).json()
    cancel = (await rig.command(drop, "cancel", reason="cancel it please", sub=ADMIN_B)).json()
    rows = (await rig.client.get("/v1/admin/drops", headers=rig.admin_headers("COMPLIANCE"))).json()
    (row,) = [r for r in rows if r["id"] == str(drop)]
    assert [a["approvalId"] for a in row["pendingApprovals"]] == [pause["approvalId"], cancel["approvalId"]]
    assert row["pendingApprovals"][0] == pause
    await _expire(clean_db, pause["approvalId"])
    rows = (await rig.client.get("/v1/admin/drops", headers=rig.admin_headers("OPS"))).json()
    (row,) = [r for r in rows if r["id"] == str(drop)]
    assert [a["action"] for a in row["pendingApprovals"]] == ["cancel"]  # expired ones are left out
