"""B22e: migration 0021 (plan criteria 4c, 6a, 6b).

At head, on the test database: `registrations_user_drop_idx` (valid, on `(user_id, drop_id)`), the column
`users.home_checklist_hidden` and `sms_reminders`' new default. On the migration database:
- up, down and up;
- no backfill (the owner's D1);
- the re-run plan: an INVALID index left by a failed build, and a failure after the build;
- the refusal both ways while a drop runs (as 0015, 0016 and 0020).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared.ids import uuid7
from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

BEFORE = "0020_drop_time_floor"
STATS = "0021_me_stats"
INDEX = "registrations_user_drop_idx"

_INDEX_SQL = (
    "SELECT i.indisvalid, i.indisready, pg_get_indexdef(i.indexrelid) FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = 'registrations_user_drop_idx'"
)
_COLUMN_SQL = (
    "SELECT column_name, data_type, is_nullable, column_default, "
    "col_description('public.users'::regclass, ordinal_position::int) AS note "
    "FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'users' "
    "AND column_name IN ('home_checklist_hidden', 'sms_reminders') ORDER BY column_name"
)
_CHECKLIST_SQL = (
    "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'users' "
    "AND column_name = 'home_checklist_hidden'"
)
_PRODUCT = (
    "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, images) "
    "VALUES (:id, 'p', '{}', 'NEW', 1, '{}', 1, ARRAY['https://cdn.drop.example/p.webp'])"
)
_SOON_DROP = (  # SCHEDULED, starting in a minute
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "max_duration_s, min_registrations) VALUES (:id, :p, 'SCHEDULED', "
    "date_trunc('milliseconds', clock_timestamp()) - interval '1 day', "
    "date_trunc('milliseconds', clock_timestamp()) + interval '1 minute', '{200}', '[]', 3600, 0)"
)
_STARTED_DROP = (
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "max_duration_s, min_registrations, started_at, deadline_at) VALUES (:id, :p, :s, "
    "'2026-12-01T10:00:00Z', '2026-12-01T12:00:00Z', '{200}', '[]', 3600, 0, '2026-12-01T12:00:00Z', "
    "'2026-12-01T12:05:00Z')"
)


# ---------------------------------------------------------------- at head
async def test_the_index_and_columns_at_head(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        index = (await conn.execute(text(_INDEX_SQL))).one()
        columns = (await conn.execute(text(_COLUMN_SQL))).all()
    assert index[:2] == (True, True)  # valid and ready: built, not left half done
    assert index[2].endswith("ON public.registrations USING btree (user_id, drop_id)")
    checklist, sms = columns
    assert tuple(checklist[:4]) == ("home_checklist_hidden", "boolean", "NO", "false")
    assert checklist.note.startswith("B22e: the user closed the Get started checklist")
    assert tuple(sms[:4]) == ("sms_reminders", "boolean", "NO", "true")  # O14, D1: the default only


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))  # set-up only
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def _version(urls: DbUrls) -> str:
    [(found,)] = _admin(urls, "SELECT version_num FROM alembic_version")
    return str(found)


def _index_oid(urls: DbUrls) -> int:
    [(found,)] = _admin(urls, f"SELECT 'public.{INDEX}'::regclass::oid")
    return int(found)


def _index(urls: DbUrls) -> tuple[bool, bool] | None:
    found = _admin(urls, _INDEX_SQL)
    return None if not found else (bool(found[0][0]), bool(found[0][1]))


def _has_column(urls: DbUrls) -> bool:
    return bool(_admin(urls, _CHECKLIST_SQL))


def _sms_default(urls: DbUrls) -> str:
    [(found,)] = _admin(
        urls,
        "SELECT column_default FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name = 'users' AND column_name = 'sms_reminders'",
    )
    return str(found)


def _user(urls: DbUrls, sms: bool | None = None) -> uuid.UUID:
    """An account as the telebirr login makes it (no `sms_reminders`: the column default), or with a value."""
    user = uuid7()
    handle = f"U_{user.hex[-8:]}"
    msisdn = f"+2519{user.int % 10**8:08d}"
    if sms is None:
        sql, params = "INSERT INTO users (id, msisdn, handle, kyc_level) VALUES (:i, :m, :h, 2)", {}
    else:
        sql = "INSERT INTO users (id, msisdn, handle, kyc_level, sms_reminders) VALUES (:i, :m, :h, 2, :s)"
        params = {"s": sms}
    _admin(urls, sql, {"i": user, "m": msisdn, "h": handle, **params})
    return user


def _sms(urls: DbUrls, user: uuid.UUID) -> bool:
    [(found,)] = _admin(urls, "SELECT sms_reminders FROM users WHERE id = :i", {"i": user})
    return bool(found)


def _insert_drop(urls: DbUrls, status: str) -> uuid.UUID:
    """A LIVE or PAUSED drop, or (`SOON`) a SCHEDULED one starting in a minute."""
    product, drop = uuid7(), uuid7()
    _admin(urls, _PRODUCT, {"id": product})
    if status == "SOON":
        _admin(urls, _SOON_DROP, {"id": drop, "p": product})
    else:
        _admin(urls, _STARTED_DROP, {"id": drop, "p": product, "s": status})
    return drop


def test_up_down_up_and_no_backfill(db_urls: DbUrls) -> None:
    """D1 (the owner, 30 Nov 2026): the column default only. An account made before 0021 keeps its value, off
    or on; one made after starts on. Down puts 0020's default back and drops the index and the column."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        off_before, on_before = _user(db_urls), _user(db_urls, sms=True)
        assert (_sms(db_urls, off_before), _sms_default(db_urls)) == (False, "false")
        command.upgrade(cfg, STATS)
        assert (_version(db_urls), _index(db_urls), _has_column(db_urls)) == (STATS, (True, True), True)
        assert (_sms(db_urls, off_before), _sms(db_urls, on_before)) == (False, True)  # no backfill
        assert _admin(db_urls, "SELECT bool_or(home_checklist_hidden) FROM users") == [(False,)]
        assert _sms(db_urls, _user(db_urls)) is True  # the telebirr login's account: the new default
        command.downgrade(cfg, BEFORE)
        assert (_version(db_urls), _index(db_urls), _has_column(db_urls)) == (BEFORE, None, False)
        assert (_sms_default(db_urls), _sms(db_urls, _user(db_urls))) == ("false", False)
        command.upgrade(cfg, STATS)  # and up again
        assert (_index(db_urls), _has_column(db_urls)) == ((True, True), True)
    finally:
        _admin(db_urls, "TRUNCATE users CASCADE")
        command.downgrade(cfg, "base")


