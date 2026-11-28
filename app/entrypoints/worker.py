"""Background worker process: `arq app.entrypoints.worker.WorkerSettings`.

Non-critical jobs only (reconciliation, SMS/push, nightly invariants, daily hash, claim reminders).
Clock-critical work lives in the engine, which never depends on Redis.

B10: `notifications_tick` every 5 s (reminders, the `drops` topic read from the outbox table),
`send_notifications` every 5 s (sending), `forfeit_expired_claims` every minute (the 14-day deadline),
`purge_claim_contacts` daily (90 days). Rows carry their own state, so a missed or overlapping run is harmless
(leases, row locks, the cursor's SKIP LOCKED). arq's `unique` keys a cron run by its scheduled time, so it
does not stop a slow run from overlapping the next one (B10 concurrency review M2).

B11: `publish_daily_roots` every 5 minutes (and at startup): each past Addis day's root once it is due, from
00:05 Addis the next day (plan D2). A published day never changes, so a run that overlaps another or repeats
is harmless (an advisory lock, then the day's PRIMARY KEY).

B22a: `inbox_outbid` every 5 s writes the inbox's OUTBID rows from the committed bids of running drops (a
progress row per drop, SKIP LOCKED: an overlapping run skips a drop being read), and `purge_inbox` hourly
deletes notices 90 days old. The result and cancel notices ride on `notifications_tick`'s event step.

B18a: no free-token grant job any more (paid bids only, O36: the server never grants a token).

B16: `purge_auth_secrets` every minute deletes the phone login's expired replay state, dead codes, idle
numbers, sends older than 24 h and spent sign-up tokens (ADR-018 D5). Idempotent: a missed or repeated run is
harmless. No login code ever reaches this process: the API sends it straight to the SMS port (ADR-018 D3).

B09 payments (ADR-015, ADR-016): reconciliation (every minute), credits of payments waiting for room (every
10 s) and the daily settlement reconcile. Each is safe to overlap (leases, row locks), and nothing is enqueued
from a request: if Redis stops, the rows wait. No job can pay out.

The queue is JSON, never pickle (B09 review X8): this process holds telebirr's keys, and loading a pickle runs
whatever wrote it.
"""

from __future__ import annotations

import json
import logging
import math
import re
import traceback
from datetime import UTC, tzinfo
from typing import Any, ClassVar, Final

from arq import cron
from arq.connections import RedisSettings

from app.adapters.push import build_push
from app.adapters.sms import build_sms
from app.adapters.telebirr import build_telebirr
from app.modules.auth.interface import purge_expired_logins
from app.modules.claims.interface import forfeit_expired, purge_contacts
from app.modules.invariants.interface import check_all, report
from app.modules.notifications.interface import NotifyConfig, outbid_pass, purge_inbox
from app.modules.notifications.interface import fan_out as notify_fan_out
from app.modules.notifications.interface import send as notify_send
from app.modules.public_log.interface import publish_daily_roots as publish_roots
from app.modules.topups.interface import credit_waiting, reconcile, settle_accounts, watch_unverified
from app.shared.config import get_settings
from app.shared.db import assert_deployment_env, create_engine, snapshot
from app.shared.logging import configure_logging, get_logger
from app.shared.observability import init_sentry

log = get_logger("worker")


def serialize_job(value: dict[str, Any]) -> bytes:
    """arq's job and result records. Anything JSON can't hold (an exception) becomes its type's name (rule 11:
    never its message)."""
    return json.dumps(value, default=lambda other: type(other).__name__).encode("utf-8")


_JOB_KEYS: Final = frozenset({"t", "f", "a", "k", "et"})  # arq's job record
_RESULT_KEYS: Final = _JOB_KEYS | {"s", "r", "st", "ft"}  # arq's result record, plus optional `q` and `id`
# arq queues a cron job under `cron:<function name>` (review finding 1). An unknown name is arq's own
# "function not found": the entry is dropped and the worker goes on.
_FUNCTION_NAME: Final = re.compile(r"(?:cron:)?[a-z_][a-z0-9_]{0,63}")
MAX_MS: Final = (
    4_102_444_800_000  # 2100-01-01: arq turns these into datetimes outside its own `try` (finding 2)
)
MAX_TRY: Final = 1000


def _count(value: object, top: int = MAX_MS) -> bool:
    return type(value) is int and 0 <= value <= top


