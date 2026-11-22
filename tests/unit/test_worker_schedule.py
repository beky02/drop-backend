"""B09 worker crons: criterion 3's proof assumes a minute tick, so the tick itself is pinned here."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

from arq.cron import next_cron

from app.entrypoints.worker import (
    WorkerSettings,
    credit_waiting_topups,
    reconcile_settlement,
    reconcile_topups,
    shutdown,
)


def _job(coroutine: object) -> Any:
    (job,) = [j for j in WorkerSettings.cron_jobs if j.coroutine is coroutine]
    assert coroutine in WorkerSettings.functions
    assert job.max_tries == 1  # the rows carry their own retries
    assert job.unique
    return job


def _runs(job: Any, n: int) -> list[datetime]:
    at, out = datetime(2026, 11, 22, 10, 7, 33, tzinfo=UTC), []
    for _ in range(n):
        at = next_cron(at, hour=job.hour, minute=job.minute, second=job.second).replace(microsecond=0)
        out.append(at)
        at += timedelta(seconds=1)
    return out


def test_reconcile_runs_every_minute() -> None:
    job = _job(reconcile_topups)
    runs = _runs(job, 60)
    assert {b - a for a, b in pairwise(runs)} == {timedelta(minutes=1)}
    assert job.run_at_startup


def test_waiting_credits_run_every_10_seconds() -> None:
    runs = _runs(_job(credit_waiting_topups), 30)
    assert {b - a for a, b in pairwise(runs)} == {timedelta(seconds=10)}


def test_settlement_runs_daily_at_0330_addis() -> None:
    runs = _runs(_job(reconcile_settlement), 3)
    assert [(r.hour, r.minute) for r in runs] == [(0, 30)] * 3  # 03:30 in Addis Ababa (UTC+3)
    assert {b - a for a, b in pairwise(runs)} == {timedelta(days=1)}


async def test_shutdown_closes_what_startup_opened() -> None:
    closed: list[str] = []

    class Port:
        async def aclose(self) -> None:
            closed.append("telebirr")

    class Engine:
        async def dispose(self) -> None:
            closed.append("engine")

    await shutdown({"telebirr": Port(), "payments_engine": Engine()})
    assert closed == ["telebirr", "engine"]
    assert WorkerSettings.on_shutdown is shutdown
