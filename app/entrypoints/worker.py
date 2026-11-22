"""Background worker process: `arq app.entrypoints.worker.WorkerSettings`.

Non-critical jobs only (reconciliation, SMS/push, nightly invariants, daily hash, claim reminders).
Clock-critical work lives in the engine, which never depends on Redis.

B09 payments (ADR-015): reconciliation (every minute), refunds (every 10 s) and the daily settlement
reconcile. Each claims its rows in Postgres with a lease (`FOR UPDATE SKIP LOCKED`), so overlapping runs or
several workers are safe, and nothing is enqueued from a request: if Redis stops, the rows wait.

The queue is JSON, never pickle (B09 review X8): this process holds telebirr's keys, and loading a pickle runs
whatever wrote it.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, tzinfo
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.telebirr import build_telebirr
from app.modules.free_tokens.interface import grant_daily_batch
from app.modules.invariants.interface import check_all, report
from app.modules.topups.interface import reconcile, send_refunds, settle_accounts
from app.shared.config import get_settings
from app.shared.db import assert_deployment_env, create_engine, db_now_ms, snapshot, tx
from app.shared.logging import configure_logging, get_logger
from app.shared.observability import init_sentry

log = get_logger("worker")


def serialize_job(value: dict[str, Any]) -> bytes:
    """arq's job and result records. Anything JSON can't hold (an exception) becomes its type's name (rule 11:
    never its message)."""
    return json.dumps(value, default=lambda other: type(other).__name__).encode("utf-8")


def deserialize_job(raw: bytes) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(raw.decode("utf-8"))
    return value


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


FREE_TOKEN_GRANT_LOCK = 4_204_001  # pg advisory lock key: one grant run at a time across workers


async def run_free_token_grant(engine: AsyncEngine, consent_version: str) -> int:
    """Grant today's free token to every eligible user, in keyset batches (one transaction each).

    `now` is read once from the DB clock, so every batch grants for the same Addis day; idempotent per day.
    A session advisory lock keeps runs from overlapping (a long startup run and the hourly tick could
    otherwise both count a user's tokens before either granted, and pass the 3-held cap). Needs two pool
    connections: one holds the lock, one runs the batches.
    """
    async with engine.connect() as lock_conn:
        locked = (
            await lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": FREE_TOKEN_GRANT_LOCK})
        ).scalar_one()
        await lock_conn.commit()
        if not locked:
            log.info("free_tokens_grant_skipped", reason="another run holds the lock")
            return 0
        try:
            now = await db_now_ms(lock_conn)
            await lock_conn.commit()
            total, after = 0, None
            while True:
                async with tx(engine) as conn:
                    batch = await grant_daily_batch(conn, now, consent_version=consent_version, after=after)
                total += batch.granted
                if batch.last_user_id is None:
                    return total
                after = batch.last_user_id
        finally:
            await lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": FREE_TOKEN_GRANT_LOCK})
            await lock_conn.commit()


async def grant_free_tokens(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """Hourly (and at startup): PRD §7.3 daily free token, behind FREE_TOKENS_ENABLED, as the app role."""
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0)
    try:
        granted = await run_free_token_grant(engine, settings.consent_version)
    finally:
        await engine.dispose()
    log.info("free_tokens_granted", granted=granted)
    return granted


async def reconcile_topups(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """TDD §2.2 step 6, every minute (plan D1): ask telebirr about orders whose notify hasn't arrived."""
    return await reconcile(
        ctx["payments_engine"],
        ctx["telebirr"],
        timeout_ms=ctx["telebirr_timeout_ms"],
        concurrency=ctx["reconcile_concurrency"],
    )


async def process_refunds(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """TDD §2.3: send queued refunds, retry unknown outcomes, reversals and overdue cases."""
    return await send_refunds(ctx["payments_engine"], ctx["telebirr"], ctx["refund_notify_url"])


async def reconcile_settlement(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> bool:
    """TDD §2.2 step 6, daily: telebirr's settlement report against our records."""
    return await settle_accounts(ctx["payments_engine"], ctx["telebirr"])


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "worker")
    engine = create_engine(settings.database_readonly_url, pool_size=1, max_overflow=0)
    try:
        async with snapshot(engine) as conn:
            await assert_deployment_env(conn, settings.drop_env)
    finally:
        await engine.dispose()
    ctx["telebirr"] = build_telebirr(settings)
    ctx["refund_notify_url"] = settings.telebirr_refund_notify_url
    ctx["telebirr_timeout_ms"] = math.ceil(settings.telebirr_timeout_s * 1000)
    ctx["reconcile_concurrency"] = settings.reconcile_concurrency
    # reconciliation's pool, 8 refunds at once, and a few jobs can overlap
    ctx["payments_engine"] = create_engine(
        settings.database_url, pool_size=16, max_overflow=settings.reconcile_concurrency + 8
    )
    log.info("worker_started")


async def shutdown(ctx: dict[str, Any]) -> None:
    if (telebirr := ctx.get("telebirr")) is not None:
        await telebirr.aclose()
    if (engine := ctx.get("payments_engine")) is not None:
        await engine.dispose()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        nightly_invariants,
        grant_free_tokens,
        reconcile_topups,
        process_refunds,
        reconcile_settlement,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(heartbeat, second={0}, run_at_startup=True),
        cron(nightly_invariants, hour={23}, minute={0}, second={0}),  # 02:00 Africa/Addis_Ababa (UTC+3)
        # B04: hourly + at startup; one token per Addis day (grant_day unique), so re-runs are no-ops
        cron(grant_free_tokens, minute={5}, second={0}, run_at_startup=True, unique=True),
        # B09. max_tries=1: the rows carry their own retry times
        cron(reconcile_topups, second={0}, run_at_startup=True, unique=True, timeout=120, max_tries=1),
        cron(process_refunds, second=set(range(0, 60, 10)), unique=True, timeout=120, max_tries=1),
        # 03:30 Africa/Addis_Ababa, after the day it reports on has closed
        cron(reconcile_settlement, hour={0}, minute={30}, second={0}, unique=True, timeout=1800, max_tries=1),
    ]
    job_serializer = serialize_job
    job_deserializer = deserialize_job
    on_startup = startup
    on_shutdown = shutdown
    timezone: ClassVar[tzinfo] = UTC  # cron hours are UTC whatever the host's timezone
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
