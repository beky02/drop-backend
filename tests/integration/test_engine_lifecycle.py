"""B07: the engine's transitions end to end on the real DB: start, close (award / no winner; no safety stop
since B26a, ADR-020), `phase.soon`, the sweeper, and the audit rows (TDD §3.2, §5.3). No funding gate since
B25a (O6): a drop starts at its time whatever its registrations, and nothing is refunded.

Drops are inserted on the DB clock with short resets (the admin guardrails would refuse < 10 s; the engine
treats them the same way) and the engine runs in-process (`tests/_engine.running_engine`: real ticks and
timers).
Bids go through the real API.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Phase, from_ms, start_deadline, to_ms
from app.core.hashchain import h0, iso_ms
from app.core.money import Santim
from app.modules.audit.interface import verify_chain
from app.modules.invariants.interface import check_all
from app.modules.lifecycle.interface import close_due, due_work, run_action, start_drop
from app.modules.wallet.interface import LedgerType, RefType, get_balance, refund_spend
from app.shared.db import create_engine, db_now_ms, snapshot, sqlstate_of, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._engine import running_engine, wait_until
from tests._keys import KeySet

pytestmark = pytest.mark.slow

FEE = 1000
SHORT = ((0, 2),)  # a 2 s reset: a drop closes soon after its last bid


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


async def _drop(conn_engine: AsyncEngine, **kwargs: Any) -> uuid.UUID:
    async with tx(conn_engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), **kwargs)
    return drop


async def _row(engine: AsyncEngine, drop: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT * FROM drops WHERE id = :d"), {"d": drop})).one()


async def _status(engine: AsyncEngine, drop: uuid.UUID) -> str:
    return str((await _row(engine, drop)).status)


async def _events(engine: AsyncEngine, topic: str) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": topic}
        )
        return [r.payload if isinstance(r.payload, dict) else json.loads(r.payload) for r in rows]


async def _audit(engine: AsyncEngine, drop: uuid.UUID) -> list[Any]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT actor_type, actor_id, action, data FROM audit_log WHERE entity_id = :d ORDER BY id"),
            {"d": drop},
        )
        return list(rows)


def _ws_valid(ws_schema: dict[str, Any], payload: dict[str, Any], kind: str) -> None:
    """As the gateway (B08) will send it: the stored payload plus `serverTime`."""
    message = {**payload, "serverTime": "2026-11-21T10:00:00.000Z"}
    Draft202012Validator(ws_schema).validate(message)
    defs = {"phase.soon": "phaseSoon"}
    sub = {"$ref": f"#/$defs/{defs.get(kind, kind)}", "$defs": ws_schema["$defs"]}
    Draft202012Validator(sub).validate(message)


async def _invariants_clean(engine: AsyncEngine) -> None:
    async with snapshot(engine) as conn:
        assert await check_all(conn) == []


# ------------------------------------------------------------------ the whole life of a drop
async def test_start_bids_close_award(rig: ApiRig, clean_db: DbUrls, redis_url: str, ws_schema: Any) -> None:
    drop = await _drop(
        rig.engine, start_in=timedelta(seconds=2), phases=SHORT, entry_fee_santim=FEE, min_registrations=2
    )
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2, entry_fee_santim=FEE)
    async with running_engine(clean_db, redis_url):
        await wait_until(lambda: _is(rig.engine, drop, "LIVE"), within=10, what="the start")
        assert (await post_bid(rig.client, a, drop, 1)).status_code == 201
        assert (await post_bid(rig.client, b, drop, 1)).status_code == 201
        await wait_until(lambda: _is(rig.engine, drop, "AWARDED"), within=15, what="the close")
    row = await _row(rig.engine, drop)
    assert row.closed_at == row.deadline_at  # TDD §5.3: closed_at = deadline_at
    assert row.funding_checked_at is None  # B25a: no funding gate, nothing writes it
    async with rig.engine.connect() as conn:
        award = (await conn.execute(text("SELECT * FROM awards WHERE drop_id = :d"), {"d": drop})).one()
        last = (
            await conn.execute(
                text("SELECT id, user_id, hash FROM bids WHERE drop_id = :d AND seq = 2"), {"d": drop}
            )
        ).one()
    assert (award.winner_user_id, award.winning_bid_id) == (b.user_id, last.id)
    assert award.claim_deadline == award.closed_at + timedelta(days=14)
    events = await _events(rig.engine, f"drop.{drop}")
    kinds = [e["type"] for e in events]
    assert kinds == ["started", "bid", "bid", "closed"]
    closed = events[-1]
    assert closed["winnerHandle"] == b.handle and closed["totalBids"] == 2 and closed["seq"] == 2
    assert closed["finalHash"] == bytes(last.hash).hex() and closed["closedAt"] == iso_ms(row.closed_at)
    for e in events:
        if e["type"] in ("started", "closed"):
            _ws_valid(ws_schema, e, e["type"])
    workers = await _events(rig.engine, "drops")
    assert {
        "type": "drop.closed",
        "dropId": str(drop),
        "status": "AWARDED",
        "closedAt": closed["closedAt"],
    } in workers
    actions = [r.action for r in await _audit(rig.engine, drop)]
    assert actions == ["drop.started", "drop.closed"]
    await _invariants_clean(rig.engine)


async def _is(engine: AsyncEngine, drop: uuid.UUID, status: str) -> bool:
    return await _status(engine, drop) == status


# ------------------------------------------------------------------ no funding gate (B25a)
async def test_start_ignores_min_registrations(rig: ApiRig, ws_schema: Any) -> None:
    """B25a (O6, the owner, 1 Dec 2026): one registration of the two asked, its start passed while the engine
    was down. The drop starts LIVE: no POSTPONED, no refund, the entry fee kept, the limit room still used."""
    drop = await _drop(rig.engine, start_in=timedelta(seconds=-5), entry_fee_santim=FEE, min_registrations=2)
    (alice,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, entry_fee_santim=FEE)
    before = await _counters(rig.engine, alice.user_id)
    ledger_before = await _ledger_rows(rig.engine)
    outcome = await run_action(rig.engine, "start", drop)
    assert (outcome.result, outcome.detail) == ("DONE", "STARTED")
    row = await _row(rig.engine, drop)
    assert (row.status, row.funding_checked_at) == ("LIVE", None)
    async with rig.engine.connect() as conn:
        registration = (
            await conn.execute(
                text("SELECT status FROM registrations WHERE drop_id = :d AND user_id = :u"),
                {"d": drop, "u": alice.user_id},
            )
        ).scalar_one()
        refunds = (
            await conn.execute(text("SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_REFUND'"))
        ).scalar_one()
    assert (registration, refunds) == ("ACTIVE", 0)
    assert await _ledger_rows(rig.engine) == ledger_before
    assert await _counters(rig.engine, alice.user_id) == before  # the entry's limit room stays used
    (event,) = await _events(rig.engine, f"drop.{drop}")
    assert event["type"] == "started"
    _ws_valid(ws_schema, event, "started")
    assert not [e for e in await _events(rig.engine, "drops") if e["type"] == "drop.postponed"]
    assert [r.action for r in await _audit(rig.engine, drop)] == ["drop.started"]
    await _invariants_clean(rig.engine)


async def test_under_minimum_paid_drop_ends_no_winner_and_keeps_its_entries(rig: ApiRig) -> None:
    """B25a ledger-money NIT 5, built by B25d: a paid drop with one registration of the two asked starts,
    nobody bids, and it ends NO_WINNER keeping its entry fee: no refund, the registration ACTIVE, the balance
    and the limit room unchanged, every invariant clean. A refund of that fee is then refused by the database
    (0024: only a cancel refunds, O6)."""
    drop = await _drop(rig.engine, start_in=timedelta(minutes=-1), entry_fee_santim=FEE, min_registrations=2)
    (alice,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, entry_fee_santim=FEE)
    counters, ledger = await _counters(rig.engine, alice.user_id), await _ledger_rows(rig.engine)
    async with rig.engine.connect() as conn:
        balance = await get_balance(conn, alice.user_id)
    assert (await run_action(rig.engine, "start", drop)).detail == "STARTED"
    async with tx(rig.engine) as conn:  # its first reset ran out with no bid (moved back in SQL: no wait)
        await conn.execute(
            text(
                "UPDATE drops SET started_at = started_at - interval '10 minutes', "
                "time_floor_at = time_floor_at - interval '10 minutes', "
                "deadline_at = deadline_at - interval '10 minutes' WHERE id = :d"
            ),
            {"d": drop},
        )
    closed = await close_due(rig.engine, drop)
    assert (closed.closed, closed.status) == (True, "NO_WINNER")
    async with rig.engine.connect() as conn:
        registration = (
            await conn.execute(
                text(
                    "SELECT status, entry_ledger_entry_id, entry_fee_santim, registered_at "
                    "FROM registrations WHERE drop_id = :d AND user_id = :u"
                ),
                {"d": drop, "u": alice.user_id},
            )
        ).one()
        assert await get_balance(conn, alice.user_id) == balance
    # kept, not never paid: the entry fee was charged, and the registration is still ACTIVE
    assert (registration.status, registration.entry_fee_santim) == ("ACTIVE", FEE)
    assert registration.entry_ledger_entry_id is not None
    assert await _ledger_rows(rig.engine) == ledger  # no refund (nor anything else) booked
    assert await _counters(rig.engine, alice.user_id) == counters  # the entry's limit room stays used
    await _invariants_clean(rig.engine)
    with pytest.raises(DBAPIError) as refused:  # B25d: the database backs it (0024)
        async with tx(rig.engine) as conn:
            await refund_spend(
                conn,
                alice.user_id,
                Santim(int(registration.entry_fee_santim)),
                LedgerType.ENTRY_FEE_REFUND,
                RefType.REGISTRATION,
                drop,
                f"refund:{registration.entry_ledger_entry_id}",
                reverses=registration.entry_ledger_entry_id,
                charged_at=registration.registered_at,
            )
    assert sqlstate_of(refused.value) == "23514", refused.value
    assert "is booked only for a cancelled drop" in str(refused.value.orig)  # 0024's, not another guard's
    assert await _ledger_rows(rig.engine) == ledger


async def _session_headers(rig: ApiRig) -> dict[str, str]:
    session = await rig.consented_session()
    return rig.write_headers(session)


async def _counters(engine: AsyncEngine, user: uuid.UUID) -> dict[str, int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT period, spent_santim FROM spend_counters WHERE user_id = :u"), {"u": user}
        )
        return {str(p): int(s) for p, s in rows}


async def _ledger_rows(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text("SELECT count(*) FROM ledger_entries"))).scalar_one())


async def test_start_with_no_registrations(rig: ApiRig) -> None:
    """B25a: nobody joined a free drop that asked for three; it starts anyway, and joining stays open while
    it is live (ADR-019)."""
    drop = await _drop(rig.engine, start_in=timedelta(seconds=-1), entry_fee_santim=0, min_registrations=3)
    ledger_before = await _ledger_rows(rig.engine)
    assert (await run_action(rig.engine, "start", drop)).detail == "STARTED"
    assert await _status(rig.engine, drop) == "LIVE"
    assert await _ledger_rows(rig.engine) == ledger_before
    resp = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=await _session_headers(rig))
    assert resp.status_code == 201, resp.text
    await _invariants_clean(rig.engine)


async def test_due_work_has_no_gate(rig: ApiRig) -> None:
    """B25a: the sweep lists a SCHEDULED drop only at its start: a drop 10 minutes away (inside the old T−30
    window) with too few registrations has no item before then, and its start is its only one."""
    drop = await _drop(rig.engine, start_in=timedelta(minutes=10), entry_fee_santim=0, min_registrations=5)
    await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    async with rig.engine.connect() as conn:
        soon = await due_work(conn, timedelta(minutes=5))
        later = await due_work(conn, timedelta(minutes=11))
    assert [d for d in soon.items if d.drop_id == drop] == []
    start_at = (await _row(rig.engine, drop)).start_at
    assert [(d.action, d.at) for d in later.items if d.drop_id == drop] == [("start", start_at)]
    outcome = await run_action(rig.engine, "start", drop)
    assert (outcome.result, outcome.next_due) == ("NOT_DUE", start_at)
    row = await _row(rig.engine, drop)
    assert (row.status, row.funding_checked_at) == ("SCHEDULED", None)
    assert await _audit(rig.engine, drop) == []


# ------------------------------------------------------------------ start
async def test_start_at_start_at(rig: ApiRig, ws_schema: Any) -> None:
    drop = await _drop(rig.engine, start_in=timedelta(seconds=-1), entry_fee_santim=0, min_registrations=0)
    outcome = await run_action(rig.engine, "start", drop)
    assert (outcome.result, outcome.detail) == ("DONE", "STARTED")
    row = await _row(rig.engine, drop)
    phases = tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in row.phases)
    assert row.status == "LIVE" and row.started_at >= row.start_at
    assert row.deadline_at == from_ms(start_deadline(to_ms(row.started_at), phases))
    expected_h0 = h0(
        str(drop), iso_ms(row.start_at), tuple(Santim(int(f)) for f in row.fee_ladder_santim), phases
    )
    assert bytes(row.genesis_hash).hex() == expected_h0  # B06 hand-off: the start sets genesis_hash
    (event,) = await _events(rig.engine, f"drop.{drop}")
    assert event == {
        "type": "started",
        "dropId": str(drop),
        "seq": 0,
        "startedAt": iso_ms(row.started_at),
        "deadlineAt": iso_ms(row.deadline_at),
        "resetS": phases[0].reset_s,
    }
    _ws_valid(ws_schema, event, "started")
    (audit,) = await _audit(rig.engine, drop)  # B25a: no funding gate's row before it
    assert (audit.actor_type, audit.actor_id, audit.action) == ("ENGINE", None, "drop.started")
    assert audit.data["lateByMs"] == to_ms(row.started_at) - to_ms(row.start_at) >= 1000


async def test_no_start_before_start_at(rig: ApiRig) -> None:
    drop = await _drop(rig.engine, start_in=timedelta(minutes=20), min_registrations=0)
    outcome = await run_action(rig.engine, "start", drop)
    assert outcome.result == "NOT_DUE" and outcome.next_due == (await _row(rig.engine, drop)).start_at
    assert await _status(rig.engine, drop) == "SCHEDULED"


async def test_late_start_after_downtime(rig: ApiRig) -> None:
    """Plan D17: a start the engine missed happens late, and says how late (B25a: with no gate first, however
    few joined)."""
    drop = await _drop(rig.engine, start_in=timedelta(minutes=-7), entry_fee_santim=0, min_registrations=5)
    outcome = await run_action(rig.engine, "start", drop)
    assert outcome.detail == "STARTED" and outcome.drift_ms is not None and outcome.drift_ms >= 7 * 60_000


# ------------------------------------------------------------------ close
async def test_close_no_bids_no_winner_final_hash_is_genesis(rig: ApiRig, ws_schema: Any) -> None:
    drop = await live_drop(rig.engine, deadline_in=timedelta(seconds=-1))
    result = await close_due(rig.engine, drop)
    assert result.closed and result.status == "NO_WINNER"
    row = await _row(rig.engine, drop)
    assert row.status == "NO_WINNER" and row.closed_at == row.deadline_at
    (event,) = await _events(rig.engine, f"drop.{drop}")
    assert event["winnerHandle"] is None and event["totalBids"] == 0
    assert event["finalHash"] == bytes(row.genesis_hash).hex()
    _ws_valid(ws_schema, event, "closed")
    async with rig.engine.connect() as conn:
        assert (
            await conn.execute(text("SELECT count(*) FROM awards WHERE drop_id = :d"), {"d": drop})
        ).scalar_one() == 0


async def test_close_not_due_returns_the_deadline(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, deadline_in=timedelta(seconds=30))
    result = await close_due(rig.engine, drop)
    row = await _row(rig.engine, drop)
    assert (result.closed, result.status, result.deadline_at) == (False, "LIVE", row.deadline_at)
    assert row.status == "LIVE" and await _events(rig.engine, f"drop.{drop}") == []


async def test_no_close_at_max_duration(rig: ApiRig) -> None:
    """B26a (ADR-020, O4): no hard stop. A drop's stored `max_duration_s` (3 s here) caps nothing: the start
    gives the full 60 s reset, a bid buys a full reset, and the closer finds nothing due at the old stop."""
    drop = await _drop(
        rig.engine, start_in=timedelta(seconds=-1), phases=((0, 60),), max_duration_s=3, min_registrations=0
    )
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    await start_drop_now(rig.engine, drop)
    row = await _row(rig.engine, drop)
    assert row.deadline_at == row.started_at + timedelta(seconds=60)  # was capped at the 3 s stop
    resp = await post_bid(rig.client, a, drop, 1)
    assert resp.status_code == 201, resp.text
    accepted = datetime.fromisoformat(resp.json()["acceptedAt"])
    row = await _row(rig.engine, drop)
    assert row.deadline_at == accepted + timedelta(seconds=60) > row.started_at + timedelta(seconds=3)
    result = await close_due(rig.engine, drop)  # the closer, whenever it runs before the deadline
    assert (result.closed, result.status, result.deadline_at) == (False, "LIVE", row.deadline_at)


async def start_drop_now(engine: AsyncEngine, drop: uuid.UUID) -> None:
    async with tx(engine) as conn:
        outcome = await start_drop(conn, drop)
    assert outcome.detail == "STARTED", outcome


async def _closes(engine: AsyncEngine, drop: uuid.UUID) -> bool:
    return (await close_due(engine, drop)).closed or await _status(engine, drop) != "LIVE"


async def test_bid_extends_the_deadline_closer_rearms(rig: ApiRig, clean_db: DbUrls) -> None:
    # B13a (review M-a): 5 s, not 2 s: the setup and the engine's boot come before the bid, which goes with
    # 1.2 s left; with 2 s they had 0.8 s
    drop = await live_drop(rig.engine, phases=SHORT, deadline_in=timedelta(seconds=5))
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    first = (await _row(rig.engine, drop)).deadline_at
    async with running_engine(clean_db):
        await wait_until(
            lambda: _deadline_close(rig.engine, drop, first), within=5, what="close to the deadline"
        )
        resp = await post_bid(rig.client, a, drop, 1)
        assert resp.status_code == 201
        await wait_until(lambda: _is(rig.engine, drop, "AWARDED"), within=10, what="the close after the bid")
    row = await _row(rig.engine, drop)
    assert row.deadline_at > first and row.closed_at == row.deadline_at


async def _deadline_close(engine: AsyncEngine, drop: uuid.UUID, deadline: Any) -> bool:
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    return to_ms(deadline) - to_ms(now) < 1200


async def test_sweeper_closes_overdue_drops(rig: ApiRig, clean_db: DbUrls) -> None:
    drops = [await live_drop(rig.engine, deadline_in=timedelta(seconds=-s)) for s in (1, 30, 3600)]
    async with running_engine(clean_db):

        async def all_closed() -> bool:
            return all([await _status(rig.engine, d) == "NO_WINNER" for d in drops])

        await wait_until(all_closed, within=5, what="the sweep")
    for d in drops:
        row = await _row(rig.engine, d)
        assert row.closed_at == row.deadline_at  # however overdue: closed_at = deadline_at


async def test_every_transition_audited(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await _drop(
        rig.engine, start_in=timedelta(seconds=1), phases=SHORT, entry_fee_santim=0, min_registrations=0
    )
    async with running_engine(clean_db) as eng:
        await wait_until(
            lambda: _is(rig.engine, drop, "NO_WINNER"), within=20, what="start and close"
        )  # ~3 s planned
    audit = await _audit(rig.engine, drop)
    assert [(r.actor_type, r.action) for r in audit] == [
        ("ENGINE", "drop.started"),
        ("ENGINE", "drop.closed"),
    ]
    assert all(r.data["engineId"] == str(eng.engine_id) for r in audit)
    async with snapshot(rig.engine) as conn:
        assert await verify_chain(conn) == []


# ------------------------------------------------------------------ phase.soon (PRD §4.3)
async def _phase_soons(engine: AsyncEngine, drop: uuid.UUID) -> list[Any]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT payload, created_at FROM outbox WHERE topic = :t AND payload->>'type' = 'phase.soon' "
                "ORDER BY id"
            ),
            {"t": f"drop.{drop}"},
        )
        return list(rows)


async def test_phase_soon_60s_before_boundary(rig: ApiRig, clean_db: DbUrls, ws_schema: Any) -> None:
    # live 18:59 (started 1139 s ago): heating starts at 20:00, 61 s from now; due 60 s before it
    drop = await live_drop(rig.engine, started_ago=timedelta(seconds=1139), deadline_in=timedelta(minutes=5))
    boundary = to_ms((await _row(rig.engine, drop)).started_at) + 1_200_000
    async with running_engine(clean_db):

        async def announced() -> bool:
            return len(await _phase_soons(rig.engine, drop)) == 1

        await wait_until(announced, within=10, what="phase.soon")
    ((payload, created_at),) = await _phase_soons(rig.engine, drop)
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    assert payload == {
        "type": "phase.soon",
        "dropId": str(drop),
        "seq": 0,
        "nextPhaseIndex": 1,
        "at": iso_ms(from_ms(boundary)),
        "newResetS": 180,
    }
    _ws_valid(ws_schema, payload, "phase.soon")
    lead = boundary - to_ms(created_at)
    assert 60_000 - 1_500 <= lead <= 60_000, lead  # 60 s ahead, within a tick
    assert (await _row(rig.engine, drop)).phase_soon_index == 1


async def test_phase_soon_once_per_boundary(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await live_drop(rig.engine, started_ago=timedelta(seconds=1150), deadline_in=timedelta(minutes=5))
    async with running_engine(clean_db), running_engine(clean_db):  # two engines, both acting
        await wait_until(lambda: _announced(rig.engine, drop), within=10, what="phase.soon")
        await asyncio.sleep(1.0)  # both kept ticking
    assert len(await _phase_soons(rig.engine, drop)) == 1


async def _announced(engine: AsyncEngine, drop: uuid.UUID) -> bool:
    return len(await _phase_soons(engine, drop)) >= 1


async def test_phase_soon_again_after_a_resume_moves_the_boundary(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, started_ago=timedelta(seconds=1170), deadline_in=timedelta(minutes=5))
    assert (await run_action(rig.engine, "phase_soon", drop)).result == "DONE"  # 30 s before 20:00
    await rig.two_admins(drop, "pause")
    async with tx(rig.engine) as conn:  # paused for 5 minutes
        await conn.execute(
            text(
                "UPDATE drops SET started_at = started_at - interval '5 minutes', "
                "paused_at = paused_at - interval '5 minutes', deadline_at = deadline_at - interval '5 "
                "minutes' "
                "WHERE id = :d"
            ),
            {"d": drop},
        )
    assert (await run_action(rig.engine, "phase_soon", drop)).result == "NOTHING"  # nothing while paused
    await rig.two_admins(drop, "resume")
    row = await _row(rig.engine, drop)
    assert row.phase_soon_index == 0  # lowered by the resume: the boundary moved
    assert (await run_action(rig.engine, "phase_soon", drop)).result == "DONE"
    first, second = await _phase_soons(rig.engine, drop)
    at = [p["at"] if isinstance(p, dict) else json.loads(p)["at"] for p, _ in (first, second)]
    moved = to_ms(row.started_at) + row.paused_total_ms + 1_200_000
    assert at[1] == iso_ms(from_ms(moved)) and at[1] > at[0]


async def test_phase_soon_past_three_hours(rig: ApiRig) -> None:
    """B26a (ADR-020): no safety stop hides a boundary. A phase from 4 h of live time is announced 60 s ahead
    (before B26a, 0001's 3 h stop made it "NOTHING")."""
    drop = await live_drop(
        rig.engine,
        phases=((0, 300), (14_400, 60)),
        started_ago=timedelta(hours=4) - timedelta(seconds=30),
        deadline_in=timedelta(minutes=5),
    )
    assert (await run_action(rig.engine, "phase_soon", drop)).result == "DONE"
    ((payload, _),) = await _phase_soons(rig.engine, drop)
    event = payload if isinstance(payload, dict) else json.loads(payload)
    row = await _row(rig.engine, drop)
    assert (event["nextPhaseIndex"], event["newResetS"]) == (1, 60)
    assert event["at"] == iso_ms(row.started_at + timedelta(hours=4))
