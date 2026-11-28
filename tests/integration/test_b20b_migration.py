"""B20b: migration 0018 (plan §3 criteria 1–2). At head on the test database, as the app role: the tick's
guard (`users_entry_fee_ack_guard`): set once from NULL, then never another time and never NULL again, while
every other `users` update passes. On the migration database: up, down, up.

Times are values the test wrote (B13a), never the wall clock.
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
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared.db import tx
from tests._db import DbUrls, alembic_config, insert_user

pytestmark = pytest.mark.slow

BEFORE = "0017_claim_typed_name"
TICK = "0018_entry_fee_ack"
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
CHECK_VIOLATION = "23514"

_SET = "UPDATE users SET entry_fee_ack_at = :at WHERE id = :u"
_GET = "SELECT entry_fee_ack_at FROM users WHERE id = :u"


async def _user(engine: AsyncEngine, tick: datetime | None = None) -> uuid.UUID:
    async with tx(engine) as conn:
        user = uuid.UUID(await insert_user(conn))
        if tick is not None:
            await conn.execute(text(_SET), {"at": tick, "u": user})
    return user


async def _tick(engine: AsyncEngine, user: uuid.UUID) -> datetime | None:
    async with engine.connect() as conn:
        value: datetime | None = (await conn.execute(text(_GET), {"u": user})).scalar_one()
        return value


async def _refused(engine: AsyncEngine, sql: str, params: dict[str, Any]) -> None:
    with pytest.raises(DBAPIError) as caught:
        async with tx(engine) as conn:
            await conn.execute(text(sql), params)
    assert getattr(caught.value.orig, "sqlstate", None) == CHECK_VIOLATION
    assert "an entry-fee acknowledgement never changes once set" in str(caught.value)


# ---------------------------------------------------------------- at head, as the app role
async def test_a_tick_is_set_once(app_engine: AsyncEngine) -> None:
    """NULL → a time is the one write the guard allows (the join's); a new account starts NULL."""
    user = await _user(app_engine)
    assert await _tick(app_engine, user) is None
    async with tx(app_engine) as conn:
        await conn.execute(text(_SET), {"at": T0, "u": user})
    assert await _tick(app_engine, user) == T0


@pytest.mark.parametrize("to", ["later", "earlier"])
async def test_a_tick_never_changes(app_engine: AsyncEngine, to: str) -> None:
    user = await _user(app_engine, T0)
    other = T0 + (timedelta(hours=1) if to == "later" else -timedelta(hours=1))
    await _refused(app_engine, _SET, {"at": other, "u": user})
    assert await _tick(app_engine, user) == T0


async def test_a_tick_never_goes_back_to_null(app_engine: AsyncEngine) -> None:
    user = await _user(app_engine, T0)
    await _refused(app_engine, "UPDATE users SET entry_fee_ack_at = NULL WHERE id = :u", {"u": user})
    assert await _tick(app_engine, user) == T0


async def test_other_user_updates_pass_the_guard(app_engine: AsyncEngine) -> None:
    """The guard's WHEN: a ticked account's other columns still change, and setting the same time again is no
    change (the join's write is conditional anyway)."""
    user = await _user(app_engine, T0)
    async with tx(app_engine) as conn:
        await conn.execute(text("UPDATE users SET locale = 'am' WHERE id = :u"), {"u": user})
        await conn.execute(text(_SET), {"at": T0, "u": user})
    async with app_engine.connect() as conn:
        sql = "SELECT locale, entry_fee_ack_at FROM users WHERE id = :u"
        row = (await conn.execute(text(sql), {"u": user})).one()
    assert tuple(row) == ("am", T0)


async def test_the_guard_is_hardened(migrator_engine: AsyncEngine) -> None:
    """As every guard since 0001 (`test_b19_migration::test_drop_code_is_hardened`): the migrator's, a fixed
    search_path, not SECURITY DEFINER, and no role of the app may EXECUTE it (ledger-money NIT)."""
    async with migrator_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT p.proconfig, p.prosecdef, pg_get_userbyid(p.proowner), "
                    "has_function_privilege('drop_app', p.oid, 'EXECUTE'), "
                    "has_function_privilege('drop_readonly', p.oid, 'EXECUTE') "
                    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' AND p.proname = 'guard_entry_fee_ack'"
                )
            )
        ).one()
    assert tuple(row) == (["search_path=pg_catalog, pg_temp"], False, "drop_migrator", False, False)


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


_COLUMN = (
    "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
    "WHERE table_schema = 'public' AND table_name = 'users' AND column_name = 'entry_fee_ack_at'"
)
_TRIGGER = (
    "SELECT tgenabled::text FROM pg_trigger WHERE tgrelid = 'public.users'::regclass "
    "AND tgname = 'users_entry_fee_ack_guard'"
)
_FUNCTION = "SELECT 1 FROM pg_proc WHERE proname = 'guard_entry_fee_ack'"
_USER = (
    "INSERT INTO users (id, telebirr_open_id, msisdn, display_name, handle, kyc_level) "
    "VALUES (:id, 'b20b-migration', '+251911200180', 'Migration User', 'B20b_migration', 1)"
)


def test_upgrade_adds_the_column_and_downgrade_removes_it(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    user = uuid.uuid4()
    try:
        _admin(db_urls, _USER, {"id": user})
        assert _admin(db_urls, _COLUMN) == []
        command.upgrade(cfg, TICK)
        assert _admin(db_urls, _COLUMN) == [("timestamp with time zone", "YES", None)]
        assert _admin(db_urls, _TRIGGER) == [("O",)]
        assert _admin(db_urls, _GET, {"u": user}) == [(None,)]  # D4: no backfill
        _admin(db_urls, _SET, {"at": T0, "u": user})
        # the guard holds for the migrator too
        with pytest.raises(DBAPIError, match="never changes once set"):
            _admin(db_urls, _SET, {"at": T0 + timedelta(seconds=1), "u": user})

        command.downgrade(cfg, BEFORE)
        assert _admin(db_urls, _COLUMN) == [] and _admin(db_urls, _TRIGGER) == []
        assert _admin(db_urls, _FUNCTION) == []
        command.upgrade(cfg, "head")  # and up again: the account starts un-ticked
        assert _admin(db_urls, _GET, {"u": user}) == [(None,)]
    finally:
        command.downgrade(cfg, "base")