def deserialize_job(raw: bytes) -> dict[str, Any]:
    """Only the shapes arq writes (B09d, S2-6). Anything else raises, so arq discards it as "deserializing
    failed": a wrong type that got through would raise inside arq's poll loop and stop the worker."""
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("a job is an object")
    keys = set(value)
    is_result = keys != _JOB_KEYS
    shaped = keys.issuperset(_RESULT_KEYS) and keys.issubset(_RESULT_KEYS | {"q", "id"})
    if is_result and not shaped:
        raise ValueError("not a job or result record")
    if not (value["t"] is None or _count(value["t"], MAX_TRY)) or not _count(value["et"]):
        raise ValueError("bad try or enqueue time")
    name = value["f"]
    if type(name) is not str or _FUNCTION_NAME.fullmatch(name) is None:
        raise ValueError("bad function name")
    if type(value["a"]) is not list or type(value["k"]) is not dict:
        raise ValueError("bad arguments")
    if is_result and (
        type(value["s"]) is not bool
        or not _count(value["st"])
        or not _count(value["ft"])
        or any(type(value.get(key, "")) is not str for key in ("q", "id"))
    ):
        raise ValueError("bad result record")
    return value


class _NoErrorText(logging.Filter):
    """arq's own lines (B09d, S2-10): an exception in a record's arguments becomes its type's name, and a
    traceback keeps its frames and exception types without their messages. A driver's message carries row data
    ("Key (telebirr_trade_no)=(…)"), which no log may hold (rule 11)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(type(a).__name__ if isinstance(a, BaseException) else a for a in record.args)
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = _types_and_frames(record.exc_info[1])
            record.exc_info = None
        return True


def _types_and_frames(exc: BaseException) -> str:
    lines: list[str] = []
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        frames = traceback.extract_tb(current.__traceback__)[-12:]
        lines.append(type(current).__name__ + ": " + " < ".join(f"{f.name} ({f.lineno})" for f in frames))
        current = current.__cause__ or current.__context__
    return "\n".join(lines)


ARQ_LOGGERS: Final = ("arq.worker", "arq.jobs", "arq.connections", "arq.utils", "arq.cron")


def quiet_job_errors() -> None:
    """Install `_NoErrorText` on arq's loggers (idempotent). At import, and again at startup."""
    for name in ARQ_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, _NoErrorText) for f in logger.filters):
            logger.addFilter(_NoErrorText())


quiet_job_errors()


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


# B09b (K2-8). Reconciliation holds one connection per call at most, and one for its claims. Besides: the 8
# waiting credits at once, settlement, the run's alert query and a spare. A run that overlaps the next tick
# (a startup run) has its calls bounded by the same concurrency each.
PAYMENTS_POOL_BASE = 8
PAYMENTS_POOL_EXTRA = 12  # pool_size + max_overflow = RECONCILE_CONCURRENCY + this
PAYMENTS_STATEMENT_TIMEOUT_MS = "5000"  # no statement of these jobs needs more; a stuck one ends
TELEBIRR_SPARE = 2


