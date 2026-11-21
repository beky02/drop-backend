"""Background worker process: `arq app.entrypoints.worker.WorkerSettings`.

Non-critical jobs only (reconciliation, SMS/push, nightly invariants, daily hash, claim reminders).
Clock-critical work lives in the engine, which never depends on Redis.
"""

from __future__ import annotations

from datetime import UTC, tzinfo
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.free_tokens.interface import grant_daily_batch
from app.modules.invariants.interface import check_all, report
from app.shared.config import get_settings
from app.shared.db import assert_deployment_env, create_engine, db_now_ms, snapshot, tx
from app.shared.logging import configure_logging, get_logger
from app.shared.observability import init_sentry

log = get_logger("worker")


async def heartbeat(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> None:  # arq WorkerCoroutine
    log.info("worker_heartbeat")


async def nightly_invariants(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """TDD §4 invariants as `drop_readonly` in one REPEATABLE READ snapshot; logs, alerts Sentry on errors."""
    engine = create_engine(get_settings().database_readonly_url, pool_size=1, max_overflow=0)
    try:
        async with snapshot(engine) as conn:
            violations = await check_all(conn)
    finally:
        await engine.dispose()
    return report(violations)


async def run_free_token_grant(engine: AsyncEngine) -> int:
    """Grant today's free token to every eligible user, in keyset batches (one transaction each).

    `now` is read once from the DB clock, so every batch grants for the same Addis day. Idempotent per day.
    """
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    total, after = 0, None
    while True:
        async with tx(engine) as conn:
            batch = await grant_daily_batch(conn, now, after=after)
        total += batch.granted
        if batch.last_user_id is None:
            return total
        after = batch.last_user_id


async def grant_free_tokens(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """Hourly (and at startup): PRD §7.3 daily free token, behind FREE_TOKENS_ENABLED, as the app role."""
    engine = create_engine(get_settings().database_url, pool_size=1, max_overflow=0)
    try:
        granted = await run_free_token_grant(engine)
    finally:
        await engine.dispose()
    log.info("free_tokens_granted", granted=granted)
    return granted


async def startup(_ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "worker")
    engine = create_engine(settings.database_readonly_url, pool_size=1, max_overflow=0)
    try:
        async with snapshot(engine) as conn:
            await assert_deployment_env(conn, settings.drop_env)
    finally:
        await engine.dispose()
    log.info("worker_started")


class WorkerSettings:
    functions: ClassVar[list[Any]] = [nightly_invariants, grant_free_tokens]
    cron_jobs: ClassVar[list[Any]] = [
        cron(heartbeat, second={0}, run_at_startup=True),
        cron(nightly_invariants, hour={23}, minute={0}, second={0}),  # 02:00 Africa/Addis_Ababa (UTC+3)
        # B04: hourly + at startup; one token per Addis day (grant_day unique), so re-runs are no-ops
        cron(grant_free_tokens, minute={5}, second={0}, run_at_startup=True, unique=True),
    ]
    on_startup = startup
    timezone: ClassVar[tzinfo] = UTC  # cron hours are UTC whatever the host's timezone
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
