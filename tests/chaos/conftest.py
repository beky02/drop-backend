"""B12 chaos fixtures. Only `make chaos` collects this folder (marker `chaos`; plan D3).

- Postgres: the session's, with room for every process's pool (as in tests/load). C3 builds its own primary
  and synchronous replica behind a switch (`pair_rig`, tests/chaos/_faults.py).
- Redis: the session's, behind a `Switch`: `redis_url` is the switch's address, so C4 can take Redis away
  from every process at once and bring it back; `redis_direct` reaches Redis itself (FLUSHALL, CONFIG).
"""

from __future__ import annotations

import shutil
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from alembic import command
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine

from app.shared.db import create_engine
from tests._db import (
    MIG_DB,
    POSTGRES_IMAGE,
    REDIS_IMAGE,
    DbUrls,
    _roles_sql,
    _run_admin_sql,
    alembic_config,
    role_url,
)
from tests._keys import KeySet
from tests.chaos._faults import PostgresPair, Switch, postgres_pair
from tests.load._scenario import Rig

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def pg_url() -> Iterator[str]:
    """Overrides `tests/_db.py`'s for this folder: room for the processes' pools, as in tests/load."""
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        POSTGRES_IMAGE, username="drop", password="drop", dbname="drop", driver="asyncpg"
    ).with_command("postgres -c max_connections=400") as pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
def redis_direct() -> Iterator[str]:
    from testcontainers.redis import RedisContainer

    with RedisContainer(REDIS_IMAGE) as r:
        yield f"redis://{r.get_container_host_ip()}:{r.get_exposed_port(6379)}/0"


@pytest.fixture(scope="session")
def redis_switch(redis_direct: str) -> Iterator[Switch]:
    target = urlsplit(redis_direct)
    switch = Switch((target.hostname or "127.0.0.1", int(target.port or 6379)))
    switch.start()
    yield switch
    switch.close()


@pytest.fixture(scope="session")
def redis_url(redis_switch: Switch) -> str:
    """What every process and fixture of this folder uses: Redis through the switch."""
    return f"redis://127.0.0.1:{redis_switch.port}/0"


def _work(request: pytest.FixtureRequest) -> Path:
    """A fresh folder per run: the checks read its logs (leader, PII scan), never an old run's."""
    work: Path = ROOT / "build" / "chaos-runs" / str(request.node.name)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    return work


async def _flush(redis_direct: str) -> None:
    redis = Redis.from_url(redis_direct)
    await redis.flushdb()
    await redis.aclose()


@pytest.fixture
async def rig(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, redis_direct: str, request: pytest.FixtureRequest
) -> AsyncIterator[Rig]:
    await _flush(redis_direct)
    app = create_engine(clean_db.app, pool_size=10, max_overflow=10)
    readonly = create_engine(clean_db.readonly, pool_size=2, max_overflow=0)
    admin = create_async_engine(clean_db.admin, pool_size=2, max_overflow=0)
    try:
        yield Rig(clean_db, telebirr_keys, redis_url, _work(request), app, readonly, admin)
    finally:
        await app.dispose()
        await readonly.dispose()
        await admin.dispose()


@pytest.fixture
def pair() -> Iterator[tuple[PostgresPair, DbUrls]]:
    """C3's own primary and synchronous replica, migrated as tests/_db.py migrates the session's (sync: the
    helpers run their own event loop)."""
    with postgres_pair() as pg:
        admin = pg.admin_url
        _run_admin_sql(admin, _roles_sql())
        urls = DbUrls(
            admin=admin,
            migrator=role_url(admin, "drop_migrator"),
            app=role_url(admin, "drop_app"),
            readonly=role_url(admin, "drop_readonly"),
            mig_db_migrator=role_url(admin, "drop_migrator", MIG_DB),
            mig_db_admin=admin,
        )
        command.upgrade(alembic_config(urls.migrator), "head")
        pg.make_synchronous()  # from here on every commit waits for the replica (TDD §1.4)
        yield pg, urls


@pytest.fixture
async def pair_rig(
    pair: tuple[PostgresPair, DbUrls],
    telebirr_keys: KeySet,
    redis_url: str,
    redis_direct: str,
    request: pytest.FixtureRequest,
) -> AsyncIterator[tuple[Rig, PostgresPair]]:
    pg, urls = pair
    await _flush(redis_direct)
    app = create_engine(urls.app, pool_size=10, max_overflow=10)
    readonly = create_engine(urls.readonly, pool_size=2, max_overflow=0)
    admin = create_async_engine(urls.admin, pool_size=2, max_overflow=0, pool_pre_ping=True)
    try:
        yield Rig(urls, telebirr_keys, redis_url, _work(request), app, readonly, admin), pg
    finally:
        await app.dispose()
        await readonly.dispose()
        await admin.dispose()
