"""B11's nightly invariants, as `drop_readonly` in one snapshot: `daily_root_mismatch` (a published day still
recomputes, still lists exactly the drops that ended that day, each still at its head) and `genesis_mismatch`
(a genesis hash is `h0` of the drop's frozen terms). Tampering is done as the superuser with the triggers off:
nothing the app role can do reaches these rows."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.limits import addis_date
from app.core.reports import addis_day_bounds
from app.modules.invariants.interface import Violation, check_all
from app.modules.public_log.interface import PUBLISH_DELAY, publish_daily_roots
from app.shared.db import db_now_ms, snapshot
from tests._api import ApiRig
from tests._claims import superuser_sql
from tests._db import DbUrls
from tests._keys import KeySet
from tests._public_log import log_rig, no_winner_drop, ran_drop

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _kinds(engine: AsyncEngine) -> dict[str, Violation]:
    async with snapshot(engine) as conn:
        return {v.kind: v for v in await check_all(conn)}


async def _published_today(rig: ApiRig) -> str:
    async with rig.engine.connect() as conn:
        today = addis_date(await db_now_ms(conn))
    run = await publish_daily_roots(
        rig.engine, now=addis_day_bounds(today)[1] + PUBLISH_DELAY + timedelta(seconds=1)
    )
    assert run.published == (today,)
    return today.isoformat()


async def test_published_roots_are_clean(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    await ran_drop(rig, bidders=2, bids=3)
    await no_winner_drop(rig)
    await _published_today(rig)
    found = await _kinds(readonly_engine)
    assert "daily_root_mismatch" not in found and "genesis_mismatch" not in found, found


@pytest.mark.parametrize(
    ("what", "sql"),
    [
        ("root", "UPDATE daily_roots SET root_hash = sha256('forged'::bytea)"),
        ("count", "UPDATE daily_roots SET drop_count = drop_count + 1"),
        ("listed hash", "UPDATE daily_root_drops SET final_hash = sha256('forged'::bytea)"),
        ("drop head", "UPDATE drops SET last_bid_hash = sha256('forged'::bytea) WHERE last_seq > 0"),
        (
            "left out",
            "DELETE FROM daily_root_drops WHERE drop_id = (SELECT id FROM drops WHERE last_seq = 0 LIMIT 1)",
        ),
    ],
)
async def test_daily_root_mismatch_detected(
    rig: ApiRig, clean_db: DbUrls, readonly_engine: AsyncEngine, what: str, sql: str
) -> None:
    await ran_drop(rig, bidders=2, bids=2)
    await no_winner_drop(rig)
    day = await _published_today(rig)
    await superuser_sql(clean_db.admin, sql)
    found = await _kinds(readonly_engine)
    assert found["daily_root_mismatch"].sample_ids == (day,), what


async def test_a_drop_ending_into_a_published_day_is_detected(
    rig: ApiRig, clean_db: DbUrls, readonly_engine: AsyncEngine
) -> None:
    await no_winner_drop(rig)
    day = await _published_today(rig)
    late = await no_winner_drop(rig)  # closed after the root was published, so in no root yet
    await superuser_sql(  # …and its close time inside the published day
        clean_db.admin,
        "UPDATE drops SET closed_at = (SELECT min(ended_at) FROM daily_root_drops), "
        "deadline_at = (SELECT min(ended_at) FROM daily_root_drops) WHERE id = :d",
        {"d": late},
    )
    assert (await _kinds(readonly_engine))["daily_root_mismatch"].sample_ids == (day,)


async def test_genesis_mismatch_detected(rig: ApiRig, clean_db: DbUrls, readonly_engine: AsyncEngine) -> None:
    drop = await no_winner_drop(rig)
    assert "genesis_mismatch" not in await _kinds(readonly_engine)
    await superuser_sql(
        clean_db.admin,
        "UPDATE drops SET genesis_hash = sha256('other terms'::bytea) WHERE id = :d",
        {"d": drop},
    )
    assert (await _kinds(readonly_engine))["genesis_mismatch"].sample_ids == (str(drop),)
