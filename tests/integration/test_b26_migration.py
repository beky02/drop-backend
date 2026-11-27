"""B26a: migration 0016 (plan §2 criterion 9, §4): the hard-stop CHECK on `drops` is gone, `max_duration_s` is
kept (stored, unused, commented). At head on the test database; the downgrade and the refusal on the migration
database."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared.db import tx
from app.shared.ids import uuid7
from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

BEFORE = "0015_drop_codes_catalogue"
NO_STOP = "0016_no_hard_stop"
STARTED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
# started_at + max_duration_s (1 h) + paused_total_ms (1.5 s): the old stop
OLD_STOP = STARTED + timedelta(hours=1, milliseconds=1500)

_HARD_STOP_CHECKS = (
    "SELECT conname, convalidated FROM pg_constraint WHERE conrelid = 'public.drops'::regclass "
    "AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%max_duration_s%' "
    "AND pg_get_constraintdef(oid) LIKE '%deadline_at%'"
)
_PRODUCT = (
    "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, images) "
    "VALUES (:id, 'p', '{}', 'NEW', 1, '{}', 1, ARRAY['https://cdn.drop.example/p.webp'])"
)
_LIVE_DROP = (
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "max_duration_s, min_registrations, started_at, deadline_at, paused_total_ms) VALUES (:id, :p, 'LIVE', "
    "'2026-12-01T10:00:00Z', '2026-12-01T12:00:00Z', '{200}', '[]', 3600, 0, '2026-12-01T12:00:00Z', "
    ":deadline, 1500)"
)


async def _live_drop(engine: AsyncEngine, deadline: datetime) -> uuid.UUID:
    async with tx(engine) as conn:
        product, drop = uuid7(), uuid7()
        await conn.execute(text(_PRODUCT), {"id": product})
        await conn.execute(text(_LIVE_DROP), {"id": drop, "p": product, "deadline": deadline})
    return drop


# ---------------------------------------------------------------- at head
async def test_a_deadline_past_the_old_stop_is_stored(app_engine: AsyncEngine) -> None:
    """O4: no safety stop. Before 0016 the CHECK refused 1 ms past the stop (test_ledger_constraints)."""
    drop = await _live_drop(app_engine, OLD_STOP + timedelta(milliseconds=1))
    later = OLD_STOP + timedelta(days=1)
    async with tx(app_engine) as conn:  # a bid's UPDATE past it too (the engine's and the bid path's write)
        await conn.execute(text("UPDATE drops SET deadline_at = :d WHERE id = :i"), {"d": later, "i": drop})
        stored = (
            await conn.execute(text("SELECT deadline_at FROM drops WHERE id = :i"), {"i": drop})
        ).scalar_one()
    assert stored == later


async def test_no_check_on_drops_names_the_stop(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(_HARD_STOP_CHECKS))).all() == []
        defs = (
            (
                await conn.execute(
                    text(
                        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                        "WHERE conrelid = 'public.drops'::regclass AND contype = 'c' "
                        "AND pg_get_constraintdef(oid) LIKE '%max_duration_s%'"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert defs == ["CHECK ((max_duration_s > 0))"]  # the column's own CHECK stays


async def test_max_duration_s_is_kept_and_commented(app_engine: AsyncEngine) -> None:
    """Plan D1: NOT NULL DEFAULT 10800, stored and unused until B26b serves null."""
    async with app_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT is_nullable, column_default, "
                    "col_description('public.drops'::regclass, ordinal_position::int) AS note "
                    "FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'drops' "
                    "AND column_name = 'max_duration_s'"
                )
            )
        ).one()
    assert (row.is_nullable, row.column_default) == ("NO", "10800")
    assert row.note.startswith("unused since 0016 (B26, ADR-020): no hard stop")


async def test_a_short_deadline_is_still_written(app_engine: AsyncEngine) -> None:
    """Nothing else changed: a deadline before the old stop is as fine as before."""
    drop = await _live_drop(app_engine, OLD_STOP - timedelta(minutes=30))
    async with app_engine.connect() as conn:
        assert (
            await conn.execute(text("SELECT count(*) FROM drops WHERE id = :i"), {"i": drop})
        ).scalar_one() == 1


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def _insert_live(urls: DbUrls, deadline: datetime) -> None:
    product = uuid7()
    _admin(urls, _PRODUCT, {"id": product})
    _admin(urls, _LIVE_DROP, {"id": uuid7(), "p": product, "deadline": deadline})


def test_downgrade_readds_the_check_not_valid_and_upgrade_drops_it(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, NO_STOP)
    try:
        _insert_live(db_urls, OLD_STOP + timedelta(hours=2))  # a drop that ran past the old stop
        command.downgrade(cfg, BEFORE)
        assert _admin(db_urls, _HARD_STOP_CHECKS) == [("drops_deadline_within_hard_stop", False)]
        assert _admin(db_urls, "SELECT count(*) FROM drops") == [(1,)]  # NOT VALID: the old row stays
        with pytest.raises(DBAPIError, match="drops_deadline_within_hard_stop"):
            _insert_live(db_urls, OLD_STOP + timedelta(milliseconds=1))  # new writes are checked again
        command.upgrade(cfg, NO_STOP)  # up again: found by its definition, whatever its name
        assert _admin(db_urls, _HARD_STOP_CHECKS) == []
        _insert_live(db_urls, OLD_STOP + timedelta(days=1))
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")


def test_upgrade_refuses_unless_exactly_one_hard_stop(db_urls: DbUrls) -> None:
    """The DO block drops the CHECK it can name, never a guess: none found → the migration stops."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        ((name, _),) = _admin(db_urls, _HARD_STOP_CHECKS)  # 0001's, named by Postgres
        assert name.startswith("drops_check")
        _admin(db_urls, f"ALTER TABLE drops DROP CONSTRAINT {name}")
        with pytest.raises(Exception, match="expected one hard-stop CHECK on drops"):
            command.upgrade(cfg, NO_STOP)
        assert _admin(db_urls, "SELECT version_num FROM alembic_version") == [(BEFORE,)]
    finally:
        command.downgrade(cfg, "base")
