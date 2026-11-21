"""Background worker process: `arq app.entrypoints.worker.WorkerSettings`.

Non-critical jobs only (reconciliation, SMS/push, nightly invariants, daily hash, claim reminders).
Clock-critical work lives in the engine, which never depends on Redis.
"""

from __future__ import annotations

from datetime import UTC, tzinfo
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings

from app.modules.invariants.interface import check_all, report
from app.shared.config import get_settings
from app.shared.db import assert_deployment_env, create_engine, snapshot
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
    functions: ClassVar[list[Any]] = [nightly_invariants]
    cron_jobs: ClassVar[list[Any]] = [
        cron(heartbeat, second={0}, run_at_startup=True),
        cron(nightly_invariants, hour={23}, minute={0}, second={0}),  # 02:00 Africa/Addis_Ababa (UTC+3)
    ]
    on_startup = startup
    timezone: ClassVar[tzinfo] = UTC  # cron hours are UTC whatever the host's timezone
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