async def reconcile_topups(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """TDD §2.2 step 6, every minute (plan D1): ask telebirr about orders whose notify hasn't arrived."""
    return await reconcile(
        ctx["payments_engine"],
        ctx["telebirr"],
        timeout_ms=ctx["telebirr_timeout_ms"],
        concurrency=ctx["reconcile_concurrency"],
        aligned=ctx.get("reconcile_aligned", True),  # False only in tests
    )


async def credit_waiting_topups(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """TDD §2.3: payments waiting for room under the cap are credited once there is room."""
    return await credit_waiting(ctx["payments_engine"])


async def reconcile_settlement(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> bool:
    """TDD §2.2 step 6, daily: telebirr's settlement report against our records."""
    return await settle_accounts(ctx["payments_engine"], ctx["telebirr"])


async def watch_webhook_growth(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B09d (S2-15), hourly: alert when the last hour stored more unverified webhook bodies than expected."""
    growth = await watch_unverified(ctx["payments_engine"], get_settings().webhook_unverified_alert_per_hour)
    return growth.rows


async def notifications_tick(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B10, every 5 s: reminders, then the `drops` topic from the outbox (a tick that overlaps the next one is
    harmless: the second skips the events step). Logs counts only."""
    reminders, events = await notify_fan_out(ctx["jobs_engine"], ctx["notify_config"])
    if reminders or events:
        log.info("notifications_queued", reminders=reminders, events=events)
    return reminders + events


async def send_notifications(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B10, every 5 s: one send pass (its own job, with a timeout longer than a lease). Logs counts and error
    types only (never a number, an open id or a text)."""
    sent = await notify_send(ctx["jobs_engine"], ctx["sms"], ctx["push"], ctx["notify_config"])
    if sent.sent or sent.retried or sent.failed or sent.expired:
        log.info(
            "notifications_sent",
            sent=sent.sent,
            retried=sent.retried,
            failed=sent.failed,
            skipped=sent.skipped,
            expired=sent.expired,
            errors=sent.errors,
        )
    return sent.sent


async def forfeit_expired_claims(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B10, every minute: UNCLAIMED and UNREACHABLE awards past their 14 days → FORFEITED (plan D1)."""
    return await forfeit_expired(ctx["jobs_engine"])


async def purge_claim_contacts(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B10, daily: contact phones of claims that ended 90 days ago are deleted (TDD §8.2)."""
    return await purge_contacts(ctx["jobs_engine"])


async def purge_auth_secrets(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B16, every minute: the phone login's replay state, dead codes, idle numbers, sends older than 24 h and
    spent sign-up tokens are deleted once they expire (ADR-018 D5). Logs counts only."""
    return (await purge_expired_logins(ctx["jobs_engine"])).total


async def inbox_outbid(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B22a, every 5 s: the inbox's OUTBID rows from committed bids (plan D2, D7). Logs counts only."""
    result = await outbid_pass(ctx["jobs_engine"])
    if result.written or result.failed:
        log.info("inbox_outbids", drops=result.drops, written=result.written, failed=result.failed)
    return result.written


async def purge_old_notices(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B22a, hourly: inbox notices 90 days old are deleted (plan D6). Logs counts only."""
    result = await purge_inbox(ctx["jobs_engine"])
    if result.notices or result.progress:
        log.info("inbox_purged", notices=result.notices, progress=result.progress)
    return result.notices


# the tick (its cursor holder and one event transaction), the sender, the OUTBID pass (B22a) and two spares
# for the minute jobs and the purges (B22a concurrency review NIT-3); nothing holds one while it sends
NOTIFY_POOL = 6


async def publish_daily_roots(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> int:
    """B11: publish every Addis day that is due (TDD §8.1: at 00:05), as the app role, on one connection of
    its own (each day's transaction takes the publishing lock). A day that can't be published is logged by the
    publisher every run and alerted hourly; logs carry days and drop ids only."""
    engine = create_engine(
        get_settings().database_url,
        pool_size=1,
        max_overflow=0,
        server_settings={"statement_timeout": PAYMENTS_STATEMENT_TIMEOUT_MS},
    )
    try:
        run = await publish_roots(engine)
    finally:
        await engine.dispose()
    if run.published:
        log.info("daily_roots_run", published=[d.isoformat() for d in run.published])
    return len(run.published)


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    quiet_job_errors()
    init_sentry(settings, "worker")
    engine = create_engine(settings.database_readonly_url, pool_size=1, max_overflow=0)
    try:
        async with snapshot(engine) as conn:
            await assert_deployment_env(conn, settings.drop_env)
    finally:
        await engine.dispose()
    # B10: notifications and the claim jobs (created before the payments pool)
    ctx["sms"] = build_sms(settings)
    ctx["push"] = build_push(settings)
    if settings.sms_mode == "gateway":
        log.warning("sms_gateway_not_configured")  # plan D10: SMS rows wait, retry and expire
    ctx["notify_config"] = NotifyConfig(
        push_available=ctx["push"].available,
        consent_version=settings.consent_version,
        support_phone=settings.support_phone,
        concurrency=settings.notify_send_concurrency,
        batch=settings.notify_send_batch,
        lease_s=settings.notify_lease_s,
        cursor_lag_s=settings.notify_cursor_lag_s,
        send_timeout_s=settings.notify_send_timeout_s,
    )
    ctx["jobs_engine"] = create_engine(
        settings.database_url,
        pool_size=NOTIFY_POOL,
        max_overflow=0,
        server_settings={"statement_timeout": PAYMENTS_STATEMENT_TIMEOUT_MS},
    )
    concurrency = settings.reconcile_concurrency
    # B09b (K2-8): reconciliation's calls at once, plus settlement and one spare
    ctx["telebirr"] = build_telebirr(settings, max_connections=concurrency + TELEBIRR_SPARE)
    ctx["telebirr_timeout_ms"] = math.ceil(settings.telebirr_timeout_s * 1000)
    ctx["reconcile_concurrency"] = concurrency
    ctx["payments_engine"] = create_engine(
        settings.database_url,
        pool_size=PAYMENTS_POOL_BASE,
        max_overflow=concurrency + PAYMENTS_POOL_EXTRA - PAYMENTS_POOL_BASE,
        server_settings={"statement_timeout": PAYMENTS_STATEMENT_TIMEOUT_MS},
    )
    log.info("worker_started")


async def shutdown(ctx: dict[str, Any]) -> None:
    if (telebirr := ctx.get("telebirr")) is not None:
        await telebirr.aclose()
    if (engine := ctx.get("payments_engine")) is not None:
        await engine.dispose()
    for port in ("sms", "push"):
        if (adapter := ctx.get(port)) is not None:
            await adapter.aclose()
    if (jobs := ctx.get("jobs_engine")) is not None:
        await jobs.dispose()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        nightly_invariants,
        reconcile_topups,
        credit_waiting_topups,
        reconcile_settlement,
        watch_webhook_growth,
        notifications_tick,
        send_notifications,
        forfeit_expired_claims,
        purge_claim_contacts,
        publish_daily_roots,
        purge_auth_secrets,
        inbox_outbid,
        purge_old_notices,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(heartbeat, second={0}, run_at_startup=True),
        cron(nightly_invariants, hour={23}, minute={0}, second={0}),  # 02:00 Africa/Addis_Ababa (UTC+3)
        # B09. max_tries=1: the rows carry their own retry times
        cron(reconcile_topups, second={0}, run_at_startup=True, unique=True, timeout=120, max_tries=1),
        cron(credit_waiting_topups, second=set(range(0, 60, 10)), unique=True, timeout=120, max_tries=1),
        # 03:30 Africa/Addis_Ababa, after the day it reports on has closed
        cron(reconcile_settlement, hour={0}, minute={30}, second={0}, unique=True, timeout=1800, max_tries=1),
        cron(watch_webhook_growth, minute={20}, second={0}, unique=True, timeout=60, max_tries=1),  # B09d
        # B10: the rows carry their own retries and leases, so max_tries=1
        cron(
            notifications_tick,
            second=set(range(0, 60, 5)),
            run_at_startup=True,
            unique=True,
            timeout=60,
            max_tries=1,
        ),
        # a pass ends inside its lease (settings check); the timeout only ends a pass that hangs
        cron(
            send_notifications,
            second=set(range(2, 60, 5)),
            unique=True,
            timeout=get_settings().notify_lease_s + 30,
            max_tries=1,
        ),
        # B22a: progress rows and the seq guard make an overlapping or repeated run harmless
        cron(inbox_outbid, second=set(range(3, 60, 5)), unique=True, timeout=60, max_tries=1),
        cron(purge_old_notices, minute={50}, second={20}, unique=True, timeout=600, max_tries=1),
        cron(forfeit_expired_claims, second={30}, unique=True, timeout=120, max_tries=1),
        cron(purge_auth_secrets, second={40}, unique=True, timeout=60, max_tries=1),  # B16
        # 04:10 Africa/Addis_Ababa
        cron(purge_claim_contacts, hour={1}, minute={10}, second={0}, unique=True, timeout=600, max_tries=1),
        # B11: every 5 minutes; a day is due from 00:05 Africa/Addis_Ababa (21:05 UTC) the next day, by the DB
        # clock: second 10 leaves room for a worker clock a little ahead of the database's (review C7)
        cron(
            publish_daily_roots,
            minute=set(range(0, 60, 5)),
            second={10},
            run_at_startup=True,
            unique=True,
            timeout=300,
            max_tries=1,
        ),
    ]
    job_serializer = serialize_job
    job_deserializer = deserialize_job
    on_startup = startup
    on_shutdown = shutdown
    timezone: ClassVar[tzinfo] = UTC  # cron hours are UTC whatever the host's timezone
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
