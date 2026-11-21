"""B07 leader election (TDD §5.3, ADR-012): one engine holds `pg_try_advisory_lock(42)` and acts; a standby
polls until it is free; a leader whose lock connection dies steps down; Postgres ends a lock session that goes
quiet (a hung leader frees the lock); a standby says so when the lock holder lets work go overdue.

Two `app.entrypoints.engine.run(...)` loops run in this process, each with its own pools (as two processes
would). Which one leads is read from `pg_locks`.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, MutableMapping
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import pytest
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.entrypoints import engine as engine_main
from tests._bidders import live_drop
from tests._db import DbUrls
from tests._engine import engine_settings, wait_until

pytestmark = pytest.mark.slow

_HOLDERS = text(
    "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND classid = 0 AND objid = 42 AND objsubid = 1 "
    "AND granted"
)


async def _holders(admin: AsyncEngine) -> list[int]:
    async with admin.connect() as conn:
        return [int(r.pid) for r in await conn.execute(_HOLDERS)]


@asynccontextmanager
async def _engine_run(urls: DbUrls, redis_url: str) -> AsyncIterator[tuple[asyncio.Event, uuid.UUID]]:
    stop = asyncio.Event()
    engine_id = uuid.uuid4()
    task = asyncio.create_task(engine_main.run(stop, engine_settings(urls, redis_url), engine_id=engine_id))
    try:
        yield stop, engine_id
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=30)


@pytest.fixture
async def admin(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(clean_db.admin)
    yield engine
    await engine.dispose()


async def test_one_leader_one_standby_then_takeover(
    clean_db: DbUrls, redis_url: str, admin: AsyncEngine, app_engine: AsyncEngine
) -> None:
    with structlog.testing.capture_logs() as logs:
        stop_b = asyncio.Event()
        id_b = uuid.uuid4()
        async with _engine_run(clean_db, redis_url) as (stop_a, id_a):
            await wait_until(lambda: _acquired_by(logs, id_a), within=10, what="engine A to lead")
            task_b = asyncio.create_task(
                engine_main.run(stop_b, engine_settings(clean_db, redis_url), engine_id=id_b)
            )
            try:
                await asyncio.sleep(1.5)  # B polls every 0.2 s: still one holder, and it is A
                assert len(await _holders(admin)) == 1
                assert not await _acquired_by(logs, id_b)
                stop_a.set()  # A steps down (a clean stop releases the lock)
                await wait_until(lambda: _acquired_by(logs, id_b), within=10, what="B to take over")
                drop = await live_drop(app_engine, deadline_in=timedelta(seconds=-1))

                async def closed() -> bool:
                    async with app_engine.connect() as conn:
                        status = (
                            await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop})
                        ).scalar_one()
                    return bool(status == "NO_WINNER")

                await wait_until(closed, within=10, what="the new leader to close a drop")
            finally:
                stop_b.set()
                await asyncio.wait_for(task_b, timeout=30)


async def _acquired_by(logs: list[MutableMapping[str, Any]], engine_id: uuid.UUID) -> bool:
    return any(e["event"] == "engine_leader_acquired" and e["engine_id"] == str(engine_id) for e in logs)


async def test_leader_steps_down_when_its_lock_connection_dies(
    clean_db: DbUrls, redis_url: str, admin: AsyncEngine
) -> None:
    with structlog.testing.capture_logs() as logs:
        async with _engine_run(clean_db, redis_url) as (_, engine_id):

            async def holding() -> bool:
                return len(await _holders(admin)) == 1

            await wait_until(holding, within=10, what="the lock")
            (pid,) = await _holders(admin)
            async with admin.connect() as conn:
                await conn.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid})

            async def lost() -> bool:
                return any(e["event"] == "engine_leader_lock_lost" for e in logs)

            await wait_until(lost, within=10, what="the step-down")

            async def again() -> bool:
                holders = await _holders(admin)
                return len(holders) == 1 and holders[0] != pid

            await wait_until(again, within=10, what="the lock to be taken again")
    acquired = [e for e in logs if e["event"] == "engine_leader_acquired"]
    assert len(acquired) >= 2 and all(e["engine_id"] == str(engine_id) for e in acquired)


async def test_idle_lock_session_is_ended_and_frees_the_lock(clean_db: DbUrls, admin: AsyncEngine) -> None:
    """A leader that stops checking in (hung) loses lock 42 once its session idles past the timeout."""
    settings = engine_settings(clean_db, engine_lock_idle_timeout_s=1.0)
    lock_engine = engine_main.create_lock_engine(settings)
    try:
        async with lock_engine.connect() as conn:
            shown = {
                name: (await conn.execute(text(f"SHOW {name}"))).scalar_one()
                for name in (
                    "tcp_keepalives_idle",
                    "tcp_keepalives_count",
                    "tcp_user_timeout",
                    "idle_session_timeout",
                )
            }
            assert shown == {
                "tcp_keepalives_idle": "5",
                "tcp_keepalives_count": "3",
                "tcp_user_timeout": "10000",
                "idle_session_timeout": "1s",
            }
            assert (await conn.execute(text("SELECT pg_try_advisory_lock(42)"))).scalar_one() is True
            await conn.commit()
            assert len(await _holders(admin)) == 1

            async def freed() -> bool:
                return await _holders(admin) == []

            await wait_until(freed, within=10, what="Postgres to end the idle lock session")
            assert not await engine_main.lock_alive(conn, 2.0)  # the leader would notice and step down
    finally:
        await lock_engine.dispose()


async def test_standby_warns_when_work_is_overdue_under_another_lock_holder(
    clean_db: DbUrls, redis_url: str, admin: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """Another session holds lock 42 (a hung leader, or any role taking the key) and a drop is past its
    deadline: the standby can't act, and says so with the holder's pid; once the holder lets go, it leads and
    closes it."""
    drop = await live_drop(app_engine, deadline_in=timedelta(seconds=-20))
    async with admin.connect() as squatter:
        pid = (await squatter.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        assert (await squatter.execute(text("SELECT pg_try_advisory_lock(42)"))).scalar_one() is True
        await squatter.commit()
        with structlog.testing.capture_logs() as logs:
            async with _engine_run(clean_db, redis_url):

                async def warned() -> bool:
                    return any(e["event"] == "engine_work_overdue" for e in logs)

                await wait_until(warned, within=10, what="the overdue warning")
                (event,) = [e for e in logs if e["event"] == "engine_work_overdue"]
                assert event["holder_pid"] == pid and event["overdue"] >= 1
                assert event["oldest_overdue_ms"] >= 20_000
                assert not any(e["event"] == "engine_leader_acquired" for e in logs)
                await squatter.execute(text("SELECT pg_advisory_unlock(42)"))
                await squatter.commit()

                async def closed() -> bool:
                    async with app_engine.connect() as conn:
                        status = (
                            await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop})
                        ).scalar_one()
                    return bool(status == "NO_WINNER")

                await wait_until(closed, within=10, what="the engine to lead and close the drop")
