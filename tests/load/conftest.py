"""B12 load fixtures. Only `make load` collects this folder (marker `load`; plan D3).

The Postgres of these runs has room for every process's pool: 2–4 API processes (20 connections each), two
gateways (14 each), two engines (about 12 each) and the harness. Its settings are otherwise the image's
defaults, durable as production's (`fsync`, `synchronous_commit` on).
"""

from __future__ import annotations

import shutil
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine

from app.shared.db import create_engine
from tests._db import POSTGRES_IMAGE, DbUrls
from tests._keys import KeySet
from tests.load._scenario import Rig

ROOT = Path(__file__).resolve().parents[2]
PG_SETTINGS = ("max_connections=400", "shared_buffers=256MB")


@pytest.fixture(scope="session")
def pg_url() -> Iterator[str]:
    """Overrides `tests/_db.py`'s for this folder: the same image with room for the processes' pools."""
    from testcontainers.postgres import PostgresContainer

    command = "postgres " + " ".join(f"-c {s}" for s in PG_SETTINGS)
    with PostgresContainer(
        POSTGRES_IMAGE, username="drop", password="drop", dbname="drop", driver="asyncpg"
    ).with_command(command) as pg:
        yield pg.get_connection_url()


@pytest.fixture
async def rig(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, request: pytest.FixtureRequest
) -> AsyncIterator[Rig]:
    name = request.node.name.replace("[", "-").replace("]", "")
    work = ROOT / "build" / "load-runs" / name
    shutil.rmtree(work, ignore_errors=True)  # a fresh folder: the checks read its logs, never an old run's
    work.mkdir(parents=True)
    redis = Redis.from_url(redis_url)
    await redis.flushdb()
    await redis.aclose()
    app = create_engine(clean_db.app, pool_size=10, max_overflow=10)
    readonly = create_engine(clean_db.readonly, pool_size=2, max_overflow=0)
    admin = create_async_engine(clean_db.admin, pool_size=2, max_overflow=0)
    try:
        yield Rig(clean_db, telebirr_keys, redis_url, work, app, readonly, admin)
    finally:
        await app.dispose()
        await readonly.dispose()
        await admin.dispose()
