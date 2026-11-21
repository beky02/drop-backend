"""Free tokens (PRD §7.3, plan D8): 1 per Addis day, ≤ 3 held, 30-day expiry, behind FREE_TOKENS_ENABLED."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.entrypoints.worker import FREE_TOKEN_GRANT_LOCK, WorkerSettings, grant_free_tokens
from app.entrypoints.worker import run_free_token_grant as _run
from app.modules.free_tokens.interface import TOKEN_VALIDITY, count_usable, grant_daily_batch
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from tests._api import CONSENT_VERSION, ApiRig
from tests._db import DbUrls, insert_user, set_test_flags

pytestmark = pytest.mark.slow


async def _consented_user(engine: AsyncEngine, **limits: str) -> uuid.UUID:
    async with tx(engine) as conn:
        user_id = uuid.UUID(await insert_user(conn))
        await conn.execute(
            text("UPDATE users SET consent_version = :v, consent_at = clock_timestamp() WHERE id = :u"),
            {"u": user_id, "v": CONSENT_VERSION},
        )
        if limits:
            sets = ", ".join(f"{k} = clock_timestamp() + interval '{v}'" for k, v in limits.items())
            await conn.execute(text(f"INSERT INTO user_limits (user_id) VALUES (:u)"), {"u": user_id})  # noqa: F541
            await conn.execute(text(f"UPDATE user_limits SET {sets} WHERE user_id = :u"), {"u": user_id})
    return user_id


async def run_free_token_grant(engine: AsyncEngine) -> int:
    return await _run(engine, CONSENT_VERSION)


async def _tokens(engine: AsyncEngine, user_id: uuid.UUID) -> int:
    async with engine.connect() as conn:
        return await count_usable(conn, user_id, await db_now_ms(conn))


async def test_flag_off_grants_nothing(app_engine: AsyncEngine) -> None:
    user_id = await _consented_user(app_engine)
    assert await run_free_token_grant(app_engine) == 0
    assert await _tokens(app_engine, user_id) == 0


async def test_one_per_day_idempotent(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, FREE_TOKENS_ENABLED=True)
    users = [await _consented_user(app_engine) for _ in range(3)]
    assert await run_free_token_grant(app_engine) == 3
    assert await run_free_token_grant(app_engine) == 0  # the hourly re-run the same day
    assert [await _tokens(app_engine, u) for u in users] == [1, 1, 1]
    async with app_engine.connect() as conn:
        row = (
            await conn.execute(text("SELECT granted_at, expires_at, grant_day FROM free_tokens LIMIT 1"))
        ).one()
    assert row.expires_at - row.granted_at == TOKEN_VALIDITY
    assert row.grant_day == (row.granted_at + timedelta(hours=3)).date()  # Addis day


async def test_batches_cover_everyone(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, FREE_TOKENS_ENABLED=True)
    for _ in range(5):
        await _consented_user(app_engine)
    async with tx(app_engine) as conn:
        now = await db_now_ms(conn)
        v = CONSENT_VERSION
        first = await grant_daily_batch(conn, now, consent_version=v, limit=2)
        second = await grant_daily_batch(conn, now, consent_version=v, after=first.last_user_id, limit=2)
        third = await grant_daily_batch(conn, now, consent_version=v, after=second.last_user_id, limit=2)
        done = await grant_daily_batch(conn, now, consent_version=v, after=third.last_user_id, limit=2)
    assert [first.granted, second.granted, third.granted, done.granted] == [2, 2, 1, 0]
    assert done.last_user_id is None


async def test_cap_of_three_and_expired_or_used_dont_count(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, FREE_TOKENS_ENABLED=True)
    user_id = await _consented_user(app_engine)
    async with tx(app_engine) as conn:
        now = await db_now_ms(conn)
        for days_ago in (1, 2, 3):  # three held from earlier days
            granted = now - timedelta(days=days_ago)
            await conn.execute(
                text(
                    "INSERT INTO free_tokens (id, user_id, granted_at, expires_at, grant_day) "
                    "VALUES (:id, :u, :g, :e, :d)"
                ),
                {
                    "id": uuid7(),
                    "u": user_id,
                    "g": granted,
                    "e": granted + TOKEN_VALIDITY,
                    "d": granted.date(),
                },
            )
    assert await run_free_token_grant(app_engine) == 0
    assert await _tokens(app_engine, user_id) == 3
    async with app_engine.begin() as conn:  # one expires, one is used
        await conn.execute(
            text(
                "UPDATE free_tokens SET expires_at = granted_at + interval '1 ms' "
                "WHERE id = (SELECT id FROM free_tokens ORDER BY granted_at LIMIT 1)"
            )
        )
    assert await _tokens(app_engine, user_id) == 2
    assert await run_free_token_grant(app_engine) == 1
    assert await _tokens(app_engine, user_id) == 3


@pytest.mark.parametrize("who", ["unconsented", "old_version", "on_break", "excluded", "suspended"])
async def test_not_granted_to_ineligible(app_engine: AsyncEngine, clean_db: DbUrls, who: str) -> None:
    await set_test_flags(clean_db, FREE_TOKENS_ENABLED=True)
    if who == "on_break":
        user_id = await _consented_user(app_engine, break_until="1 day")
    elif who == "excluded":
        user_id = await _consented_user(app_engine, excluded_until="1 day")
    else:
        user_id = await _consented_user(app_engine)
        column = {
            "unconsented": "consent_at = NULL, consent_version = NULL",
            "old_version": "consent_version = '2025-01-01'",  # must re-accept before getting tokens again
            "suspended": "status = 'SUSPENDED'",
        }[who]
        async with app_engine.begin() as conn:
            await conn.execute(text(f"UPDATE users SET {column} WHERE id = :u"), {"u": user_id})
    assert await run_free_token_grant(app_engine) == 0
    assert await _tokens(app_engine, user_id) == 0


async def test_me_counts_usable_tokens(api: ApiRig, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, FREE_TOKENS_ENABLED=True)
    session = await api.consented_session()
    assert await run_free_token_grant(api.engine) == 1
    assert (await api.me(session))["freeTokens"] == 1


async def test_worker_job_and_schedule(
    app_engine: AsyncEngine, clean_db: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.shared import config

    monkeypatch.setenv("DATABASE_URL", clean_db.app)
    config.get_settings.cache_clear()
    try:
        await set_test_flags(clean_db, FREE_TOKENS_ENABLED=True)
        await _consented_user(app_engine)
        assert await grant_free_tokens({}) == 1
    finally:
        config.get_settings.cache_clear()
    jobs = [j for j in WorkerSettings.cron_jobs if j.coroutine is grant_free_tokens]
    assert len(jobs) == 1
    job = jobs[0]
    assert (job.minute, job.second, job.run_at_startup, job.unique) == ({5}, {0}, True, True)


async def test_overlapping_runs_are_refused(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    """Concurrency review: a run while another holds the grant lock does nothing (no cap race)."""
    await set_test_flags(clean_db, FREE_TOKENS_ENABLED=True)
    user_id = await _consented_user(app_engine)
    async with app_engine.connect() as other:
        assert (
            await other.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": FREE_TOKEN_GRANT_LOCK})
        ).scalar_one()
        await other.commit()
        assert await run_free_token_grant(app_engine) == 0
        await other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": FREE_TOKEN_GRANT_LOCK})
        await other.commit()
    assert await run_free_token_grant(app_engine) == 1
    assert await _tokens(app_engine, user_id) == 1
