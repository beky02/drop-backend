"""B07 test helpers: the drop engine in-process or as a subprocess, and polling the DB until something
holds.

- `running_engine(...)`: `leader_loops` (real ticks, timers and relay) on its own pool, against the test DB
  and, if given, the test Redis. Leadership is bypassed: two of them at once both act (criterion 3).
- `spawn_engine(...)` / `kill(...)`: `python -m app.entrypoints.engine` with the test DB and Redis in its env
  (leader lock included), for criterion 2's SIGKILL and the failover tests. Its JSON logs go to a file.
- `wait_until(...)`: poll an async predicate with a deadline; never a bare sleep for "long enough".
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.entrypoints.engine import Leader, leader_loops
from app.modules.outbox.interface import Publisher, RedisPublisher
from app.shared.config import Settings
from app.shared.db import create_engine
from tests._db import DbUrls

ROOT = Path(__file__).resolve().parents[1]


def engine_settings(urls: DbUrls, redis_url: str | None = None, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "drop_env": "test",
        "database_url": urls.app,
        "database_readonly_url": urls.readonly,
        "redis_url": redis_url or "redis://127.0.0.1:1/0",
        "engine_tick_s": 0.2,
        "engine_standby_poll_s": 0.2,
        "relay_idle_ms": 20,
        "log_json": True,
        "log_level": "DEBUG",
    }
    return Settings(_env_file=None, **{**values, **overrides})


@dataclass
class EngineRig:
    leader: Leader
    engine: AsyncEngine
    settings: Settings
    engine_id: uuid.UUID
    stop: asyncio.Event


@asynccontextmanager
async def running_engine(
    urls: DbUrls,
    redis_url: str | None = None,
    *,
    publisher: Publisher | None = None,
    pool_size: int = 10,
    **overrides: Any,
) -> AsyncIterator[EngineRig]:
    """The leader's loops in this event loop until the block ends (then a clean stop and drain)."""
    settings = engine_settings(urls, redis_url, **overrides)
    engine = create_engine(urls.app, pool_size=pool_size, max_overflow=0)
    redis = None
    if publisher is None and redis_url is not None:
        redis = Redis.from_url(redis_url, socket_timeout=1.0)
        publisher = RedisPublisher(redis, 1.0)
    engine_id = uuid.uuid4()
    leader = Leader(engine, settings, engine_id)
    stop = asyncio.Event()
    task = asyncio.create_task(
        leader_loops(engine, publisher, settings, stop, engine_id=engine_id, leader=leader)
    )
    try:
        yield EngineRig(leader, engine, settings, engine_id, stop)
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=30)
        if redis is not None:
            await redis.aclose()
        await engine.dispose()


async def wait_until(
    predicate: Callable[[], Awaitable[bool]], *, within: float, interval: float = 0.05, what: str = ""
) -> None:
    """Poll `predicate` until it holds; fail after `within` seconds."""
    deadline = time.monotonic() + within
    while True:
        if await predicate():
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {within} s waiting for {what or predicate}")
        await asyncio.sleep(interval)


@dataclass
class EngineProcess:
    proc: subprocess.Popen[bytes]
    log_path: Path
    engine_id: uuid.UUID | None = None

    def lines(self) -> list[dict[str, Any]]:
        out = []
        for raw in self.log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue
        return out

    def logged(self, event: str) -> bool:
        return any(line.get("event") == event for line in self.lines())

    def kill(self) -> None:
        """SIGKILL: no shutdown code runs; the OS closes its sockets, so Postgres ends its sessions."""
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGKILL)
        self.proc.wait(timeout=10)

    def terminate(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.kill()


def spawn_engine(urls: DbUrls, redis_url: str, log_dir: Path, **env: str) -> EngineProcess:
    """`python -m app.entrypoints.engine` against the test DB/Redis (its own env; never the repo's `.env`)."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"engine-{uuid.uuid4().hex[:8]}.log"
    child_env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "DROP_ENV": "test",
        "DATABASE_URL": urls.app,
        "DATABASE_READONLY_URL": urls.readonly,
        "REDIS_URL": redis_url,
        "ENGINE_TICK_S": "0.2",
        "ENGINE_STANDBY_POLL_S": "0.2",
        "ENGINE_HEARTBEAT_S": "0.5",
        "RELAY_IDLE_MS": "20",
        "LOG_JSON": "true",
        "LOG_LEVEL": "INFO",
        **env,
    }
    handle = log_path.open("wb")
    proc = subprocess.Popen(  # our own interpreter and module, fixed arguments
        [sys.executable, "-m", "app.entrypoints.engine"],
        cwd=str(log_dir),  # not the repo root: the child must not read its `.env`
        env={**child_env, "PYTHONPATH": str(ROOT)},
        stdout=handle,
        stderr=subprocess.STDOUT,
    )
    handle.close()
    return EngineProcess(proc, log_path)


async def engine_id_of(process: EngineProcess, *, within: float = 20) -> uuid.UUID:
    """The engine id the process logged when it started."""

    async def started() -> bool:
        return process.logged("engine_started")

    await wait_until(started, within=within, what="the engine to start")
    line = next(line for line in process.lines() if line.get("event") == "engine_started")
    process.engine_id = uuid.UUID(line["engine_id"])
    return process.engine_id
