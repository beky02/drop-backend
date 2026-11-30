"""B23c: migration 0022 (plan §5, criterion 11). At head on the test database, as the app role: the two
CHECKs, the set-once trigger, the consent changing freely, and `drop_readonly` kept off `public_photo_url`.
On the migration database: the upgrade over an existing award, the grants, and the downgrade back to 0021
with 0011's `guard_award()` untouched throughout.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._claims import Awarded, awarded_drop, claims_rig, superuser_sql
from tests._db import DbUrls, alembic_config
from tests._keys import KeySet

pytestmark = pytest.mark.slow

BEFORE = "0021_me_stats"
PHOTO = "0022_delivery_photo"
PUBLIC = "https://media.drop.test/public/delivery.jpg"
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

_GUARD_AWARD = "SELECT pg_get_functiondef('public.guard_award()'::regprocedure)"
_AWARD_COLUMNS = (
    "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
    "AND table_name = 'awards' "
)
_COLUMNS = _AWARD_COLUMNS
_READONLY_COLUMNS = (
    _AWARD_COLUMNS
    + "AND has_column_privilege('drop_readonly', 'public.awards', column_name, 'SELECT') ORDER BY column_name"
)
_READONLY_TABLE = "SELECT has_table_privilege('drop_readonly', 'public.awards', 'SELECT')"
_PHOTO_OBJECTS = (
    "SELECT (SELECT count(*) FROM pg_trigger WHERE tgname = 'awards_public_photo_guard') + "
    "(SELECT count(*) FROM pg_proc WHERE proname = 'guard_public_photo') + "
    "(SELECT count(*) FROM pg_constraint WHERE conname IN "
    "('awards_public_photo_url', 'awards_public_photo_fulfilled'))"
)


# ---------------------------------------------------------------- at head, as the app role
@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


@pytest.fixture
async def won(rig: ApiRig) -> Awarded:
    return await awarded_drop(rig, losers=0, prefix="Photo")


async def _fulfilled(clean_db: DbUrls, won: Awarded) -> None:
    """The award FULFILLED as the superuser (no flow is needed for the column rules)."""
    await superuser_sql(
        clean_db.admin,
        "UPDATE awards SET fulfilment_status = 'FULFILLED' WHERE drop_id = :d",
        {"d": won.drop_id},
    )


async def _app_sql(rig: ApiRig, statement: str, params: dict[str, Any]) -> None:
    async with rig.engine.begin() as conn:
        await conn.execute(text(statement), params)


async def _refused(rig: ApiRig, statement: str, params: dict[str, Any], match: str) -> None:
    with pytest.raises(DBAPIError) as caught:
        await _app_sql(rig, statement, params)
    assert getattr(caught.value.orig, "sqlstate", None) == "23514", caught.value
    assert match in str(caught.value.orig)


_SET_URL = "UPDATE awards SET public_photo_url = :u WHERE drop_id = :d"


async def test_a_public_photo_only_on_a_fulfilled_award(rig: ApiRig, won: Awarded) -> None:
    """A forfeited or undelivered win never holds a photo (`awards_public_photo_fulfilled`)."""
    await _refused(rig, _SET_URL, {"u": PUBLIC, "d": won.drop_id}, "awards_public_photo_fulfilled")


@pytest.mark.parametrize(
    "url", ["http://media.drop.test/p.jpg", "https://media.drop.test/a b.jpg", "https://m/" + "a" * 491]
)
async def test_a_public_photo_is_https_and_at_most_500(
    rig: ApiRig, won: Awarded, clean_db: DbUrls, url: str
) -> None:
    await _fulfilled(clean_db, won)
    await _refused(rig, _SET_URL, {"u": url, "d": won.drop_id}, "awards_public_photo_url")


@pytest.mark.parametrize("then", [f"{PUBLIC}?v=2", None])
async def test_a_public_photo_is_set_once(
    rig: ApiRig, won: Awarded, clean_db: DbUrls, then: str | None
) -> None:
    await _fulfilled(clean_db, won)
    await _app_sql(rig, _SET_URL, {"u": PUBLIC, "d": won.drop_id})  # from NULL: allowed
    await _refused(rig, _SET_URL, {"u": then, "d": won.drop_id}, "public delivery photo never changes")


async def test_the_consent_changes_freely(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    """The trigger's `WHEN` leaves the consent (and every other update) alone, the photo set or not."""
    toggle = "UPDATE awards SET show_delivery_photo = NOT show_delivery_photo WHERE drop_id = :d"
    for _ in range(2):
        await _app_sql(rig, toggle, {"d": won.drop_id})
    await _fulfilled(clean_db, won)
    await _app_sql(rig, _SET_URL, {"u": PUBLIC, "d": won.drop_id})
    await _app_sql(rig, toggle, {"d": won.drop_id})
    await _app_sql(rig, _SET_URL, {"u": PUBLIC, "d": won.drop_id})  # the same value: not a change


