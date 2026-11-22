"""The read functions the live gateway uses (B08), run as `drop_readonly` like the gateway (plan D14).

`drops.live_view`, `bids.recent_bids`, `users.public_identities` / `active_user_ids` and
`auth.live_sessions`: each through its module's interface, on the read-only role, with the REST rules.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth.interface import live_sessions
from app.modules.bids.interface import RECENT_LIMIT, recent_bids
from app.modules.drops.interface import live_view
from app.modules.users.interface import active_user_ids, public_identities
from app.shared.db import db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    api, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, rate_limit_bid_interval_ms=1
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)


async def _bidders(rig: ApiRig, drop: uuid.UUID | None, n: int, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, n, **kwargs)


async def test_live_view_of_a_live_drop(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=1000, started_ago=timedelta(minutes=3))
    async with snapshot(readonly_engine) as conn:
        view = await live_view(conn, drop)
    assert view is not None
    assert (view.id, view.status, view.last_seq, view.leader_user_id) == (drop, "LIVE", 0, None)
    assert view.entry_fee_santim == 1000 and view.max_spend_santim == 1000 + sum(view.ladder)
    assert view.started_at is not None and view.deadline_at is not None and view.paused_at is None
    assert view.paused_total_ms == 0 and view.closed_at is None
    assert view.now.microsecond % 1000 == 0 and view.now >= view.started_at  # the DB clock, ms-aligned


async def test_live_view_hides_what_rest_hides(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    async with tx(rig.engine) as conn:
        product = await insert_product(conn)
        draft, _ = await insert_drop(conn, product, status="DRAFT")
        bare = await insert_product(conn, images=[])
        no_image, _ = await insert_drop(conn, bare)
    async with snapshot(readonly_engine) as conn:
        assert await live_view(conn, draft) is None
        assert await live_view(conn, no_image) is None
        assert await live_view(conn, uuid.uuid4()) is None


async def test_recent_bids_oldest_first(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    drop = await live_drop(rig.engine)
    a, b = await _bidders(rig, drop, 2)
    for number, bidder in [(1, a), (1, b), (2, a)]:
        assert (await post_bid(rig.client, bidder, drop, number)).status_code == 201
    async with snapshot(readonly_engine) as conn:
        bids = await recent_bids(conn, drop)
        two = await recent_bids(conn, drop, limit=2)
    assert [(x.seq, x.user_id, x.handle) for x in bids] == [
        (1, a.user_id, a.handle),
        (2, b.user_id, b.handle),
        (3, a.user_id, a.handle),
    ]
    assert [x.seq for x in two] == [2, 3]
    assert bids[0].accepted_at < bids[2].accepted_at


@pytest.mark.parametrize("limit", [0, RECENT_LIMIT + 1])
async def test_recent_bids_limit_is_bounded(readonly_engine: AsyncEngine, limit: int) -> None:
    async with snapshot(readonly_engine) as conn:
        with pytest.raises(ValueError, match="limit"):
            await recent_bids(conn, uuid.uuid4(), limit=limit)


async def test_public_identities_follow_the_current_opt_in(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    (hidden,) = await _bidders(rig, None, 1, prefix="Hidden")
    (shown,) = await _bidders(rig, None, 1, prefix="Shown", show_masked_phone=True)
    async with snapshot(readonly_engine) as conn:
        got = await public_identities(conn, [hidden.user_id, shown.user_id, uuid.uuid4(), shown.user_id])
        assert await public_identities(conn, []) == {}
    assert set(got) == {hidden.user_id, shown.user_id}  # unknown ids are left out
    assert got[hidden.user_id].phone_mask is None and got[hidden.user_id].handle == hidden.handle
    mask = got[shown.user_id].phone_mask
    assert mask is not None and mask.startswith("+251 9•• ••• •") and len(mask) == len("+251 9•• ••• •42")
    async with tx(rig.engine) as conn:  # opting out hides the number from the next read
        await conn.execute(
            text("UPDATE users SET show_masked_phone = false WHERE id = :u"), {"u": shown.user_id}
        )
    async with snapshot(readonly_engine) as conn:
        assert (await public_identities(conn, [shown.user_id]))[shown.user_id].phone_mask is None


async def test_active_user_ids(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    a, b = await _bidders(rig, None, 2)
    async with tx(rig.engine) as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": b.user_id})
    async with snapshot(readonly_engine) as conn:
        assert await active_user_ids(conn, [a.user_id, b.user_id, uuid.uuid4()]) == {a.user_id}
        assert await active_user_ids(conn, []) == set()


async def _sessions(rig: ApiRig, users: list[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    async with rig.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT id, user_id FROM auth_sessions WHERE user_id = ANY(:u)"), {"u": users}
        )
        return {r.user_id: r.id for r in rows}


async def test_live_sessions(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    live, revoked, aged, suspended = await _bidders(rig, None, 4)
    sid = await _sessions(rig, [b.user_id for b in (live, revoked, aged, suspended)])
    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        await conn.execute(
            text("UPDATE auth_sessions SET revoked_at = :now, revoke_reason = 'LOGOUT' WHERE id = :s"),
            {"now": now, "s": sid[revoked.user_id]},
        )
        await conn.execute(
            text("UPDATE auth_sessions SET created_at = :t WHERE id = :s"),
            {"t": now - timedelta(seconds=rig.settings.session_max_age_s + 1), "s": sid[aged.user_id]},
        )
        await conn.execute(
            text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": suspended.user_id}
        )
    pairs = [(sid[b.user_id], b.user_id) for b in (live, revoked, aged, suspended)]
    pairs.append((sid[live.user_id], revoked.user_id))  # a session presented with someone else's user id
    async with snapshot(readonly_engine) as conn:
        got = await live_sessions(conn, pairs, max_age_s=rig.settings.session_max_age_s)
        assert await live_sessions(conn, [], max_age_s=60) == set()
    assert got == {sid[live.user_id]}


async def test_the_readonly_role_cannot_write(readonly_engine: AsyncEngine) -> None:
    """The gateway's role (plan D14): a compromised gateway can't write anything."""
    with pytest.raises(DBAPIError, match="permission denied"):
        async with tx(readonly_engine) as conn:
            await conn.execute(text("INSERT INTO outbox (topic, payload) VALUES ('drops', '{}')"))
