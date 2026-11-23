"""B10: a claim racing the 14-day job at the deadline. Both take the drop's lock first (drop → award → claim)
and decide on the DB clock under it, so exactly one wins: a 200 claim and no forfeit, or a forfeit and a 409.
Never both, never a claim on a forfeited award."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text

from app.modules.claims.interface import forfeit_expired
from tests._api import ApiRig
from tests._claims import awarded_drop, claim, claims_rig, superuser_sql
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def test_forfeit_vs_claim_race(rig: ApiRig, clean_db: DbUrls) -> None:
    outcomes: set[str] = set()
    for _ in range(6):
        won = await awarded_drop(rig, losers=0)
        ms = random.randint(0, 40)  # noqa: S311 - test timing, not security
        await superuser_sql(
            clean_db.admin,
            "UPDATE awards SET claim_deadline = clock_timestamp() + make_interval(secs => :s) "
            "WHERE drop_id = :d",
            {"d": won.drop_id, "s": ms / 1000},
        )

        async def job() -> int:
            total = 0
            for _ in range(10):
                total += await forfeit_expired(rig.engine)
                await asyncio.sleep(0.01)
            return total

        resp, forfeited = await asyncio.gather(claim(rig, won), job())
        async with rig.engine.connect() as conn:
            award = (
                await conn.execute(
                    text("SELECT fulfilment_status FROM awards WHERE drop_id = :d"), {"d": won.drop_id}
                )
            ).scalar_one()
            drop = (
                await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": won.drop_id})
            ).scalar_one()
        if resp.status_code == 200:
            assert (forfeited, award, drop) == (0, "CLAIMED", "AWARDED")
            outcomes.add("claimed")
        else:
            assert resp.status_code == 409, resp.text
            assert (forfeited, award, drop) == (1, "FORFEITED", "FORFEITED")
            outcomes.add("forfeited")
    assert outcomes  # each round is one or the other (which one depends on timing)
