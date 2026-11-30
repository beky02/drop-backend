"""B22a (concurrency-clock review MINOR-3): the inbox never waits on, nor holds up, the bid path.

- **The OUTBID pass ignores the bid path's locks:** with the drop, its registrations, its players' rows and
  wallets held `FOR UPDATE` by another transaction (what a bid or a close holds), a pass still reads the bids
  and writes its rows. Had it waited on any of them, `tx()`'s 2 s `lock_timeout` would have failed the drop
  (`failed == 1`).
- **A bid commits while a pass holds its rows:** a transaction doing the pass's work (its progress row `FOR
  UPDATE`, an OUTBID upsert, the advance) stays open while the next bid of that drop is placed: 201. With a
  foreign key to `drops` the upsert would hold the drop `FOR KEY SHARE` and the bid's `FOR UPDATE` would
  queue.
- **An overlapping pass skips a drop being read** (`SKIP LOCKED`), at once and without failing.
- **No foreign key** on either inbox table (0019, plan D4).
- **B22f: a claim change and a demo credit write their rows past the bid path** (CLAIM_UPDATE, DEMO_CREDIT, in
  their own transactions): with a running drop, its registrations and its players' wallets held `FOR UPDATE`
  and an uncommitted OUTBID of the same player, the winner's claim and an admin's credit to them both answer
  200 (a wait would be the server's 2 s lock timeout: 503). The credit locks the player's own wallet, as any
  credit does; the inbox insert waits on nothing.

No clock read or deadline here (B13a): a wait would show as a lock timeout on the server (2 s), not as a timed
test.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text

from app.modules.notifications import inbox_repo
from app.modules.notifications.interface import outbid_pass
from app.shared.db import tx
from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._claims import awarded_drop, claim, claims_rig
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _bid(rig: ApiRig, who: Bidder, drop: uuid.UUID, number: int) -> None:
    resp = await post_bid(rig.client, who, drop, number)
    assert resp.status_code == 201, resp.text


async def _outbids(rig: ApiRig, drop: uuid.UUID) -> dict[uuid.UUID, int]:
    async with rig.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT user_id, seq FROM inbox_notifications WHERE drop_id = :d AND type = 'OUTBID'"),
            {"d": drop},
        )
        return {r.user_id: int(r.seq) for r in rows}


async def test_the_pass_never_waits_on_the_bid_paths_locks(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    players = [a.user_id, b.user_id]
    async with rig.engine.connect() as holder, holder.begin():
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        await holder.execute(text("SELECT 1 FROM registrations WHERE drop_id = :d FOR UPDATE"), {"d": drop})
        await holder.execute(text("SELECT 1 FROM users WHERE id = ANY(:u) FOR UPDATE"), {"u": players})
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = ANY(:u) FOR UPDATE"), {"u": players})
        result = await outbid_pass(rig.engine)
        assert (result.drops, result.written, result.failed) == (1, 1, 0)
    assert await _outbids(rig, drop) == {a.user_id: 2}


async def test_a_bid_commits_while_a_pass_holds_its_rows(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    async with tx(rig.engine) as conn:
        await inbox_repo.start_progress(conn, drop)
    async with rig.engine.connect() as holder, holder.begin():
        assert await inbox_repo.lock_progress(holder, drop) == 0
        row = inbox_repo.NewNotice(
            uuid7(), a.user_id, drop, "OUTBID", drop, {"handle": b.handle, "nextFeeSantim": 300}, 2
        )
        assert await inbox_repo.upsert_outbids(holder, drop, [row]) == 1
        await inbox_repo.advance(holder, drop, 2)
        await _bid(rig, a, drop, 2)  # the bid takes the drop FOR UPDATE: nothing of the pass's is in its way
    assert await _outbids(rig, drop) == {a.user_id: 2}


async def test_an_overlapping_pass_skips_a_drop_being_read(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    async with tx(rig.engine) as conn:
        await inbox_repo.start_progress(conn, drop)
    async with rig.engine.connect() as holder, holder.begin():
        assert await inbox_repo.lock_progress(holder, drop) == 0  # another pass is reading this drop
        skipped = await outbid_pass(rig.engine)
        assert (skipped.drops, skipped.written, skipped.failed) == (0, 0, 0)
    after = await outbid_pass(rig.engine)
    assert (after.drops, after.written, after.failed) == (1, 1, 0)


async def test_the_inbox_tables_have_no_foreign_keys(rig: ApiRig) -> None:
    async with rig.engine.connect() as conn:
        found = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND conrelid IN "
                    "('inbox_notifications'::regclass, 'inbox_outbid_progress'::regclass)"
                )
            )
        ).scalar_one()
    assert found == 0


async def test_claim_and_credit_rows_never_wait_on_the_bid_path(rig: ApiRig) -> None:
    won = await awarded_drop(rig, losers=0)
    winner = won.winner.user_id
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2, prefix="Live")
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    players = [a.user_id, b.user_id]
    async with rig.engine.connect() as holder, holder.begin():
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        await holder.execute(text("SELECT 1 FROM registrations WHERE drop_id = :d FOR UPDATE"), {"d": drop})
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = ANY(:u) FOR UPDATE"), {"u": players})
        outbid = inbox_repo.NewNotice(
            uuid7(), winner, drop, "OUTBID", drop, {"handle": b.handle, "nextFeeSantim": 300}, 2
        )
        assert await inbox_repo.upsert_outbids(holder, drop, [outbid]) == 1  # uncommitted, the same player
        assert (await claim(rig, won)).status_code == 200
        credit = await rig.client.post(
            f"/v1/admin/users/{winner}/test-credit",
            json={"amountSantim": 1000, "reason": "demo account for the pilot"},
            headers=rig.admin_headers(),
        )
        assert credit.status_code == 200, credit.text
    async with rig.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT type, params FROM inbox_notifications WHERE user_id = :u ORDER BY type"),
            {"u": winner},
        )
        assert [(r.type, r.params) for r in rows] == [
            ("CLAIM_UPDATE", {"status": "DETAILS_CONFIRMED"}),
            ("DEMO_CREDIT", {"amountSantim": 1000}),
            ("OUTBID", {"handle": b.handle, "nextFeeSantim": 300}),
        ]
