"""Review X8 (S-H4): whoever can write to Redis can't run code in the worker that holds telebirr's keys."""

from __future__ import annotations

import pickle
import time
from typing import Any, cast

import pytest
from arq.connections import ArqRedis
from arq.worker import Worker, func, get_kwargs

from app.entrypoints.worker import WorkerSettings

pytestmark = pytest.mark.slow

RAN: list[str] = []


def _gadget() -> None:
    RAN.append("pickle")


class _Gadget:
    def __reduce__(self) -> tuple[Any, tuple[()]]:
        return (_gadget, ())


async def test_pickle_in_the_queue_never_runs_and_json_jobs_do(redis_url: str) -> None:
    RAN.clear()
    settings = cast(dict[str, Any], get_kwargs(cast(Any, WorkerSettings)))
    serializer, deserializer = settings.get("job_serializer"), settings.get("job_deserializer")

    async def harmless(ctx: dict[Any, Any]) -> int:
        RAN.append("job")
        return 1

    pool: ArqRedis = ArqRedis.from_url(redis_url)
    await pool.flushdb()
    pool.job_serializer, pool.job_deserializer = serializer, deserializer
    now_ms = int(time.time() * 1000)
    forged = pickle.dumps({"t": 0, "f": "harmless", "a": (_Gadget(),), "k": {}, "et": now_ms})
    await pool.set("arq:job:forged", forged)
    await pool.zadd("arq:queue", {"forged": now_ms - 1000})
    await pool.enqueue_job("harmless")
    worker = Worker(
        functions=[func(harmless, name="harmless")],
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
    assert "pickle" not in RAN
    assert RAN == ["job"]