def test_a_rerun_rebuilds_an_invalid_index(db_urls: DbUrls) -> None:
    """Plan P2's re-run plan. (1) A build that failed half way leaves an INVALID index of this name: running
    the upgrade again drops it and builds a valid one (a new index). (2) A failure after the build (here: the
    column already there) leaves the built index and version 0020: the re-run keeps that valid index (the same
    one, not built again) and finishes (concurrency review NIT-1)."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        _admin(db_urls, f"CREATE INDEX {INDEX} ON registrations (user_id, drop_id)")
        _admin(db_urls, f"UPDATE pg_index SET indisvalid = false WHERE indexrelid = '{INDEX}'::regclass")
        assert _index(db_urls) == (False, True)  # what a cancelled CONCURRENTLY build leaves
        invalid = _index_oid(db_urls)
        command.upgrade(cfg, STATS)
        assert (_version(db_urls), _index(db_urls)) == (STATS, (True, True))
        assert _index_oid(db_urls) != invalid  # dropped and built again

        command.downgrade(cfg, BEFORE)
        _admin(db_urls, "ALTER TABLE users ADD COLUMN home_checklist_hidden boolean")  # the ALTER will fail
        with pytest.raises(Exception, match="home_checklist_hidden"):
            command.upgrade(cfg, STATS)
        assert (_version(db_urls), _index(db_urls), _sms_default(db_urls)) == (BEFORE, (True, True), "false")
        built = _index_oid(db_urls)
        _admin(db_urls, "ALTER TABLE users DROP COLUMN home_checklist_hidden")
        command.upgrade(cfg, STATS)
        assert (_version(db_urls), _index(db_urls), _has_column(db_urls)) == (STATS, (True, True), True)
        assert _index_oid(db_urls) == built  # kept, not built again
    finally:
        command.downgrade(cfg, "base")


def _stored(status: str) -> str:
    return "SCHEDULED" if status == "SOON" else status


@pytest.mark.parametrize("status", ["LIVE", "PAUSED", "SOON"])
def test_refuses_while_a_drop_runs(db_urls: DbUrls, status: str) -> None:
    """Plan P4, as 0015, 0016 and 0020: the `users` ALTER would queue every bid's foreign-key check behind
    it. Also while a SCHEDULED drop starts within 5 minutes (concurrency review NIT-2). Checked first, so a
    refused upgrade builds nothing and a refused downgrade drops nothing."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        drop = _insert_drop(db_urls, status)
        with pytest.raises(Exception, match="apply 0021 between drops"):
            command.upgrade(cfg, STATS)
        assert (_version(db_urls), _index(db_urls), _has_column(db_urls)) == (BEFORE, None, False)
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :i", {"i": drop})
        command.upgrade(cfg, STATS)
        _admin(db_urls, "UPDATE drops SET status = :s WHERE id = :i", {"s": _stored(status), "i": drop})
        with pytest.raises(Exception, match="apply 0021 between drops"):
            command.downgrade(cfg, BEFORE)
        assert (_version(db_urls), _index(db_urls), _has_column(db_urls)) == (STATS, (True, True), True)
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :i", {"i": drop})
        command.downgrade(cfg, BEFORE)
        assert (_version(db_urls), _index(db_urls), _has_column(db_urls)) == (BEFORE, None, False)
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")
