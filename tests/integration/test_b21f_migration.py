"""B21f: migration 0020 (criterion 3) and the writers' guards (plan D2).

At head, on the test database: `drops.time_floor_at` with its CHECKs and comment, and no writer that lowers a
drop's deadline or its floor. On the migration database: up, down and up again, and the refusal both ways
while a drop runs (as 0015 and 0016).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.modules.drops import repo as drops_repo
from app.shared.db import tx
from app.shared.ids import uuid7
from tests._db import DbUrls, alembic_config, insert_user

pytestmark = pytest.mark.slow

BEFORE = "0019_notifications_inbox"
FLOOR = "0020_drop_time_floor"
STARTED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
ONE_MS = timedelta(milliseconds=1)

_PRODUCT = (
    "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, images) "
    "VALUES (:id, 'p', '{}', 'NEW', 1, '{}', 1, ARRAY['https://cdn.drop.example/p.webp'])"
)
_STARTED_DROP = (
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "max_duration_s, min_registrations, started_at, deadline_at) VALUES (:id, :p, :s, "
    "'2026-12-01T10:00:00Z', '2026-12-01T12:00:00Z', '{200}', '[]', 3600, 0, '2026-12-01T12:00:00Z', "
    "'2026-12-01T12:05:00Z')"
)
_COLUMN = (
    "SELECT data_type, is_nullable, column_default, "
    "col_description('public.drops'::regclass, ordinal_position::int) AS note "
    "FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'drops' "
    "AND column_name = 'time_floor_at'"
)
_CHECKS = (
    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'public.drops'::regclass "
    "AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%time_floor_at%' ORDER BY conname"
)


# ---------------------------------------------------------------- at head
async def _started_drop(engine: AsyncEngine, status: str = "LIVE") -> uuid.UUID:
    async with tx(engine) as conn:
        product, drop = uuid7(), uuid7()
        await conn.execute(text(_PRODUCT), {"id": product})
        await conn.execute(text(_STARTED_DROP), {"id": drop, "p": product, "s": status})
    return drop


async def _set(engine: AsyncEngine, drop: uuid.UUID, sql: str, **params: Any) -> None:
    async with tx(engine) as conn:
        await conn.execute(text(f"UPDATE drops SET {sql} WHERE id = :d"), {"d": drop, **params})


async def _drop(engine: AsyncEngine, drop: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        sql = "SELECT status, deadline_at, time_floor_at, last_seq FROM drops WHERE id = :d"
        return (await conn.execute(text(sql), {"d": drop})).one()


async def test_the_floor_column_its_checks_and_comment(app_engine: AsyncEngine) -> None:
    """Plan §1.1: nullable (NULL until the start), ms-aligned like every clock column (0001), never before
    `started_at`; commented."""
    async with app_engine.connect() as conn:
        column = (await conn.execute(text(_COLUMN))).one()
        checks = (await conn.execute(text(_CHECKS))).all()
    assert (column.data_type, column.is_nullable, column.column_default) == (
        "timestamp with time zone",
        "YES",
        None,
    )
    assert column.note.startswith("B21f: the time floor of the drop")
    assert [name for name, _ in checks] == ["drops_time_floor_after_start", "drops_time_floor_ms"]
    drop = await _started_drop(app_engine)
    await _set(app_engine, drop, "time_floor_at = started_at")  # at the start: allowed
    with pytest.raises(DBAPIError, match="drops_time_floor_after_start"):
        await _set(app_engine, drop, "time_floor_at = started_at - interval '1 millisecond'")
    with pytest.raises(DBAPIError, match="drops_time_floor_ms"):
        await _set(app_engine, drop, "time_floor_at = started_at + interval '1 microsecond'")


async def test_no_writer_lowers_the_deadline_or_the_floor(app_engine: AsyncEngine) -> None:
    """Plan D2 (B12c's "`deadline_at` never decreases", B26a concurrency-clock NIT 3, with B21f's floor): the
    bid's and the resume's UPDATEs leave a row whose deadline they would lower, and the bid's, the pause's
    and the resume's one whose floor they would lower; each caller then raises its caller-bug error. The same
    millisecond is allowed (B15: bids may share one)."""
    drop = await _started_drop(app_engine)
    floor, deadline = STARTED + timedelta(seconds=10), STARTED + timedelta(minutes=5)
    await _set(app_engine, drop, "time_floor_at = :f", f=floor)
    async with tx(app_engine) as conn:
        leader = uuid.UUID(await insert_user(conn))

    async def bid(conn: AsyncConnection, deadline_at: datetime, at: datetime) -> bool:
        return await drops_repo.record_bid(
            conn, drop, seq=1, leader=leader, deadline=deadline_at, last_hash=b"\x01" * 32,
            genesis=b"\x02" * 32, at=at,
        )  # fmt: skip

    async def resume(conn: AsyncConnection, deadline_at: datetime, at: datetime) -> bool:
        return await drops_repo.mark_resumed(
            conn, drop, paused_total_ms=1000, deadline=deadline_at, phase_soon_index=0, at=at
        )

    async with tx(app_engine) as conn:
        assert not await bid(conn, deadline - ONE_MS, floor)
        assert not await bid(conn, deadline, floor - ONE_MS)
        assert not await drops_repo.mark_paused(conn, drop, floor - ONE_MS)
    async with tx(app_engine) as conn:  # the same deadline and the same millisecond are fine
        assert await bid(conn, deadline, floor)
    assert (await _drop(app_engine, drop)).last_seq == 1
    paused_at = floor + timedelta(seconds=1)
    async with tx(app_engine) as conn:
        assert await drops_repo.mark_paused(conn, drop, paused_at)
    async with tx(app_engine) as conn:
        assert not await resume(conn, deadline - ONE_MS, paused_at)
        assert not await resume(conn, deadline, paused_at - ONE_MS)
    async with tx(app_engine) as conn:
        assert await resume(conn, deadline, paused_at)
    row = await _drop(app_engine, drop)
    assert (row.status, row.deadline_at, row.time_floor_at) == ("LIVE", deadline, paused_at)


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            # as test_b26_migration: the status guard and the append-only triggers stay out of the set-up
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def _insert_drop(urls: DbUrls, status: str) -> uuid.UUID:
    product, drop = uuid7(), uuid7()
    _admin(urls, _PRODUCT, {"id": product})
    _admin(urls, _STARTED_DROP, {"id": drop, "p": product, "s": status})
    return drop


def _version(urls: DbUrls) -> list[Any]:
    return _admin(urls, "SELECT version_num FROM alembic_version")


def _has_column(urls: DbUrls) -> bool:
    return bool(_admin(urls, _COLUMN))


@pytest.mark.parametrize("status", ["LIVE", "PAUSED"])
def test_upgrade_and_downgrade_refuse_while_a_drop_runs(db_urls: DbUrls, status: str) -> None:
    """Plan D5, as 0015 and 0016 (B26a concurrency review MINOR 1): `ADD COLUMN` and `DROP COLUMN` take
    `drops` in ACCESS EXCLUSIVE mode, and every bid would queue behind it. Between drops it applies both
    ways, and an ended drop keeps a NULL floor (no backfill: the floor is read only while a drop runs)."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        drop = _insert_drop(db_urls, status)
        with pytest.raises(Exception, match="apply 0020 between drops"):
            command.upgrade(cfg, FLOOR)
        assert (_version(db_urls), _has_column(db_urls)) == ([(BEFORE,)], False)
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :i", {"i": drop})
        command.upgrade(cfg, FLOOR)
        assert _admin(db_urls, "SELECT time_floor_at FROM drops WHERE id = :i", {"i": drop}) == [(None,)]
        _admin(db_urls, "UPDATE drops SET status = :s WHERE id = :i", {"s": status, "i": drop})
        with pytest.raises(Exception, match="apply 0020 between drops"):
            command.downgrade(cfg, BEFORE)
        assert (_version(db_urls), _has_column(db_urls)) == ([(FLOOR,)], True)
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :i", {"i": drop})
        command.downgrade(cfg, BEFORE)
        assert (_version(db_urls), _has_column(db_urls)) == ([(BEFORE,)], False)
        command.upgrade(cfg, FLOOR)  # and up again
        assert _has_column(db_urls)
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")
