"""B12 D5 against a real Postgres (contract 0.12.2).

A closed port, a standby that refuses writes, a backend killed while its request waits, and a full pool each
answer 503 + `Retry-After` with nothing stored: a retry with the same Idempotency-Key is decided anew. A
COMMIT whose connection is lost is `CommitOutcomeUnknownError` (a 500: it may have committed).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared import db
from app.shared.db import create_engine, tx
from tests._api import CONSENT_VERSION, ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._engine import wait_until
from tests._keys import KeySet
from tests._processes import free_port

pytestmark = pytest.mark.slow
CONSENT = {"version": CONSENT_VERSION, "isAdult": True}


@pytest.fixture
async def admin(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(clean_db.admin)
    yield engine
    await engine.dispose()


async def _rig(engine: AsyncEngine, keys: KeySet, urls: DbUrls, redis_url: str) -> tuple[ApiRig, object]:
    return await start_api(engine, keys, urls, redis_url, flush_redis=False)


async def _terminate(admin: AsyncEngine, pid: int) -> None:
    """Ends that backend as Postgres does in a failover, and waits until it is gone."""
    async with admin.connect() as conn:
        await conn.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid})

    async def gone() -> bool:
        async with admin.connect() as conn:
            row = await conn.execute(text("SELECT 1 FROM pg_stat_activity WHERE pid = :p"), {"p": pid})
            return row.first() is None

    await wait_until(gone, within=10, interval=0.01, what=f"backend {pid} to end")


def _assert_busy(status: int, headers: object) -> None:
    assert status == 503
    assert headers["retry-after"] == "1"  # type: ignore[index]


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
async def test_closed_port_answers_503(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, api: ApiRig, host: str
) -> None:
    """`localhost` resolves to ::1 and 127.0.0.1: both refused is a bare `OSError('Multiple exceptions')`,
    which only classifying at the connect (not by type) turns into a 503 (B12 reviews)."""
    session = await api.login()  # a real session, so the write below gets as far as the database
    dead = create_engine(f"postgresql+asyncpg://drop_app:drop@{host}:{free_port()}/drop")
    rig, lifespan = await _rig(dead, telebirr_keys, clean_db, redis_url)
    try:
        read = await rig.client.get("/v1/drops", params={"status": "live"})
        _assert_busy(read.status_code, read.headers)
        write = await rig.client.post("/v1/me/consent", json=CONSENT, headers=rig.write_headers(session))
        _assert_busy(write.status_code, write.headers)
        assert write.json()["code"] == "INTERNAL"
    finally:
        await stop_api(rig, lifespan)
        await dead.dispose()


async def test_a_standby_refusing_writes_answers_503_and_stores_nothing(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, api: ApiRig
) -> None:
    """A process still pointed at a standby (or at the old primary after it was demoted) reads, but its writes
    fail with 25006. Nothing is stored: the same key on the writable primary is decided anew."""
    session = await api.login()
    key = uuid.uuid4()
    standby = create_engine(clean_db.app, server_settings={"default_transaction_read_only": "on"})
    rig, lifespan = await _rig(standby, telebirr_keys, clean_db, redis_url)
    try:
        r = await rig.client.post("/v1/me/consent", json=CONSENT, headers=rig.write_headers(session, key))
        _assert_busy(r.status_code, r.headers)
    finally:
        await stop_api(rig, lifespan)
        await standby.dispose()
    again = await api.client.post("/v1/me/consent", json=CONSENT, headers=api.write_headers(session, key))
    assert again.status_code == 204, again.text
    assert (await api.me(session))["consentRequired"] is False


async def test_a_backend_killed_while_its_request_waits_answers_503_and_the_key_works(
    clean_db: DbUrls, api: ApiRig, admin: AsyncEngine
) -> None:
    """The failover case: the request's connection dies mid-transaction (here while it waits for a row lock
    the test holds), so its transaction never committed."""
    session = await api.login()
    user_id = await api.user_id(session)
    key = uuid.uuid4()
    async with admin.connect() as holder:
        trans = await holder.begin()
        await holder.execute(text("SELECT 1 FROM users WHERE id = :u FOR UPDATE"), {"u": user_id})
        request = asyncio.create_task(
            api.client.post("/v1/me/consent", json=CONSENT, headers=api.write_headers(session, key))
        )
        waiting: list[int] = []

        async def blocked() -> bool:
            # a connection of its own each time: a transaction reads pg_stat_activity once and keeps that copy
            async with admin.connect() as conn:
                row = await conn.execute(
                    text(
                        "SELECT pid FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                        "AND query ILIKE '%FROM users WHERE id%FOR NO KEY UPDATE%'"
                    )
                )
                waiting.extend(int(p) for (p,) in row)
            return bool(waiting)

        # the consent's lock wait ends at its 2 s lock_timeout: find the waiter well before that
        await wait_until(blocked, within=1.5, interval=0.005, what="the consent to wait for the user row")
        await _terminate(admin, waiting[0])
        r = await request
        await trans.rollback()
    _assert_busy(r.status_code, r.headers)
    again = await api.client.post("/v1/me/consent", json=CONSENT, headers=api.write_headers(session, key))
    assert again.status_code == 204, again.text


async def test_a_full_pool_answers_503(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    """Every connection busy: a short wait (`DB_POOL_TIMEOUT_S`), then 503. It was 30 s, then a 500."""
    small = create_engine(clean_db.app, pool_size=1, max_overflow=0, pool_timeout=0.1)
    rig, lifespan = await _rig(small, telebirr_keys, clean_db, redis_url)
    try:
        async with small.connect() as held:
            await held.execute(text("SELECT 1"))
            r = await rig.client.get("/v1/drops", params={"status": "live"})
            _assert_busy(r.status_code, r.headers)
        ok = await rig.client.get("/v1/drops", params={"status": "live"})
        assert ok.status_code == 200, ok.text
    finally:
        await stop_api(rig, lifespan)
        await small.dispose()


async def test_a_commit_whose_connection_is_lost_is_outcome_unknown(
    app_engine: AsyncEngine, admin: AsyncEngine
) -> None:
    with db.commit_scope():  # as one API request
        with pytest.raises(db.CommitOutcomeUnknownError):
            async with tx(app_engine) as conn:
                pid = (await conn.execute(text("SELECT pg_backend_pid()"))).scalar_one()
                await _terminate(admin, int(pid))
        assert not db.committed_here()


async def test_the_body_error_wins_over_a_lost_connection(
    app_engine: AsyncEngine, admin: AsyncEngine
) -> None:
    """Nothing reaches COMMIT when the body raises: its own error comes out, never "outcome unknown"."""
    with pytest.raises(LookupError, match="the body's own error"):
        async with tx(app_engine) as conn:
            pid = (await conn.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            await _terminate(admin, int(pid))
            raise LookupError("the body's own error")


async def test_committed_here_is_set_by_a_commit_only(app_engine: AsyncEngine) -> None:
    with db.commit_scope():  # as one API request
        start = db.committed_here()
        async with db.snapshot(app_engine) as conn:  # a read-only transaction changes nothing
            await conn.execute(text("SELECT 1"))
        after_read = db.committed_here()

        async def child() -> None:  # a task started by the request: its commit is the request's
            async with tx(app_engine) as conn:
                await conn.execute(text("SELECT 1"))

        await asyncio.create_task(child())
        assert (start, after_read, db.committed_here()) == (False, False, True)
    assert db.committed_here() is False  # the scope ended with the request
