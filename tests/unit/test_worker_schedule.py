"""B09 worker crons: criterion 3's proof assumes a minute tick, so the tick itself is pinned here."""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

import pytest
from arq.cron import next_cron

import app.entrypoints.worker as worker
from app.entrypoints.worker import (
    WorkerSettings,
    credit_waiting_topups,
    forfeit_expired_claims,
    inbox_outbid,
    notifications_tick,
    publish_daily_roots,
    purge_auth_secrets,
    purge_claim_contacts,
    purge_old_notices,
    reconcile_settlement,
    reconcile_topups,
    send_notifications,
    shutdown,
)
from app.shared.config import get_settings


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


def test_b10_jobs_registered() -> None:
    """B10: the notification tick every 5 s (the 1-minute reminder lands within ~10 s), the 14-day forfeit
    every minute, the 90-day purge daily at 04:10 Addis."""
    tick = _job(notifications_tick)
    assert {b - a for a, b in pairwise(_runs(tick, 30))} == {timedelta(seconds=5)}
    assert tick.run_at_startup
    sender = _job(send_notifications)
    assert {b - a for a, b in pairwise(_runs(sender, 30))} == {timedelta(seconds=5)}
    assert sender.timeout_s > get_settings().notify_lease_s  # arq never cuts a pass that is inside its lease
    assert {b - a for a, b in pairwise(_runs(_job(forfeit_expired_claims), 30))} == {timedelta(minutes=1)}
    purge = _runs(_job(purge_claim_contacts), 3)
    assert [(r.hour, r.minute) for r in purge] == [(1, 10)] * 3  # 04:10 in Addis Ababa (UTC+3)


def test_b22a_jobs_registered() -> None:
    """B22a: the OUTBID pass every 5 s (between the tick and the sender), the inbox's 90-day purge hourly."""
    outbid = _runs(_job(inbox_outbid), 30)
    assert {b - a for a, b in pairwise(outbid)} == {timedelta(seconds=5)}
    assert {r.second % 5 for r in outbid} == {3}
    purge = _runs(_job(purge_old_notices), 3)
    assert {b - a for a, b in pairwise(purge)} == {timedelta(hours=1)}
    assert {(r.minute, r.second) for r in purge} == {(50, 20)}


async def test_shutdown_closes_what_startup_opened() -> None:
    closed: list[str] = []

    class Port:
        async def aclose(self) -> None:
            closed.append("telebirr")

    class Engine:
        async def dispose(self) -> None:
            closed.append("engine")

    class Adapter:
        def __init__(self, name: str) -> None:
            self.name = name

        async def aclose(self) -> None:
            closed.append(self.name)

    await shutdown(
        {
            "telebirr": Port(),
            "payments_engine": Engine(),
            "sms": Adapter("sms"),
            "push": Adapter("push"),
            "jobs_engine": Engine(),
        }
    )
    assert closed == ["telebirr", "engine", "sms", "push", "engine"]
    assert WorkerSettings.on_shutdown is shutdown


async def test_startup_sizes_the_pools_from_the_concurrency(monkeypatch: pytest.MonkeyPatch) -> None:
    """B09b (K2-8): telebirr's HTTP pool and the DB pool follow RECONCILE_CONCURRENCY, so no call spends its
    timeout waiting for a connection; and a statement that hangs ends."""
    seen: dict[str, Any] = {"engines": []}

    class Engine:
        async def dispose(self) -> None:
            pass

    def engine(url: str, **options: Any) -> Engine:
        seen["engines"].append(options)
        return Engine()

    @asynccontextmanager
    async def snapshot(_: Any) -> AsyncIterator[None]:
        yield None

    async def deployed(*_: Any) -> None:
        pass

    def telebirr(_: Any, *, max_connections: int) -> object:
        seen["telebirr"] = max_connections
        return object()

    settings = get_settings().model_copy(update={"reconcile_concurrency": 40})
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    monkeypatch.setattr(worker, "create_engine", engine)
    monkeypatch.setattr(worker, "snapshot", snapshot)
    monkeypatch.setattr(worker, "assert_deployment_env", deployed)
    monkeypatch.setattr(worker, "build_telebirr", telebirr)
    monkeypatch.setattr(worker, "init_sentry", lambda *_: None)
    ctx: dict[str, Any] = {}
    await worker.startup(ctx)
    payments = seen["engines"][-1]
    assert payments["pool_size"] + payments["max_overflow"] == 40 + worker.PAYMENTS_POOL_EXTRA
    assert payments["server_settings"] == {"statement_timeout": "5000"}
    assert seen["telebirr"] == 40 + worker.TELEBIRR_SPARE
    assert ctx["reconcile_concurrency"] == 40


def test_daily_roots_every_5_minutes_first_chance_0005_addis() -> None:
    """B11: TDD §8.1 publishes at 00:05; the run every 5 minutes also catches up after a pause (plan D2)."""
    job = _job(publish_daily_roots)
    runs = _runs(job, 300)
    assert {b - a for a, b in pairwise(runs)} == {timedelta(minutes=5)}
    assert any((r.hour, r.minute) == (21, 5) for r in runs)  # 00:05 in Addis Ababa (UTC+3)
    assert job.run_at_startup


def test_b16_sweep_runs_every_minute() -> None:
    """ADR-018 D5: the phone login's expired secrets are deleted within a minute of expiring."""
    runs = _runs(_job(purge_auth_secrets), 3)
    assert [(b - a).total_seconds() for a, b in itertools.pairwise(runs)] == [60.0, 60.0]
