"""B09d (S2-6, S2-10): a malformed queue entry is discarded and the worker keeps running its jobs; a failing
job leaves no payload text in the worker's log.

Starts from `docs/tasks/B09/probes/security.py.txt` (N6).
"""

from __future__ import annotations

import logging
import time
from typing import Any, cast

import pytest
from arq.connections import ArqRedis
from arq.cron import cron
from arq.worker import Worker, func, get_kwargs

from app.entrypoints.worker import WorkerSettings

pytestmark = pytest.mark.slow

MARKER = "TRADE-7f3c9a"  # what a payload would carry: a trade number
XFAIL = pytest.mark.xfail(strict=True, reason="B09d review finding 1: fixed by the next commit")
CRON_RAN: list[str] = []


async def cron_probe(ctx: dict[Any, Any]) -> None:  # module level: its cron name is `cron:cron_probe`
    CRON_RAN.append("cron")


BAD = [
    b'{"f":[]}',
    b'{"t":"x","f":"harmless","a":[],"k":{},"et":1}',
    b'{"t":0,"f":[],"a":[],"k":{},"et":1}',
    b'{"t":0,"f":"harmless","a":[],"k":{},"et":"x"}',
    b'{"t":true,"f":"harmless","a":[],"k":{},"et":1}',
    b'{"t":0,"f":"harmless","a":{},"k":[],"et":1}',
    b"[1,2,3]",
    b"\xff\xfe not utf-8",
    b'{"t":0,"f":"' + b"x" * 500 + b'","a":[],"k":{},"et":1}',
]


def _serializers() -> tuple[Any, Any]:
    settings = cast(dict[str, Any], get_kwargs(cast(Any, WorkerSettings)))
    return settings["job_serializer"], settings["job_deserializer"]


async def _pool(redis_url: str) -> ArqRedis:
    serializer, deserializer = _serializers()
    pool: ArqRedis = ArqRedis.from_url(redis_url)
    await pool.flushdb()
    pool.job_serializer, pool.job_deserializer = serializer, deserializer
    return pool


async def _run(pool: ArqRedis, *functions: Any, cron_jobs: list[Any] | None = None) -> None:
    serializer, deserializer = _serializers()
    worker = Worker(
        functions=list(functions),
        cron_jobs=cron_jobs,
        redis_pool=pool,
        job_serializer=serializer,
        job_deserializer=deserializer,
        burst=True,
        handle_signals=False,
        poll_delay=0.05,
    )
    try:
        await worker.main()
    finally:
        await worker.close()


async def test_bad_entries_are_discarded_and_jobs_run(redis_url: str) -> None:
    ran: list[str] = []

    async def harmless(ctx: dict[Any, Any]) -> int:
        ran.append("job")
        return 1

    pool = await _pool(redis_url)
    now_ms = int(time.time() * 1000)
    for n, raw in enumerate(BAD):
        await pool.set(f"arq:job:bad{n}", raw)
        await pool.zadd("arq:queue", {f"bad{n}": now_ms - 1000 + n})
    await pool.enqueue_job("harmless")
    await pool.enqueue_job("harmless")
    await _run(pool, func(harmless, name="harmless"))  # returns: nothing stopped it
    assert ran == ["job", "job"]
    assert [key for n in range(len(BAD)) if await pool.exists(key := f"arq:job:bad{n}")] == []
    assert await pool.zcard("arq:queue") == 0
    await pool.aclose()


@XFAIL
async def test_cron_jobs_still_run(redis_url: str) -> None:
    """Review finding 1: the queue's checks must let arq's own cron jobs through, as the worker runs them."""
    CRON_RAN.clear()
    pool = await _pool(redis_url)
    await _run(pool, cron_jobs=[cron(cron_probe, second={0}, run_at_startup=True, unique=True)])
    assert CRON_RAN == ["cron"]
    await pool.aclose()


async def test_failed_job_logs_no_payload_text(redis_url: str, caplog: pytest.LogCaptureFixture) -> None:
    async def broken(ctx: dict[Any, Any]) -> None:
        try:
            raise KeyError(f"Key (telebirr_trade_no)=({MARKER})")
        except KeyError as cause:
            detail = f"DETAIL:  Key (telebirr_trade_no)=({MARKER})"
            raise RuntimeError(f'duplicate key value violates unique constraint "x"\n{detail}') from cause

    pool = await _pool(redis_url)
    await pool.enqueue_job("broken")
    with caplog.at_level(logging.INFO, logger="arq"):
        await _run(pool, func(broken, name="broken", max_tries=1))
    failed = [r for r in caplog.records if r.name.startswith("arq") and r.levelno >= logging.ERROR]
    assert failed, "the failure is still logged"
    for record in caplog.records:
        text = record.getMessage() + (
            logging.Formatter().formatException(record.exc_info) if record.exc_info else ""
        )
        text += record.exc_text or ""
        assert MARKER not in text, text
    assert any("RuntimeError" in r.getMessage() or "RuntimeError" in (r.exc_text or "") for r in failed)
    await pool.aclose()
