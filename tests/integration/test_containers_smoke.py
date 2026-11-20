"""Smoke: Testcontainers Postgres + Redis work, the DB clock is readable, (migrations: test_migrations.py)."""

from __future__ import annotations

from datetime import datetime

import pytest
import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.slow


async def test_postgres_clock_timestamp(pg_url: str) -> None:
    engine = create_async_engine(pg_url)
    async with engine.connect() as conn:
        now = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()
        version = (await conn.execute(text("SHOW server_version"))).scalar_one()
    await engine.dispose()
    assert isinstance(now, datetime) and now.tzinfo is not None
    assert str(version).startswith("16.")


async def test_redis_ping(redis_url: str) -> None:
    client = aioredis.from_url(redis_url)  # type: ignore[no-untyped-call]  # redis-py 5 stub gap
    try:
        assert await client.ping() is True
    finally:
        await client.aclose()
