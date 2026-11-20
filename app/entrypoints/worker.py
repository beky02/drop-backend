"""Background worker process: `arq app.entrypoints.worker.WorkerSettings`.

Non-critical jobs only (reconciliation, SMS/push, nightly invariants, daily hash, claim reminders).
Clock-critical work lives in the engine, which never depends on Redis.
"""

from __future__ import annotations

from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings

from app.shared.config import get_settings
from app.shared.logging import configure_logging, get_logger
from app.shared.observability import init_sentry

log = get_logger("worker")


async def heartbeat(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> None:  # arq WorkerCoroutine
    log.info("worker_heartbeat")


async def startup(_ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "worker")
    log.info("worker_started")


class WorkerSettings:
    functions: ClassVar[list[Any]] = []
    cron_jobs: ClassVar[list[Any]] = [cron(heartbeat, second={0}, run_at_startup=True)]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
