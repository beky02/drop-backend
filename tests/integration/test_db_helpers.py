"""app/shared/db.py: tx() commit/rollback and isolation, db_now() is the advancing DB clock."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared import db
from app.shared.db import DeploymentEnvMismatchError, assert_deployment_env, db_now, db_now_ms, snapshot, tx
from tests._db import DbUrls, insert_user

pytestmark = pytest.mark.slow


async def _count(engine: AsyncEngine) -> int:
    async with tx(engine) as conn:
        return int((await conn.execute(text("SELECT count(*) FROM users"))).scalar_one())


async def test_tx_commits(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        await insert_user(conn)
    assert await _count(app_engine) == 1


async def test_tx_rolls_back_on_exception(app_engine: AsyncEngine) -> None:
    with pytest.raises(RuntimeError):
        async with tx(app_engine) as conn:
            await insert_user(conn)
            raise RuntimeError("boom")
    assert await _count(app_engine) == 0


async def test_tx_is_read_committed_with_lock_timeout(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        assert (await conn.execute(text("SHOW transaction_isolation"))).scalar_one() == "read committed"
        assert (await conn.execute(text("SHOW lock_timeout"))).scalar_one() == db.LOCK_TIMEOUT


async def test_db_now_is_clock_timestamp_not_now(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        a = await db_now(conn)
        await conn.execute(text("SELECT pg_sleep(0.01)"))
        b = await db_now(conn)
        tx_start = (await conn.execute(text("SELECT now()"))).scalar_one()
    assert a.tzinfo is not None and b > a and a >= tx_start


async def test_snapshot_is_repeatable_read_and_read_only(
    readonly_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    async with snapshot(readonly_engine) as conn:
        assert (await conn.execute(text("SHOW transaction_isolation"))).scalar_one() == "repeatable read"
        assert (await conn.execute(text("SHOW transaction_read_only"))).scalar_one() == "on"
    with pytest.raises(DBAPIError, match="read-only"):  # even a role that may write can't, inside snapshot()
        async with snapshot(app_engine) as conn:
            await insert_user(conn)


async def test_default_engine_from_settings(monkeypatch: pytest.MonkeyPatch, clean_db: DbUrls) -> None:
    from app.shared.config import get_settings

    monkeypatch.setenv("DATABASE_URL", clean_db.app)
    get_settings.cache_clear()
    try:
        await db.dispose_engine()
        async with tx() as conn:
            assert (await conn.execute(text("SELECT current_user"))).scalar_one() == "drop_app"
        assert db.get_engine() is db.get_engine()
    finally:
        await db.dispose_engine()
        get_settings.cache_clear()


async def test_db_now_ms_is_millisecond_aligned(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        for _ in range(5):
            assert (await db_now_ms(conn)).microsecond % 1000 == 0


async def test_assert_deployment_env(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        await assert_deployment_env(conn, "test")
        with pytest.raises(DeploymentEnvMismatchError, match="production"):
            await assert_deployment_env(conn, "production")