async def test_readonly_never_reads_the_photo_url(won: Awarded, readonly_engine: AsyncEngine) -> None:
    """Plan D6: `drop_readonly` reads the `awards` columns it uses, never `public_photo_url` (as
    `prize_claims`' `proof`) nor the unused `delivery` / `proof` (security review NIT)."""
    async with readonly_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT count(*) AS n, bool_or(show_delivery_photo) AS shown, "
                    "min(fulfilment_status) AS s FROM awards WHERE drop_id = :d"
                ),
                {"d": won.drop_id},
            )
        ).one()
        assert (row.n, row.shown, row.s) == (1, False, "UNCLAIMED")
    for column in ("public_photo_url", "proof", "delivery"):
        async with readonly_engine.connect() as conn:
            with pytest.raises(DBAPIError) as caught:
                await conn.execute(text(f"SELECT {column} FROM awards"))  # a fixed name from this test
        assert getattr(caught.value.orig, "sqlstate", None) == "42501"  # insufficient_privilege


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            # the award stands alone: no drop, user or bid (FKs and triggers are off under `replica`)
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def test_upgrade_over_an_award_and_downgrade(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        guard_0011 = _admin(db_urls, _GUARD_AWARD)
        drop = uuid7()
        _admin(
            db_urls,
            "INSERT INTO awards (drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline) "
            "VALUES (:d, :u, :b, :t, :deadline)",
            {"d": drop, "u": uuid.uuid4(), "b": uuid7(), "t": T0, "deadline": T0 + timedelta(days=14)},
        )
        command.upgrade(cfg, PHOTO)
        assert _admin(db_urls, "SELECT show_delivery_photo, public_photo_url FROM awards") == [(False, None)]
        assert _admin(db_urls, _READONLY_TABLE) == [(False,)]
        readable = [name for (name,) in _admin(db_urls, _READONLY_COLUMNS)]
        everything = {name for (name,) in _admin(db_urls, _COLUMNS)}
        assert set(readable) == everything - {"public_photo_url", "delivery", "proof"}
        assert _admin(db_urls, _PHOTO_OBJECTS) == [(4,)]
        assert _admin(db_urls, _GUARD_AWARD) == guard_0011  # 0011's guard left exactly as it is

        command.downgrade(cfg, BEFORE)
        columns = {name for (name,) in _admin(db_urls, _COLUMNS)}
        assert not {"show_delivery_photo", "public_photo_url"} & columns
        assert _admin(db_urls, _READONLY_TABLE) == [(True,)]
        assert _admin(db_urls, _PHOTO_OBJECTS) == [(0,)]
        assert _admin(db_urls, _GUARD_AWARD) == guard_0011
        assert _admin(db_urls, "SELECT drop_id FROM awards") == [(drop,)]  # the award kept
        command.upgrade(cfg, "head")  # and up again over it
        assert _admin(db_urls, "SELECT show_delivery_photo FROM awards") == [(False,)]
    finally:
        _admin(db_urls, "DELETE FROM awards")
        command.downgrade(cfg, "base")
