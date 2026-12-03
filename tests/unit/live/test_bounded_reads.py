"""B30: every read on a socket's path is bounded (`source.bounded`, `DbLiveSource`).

The bound must hold even when the read's cleanup doesn't stop when cancelled (SQLAlchemy's
`AsyncConnection.__aexit__` finishes its close first, `_run_to_completion`), and a caller that goes away must
not leave its read running. The bounds here are 0 s (already past when the read starts: nothing races) or a
60 s guard that only a broken `bounded` would reach (B13a).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from app.modules.live.source import (
    DbLiveSource,
    ReadTimeoutError,
    SessionChecksWedgedError,
    TimeoutLog,
    bounded,
)

GUARD_S = 60.0


async def test_a_read_that_never_ends_raises_at_the_bound() -> None:
    keep: set[asyncio.Task[Any]] = set()
    never = asyncio.Event()

    async def work() -> int:
        await never.wait()
        return 1

    async with asyncio.timeout(GUARD_S):
        with pytest.raises(ReadTimeoutError):
            await bounded("snapshot", work, 0.0, keep)
        assert isinstance(ReadTimeoutError("x"), TimeoutError)  # the hub's `except Exception` answers 1013
        for task in list(keep):
            with pytest.raises(asyncio.CancelledError):
                await task
    assert not keep


async def test_the_caller_does_not_wait_for_a_slow_cleanup() -> None:
    """A read whose cleanup keeps going after the cancel (as SQLAlchemy's close of a dead connection): the
    caller gets `ReadTimeoutError` at once; the read is kept until its cleanup ends, then let go."""
    keep: set[asyncio.Task[Any]] = set()
    started, cleanup_done = asyncio.Event(), asyncio.Event()
    finish_cleanup = asyncio.Event()

    async def work() -> int:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.shield(finish_cleanup.wait())  # ignores the cancel until it is done
            cleanup_done.set()
        return 1

    async with asyncio.timeout(GUARD_S):
        with pytest.raises(ReadTimeoutError):
            await bounded("you", work, 0.0, keep)
        for _ in range(5):  # the cancel lands and the cleanup starts ignoring it
            await asyncio.sleep(0)
        assert started.is_set() and len(keep) == 1 and not cleanup_done.is_set()
        finish_cleanup.set()
        (task,) = keep
        with pytest.raises(asyncio.CancelledError):
            await task
    await asyncio.sleep(0)
    assert cleanup_done.is_set() and not keep


async def test_a_cancelled_caller_cancels_its_read() -> None:
    keep: set[asyncio.Task[Any]] = set()
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def work() -> int:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return 1

    caller = asyncio.create_task(bounded("snapshot", work, GUARD_S, keep))
    await started.wait()
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    await asyncio.gather(*keep, return_exceptions=True)
    await asyncio.sleep(0)  # its done callbacks (`keep.discard`) run on the next pass
    assert cancelled.is_set() and not keep


async def test_a_read_within_the_bound_returns_its_value() -> None:
    keep: set[asyncio.Task[Any]] = set()

    async def work() -> int:
        await asyncio.sleep(0)
        return 7

    assert await bounded("recount", work, GUARD_S, keep) == 7
    assert not keep


async def test_a_reads_own_error_comes_out_as_it_is() -> None:
    keep: set[asyncio.Task[Any]] = set()

    async def work() -> int:
        raise ConnectionError("db down")

    with pytest.raises(ConnectionError):
        await bounded("probe", work, GUARD_S, keep)
    assert not keep


class _NoEngine:
    """Any use is a test failure: the reads below must stop before they reach the database."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the engine was used ({name})")


async def test_a_permit_wait_counts_toward_the_bound() -> None:
    """Every snapshot permit held (hung reads): the next read gives up at the bound without touching the
    database (the probe's own part queues the same way unless a read succeeded within the bound:
    `test_the_probe_does_not_queue_behind_a_storm_being_served`)."""
    source = DbLiveSource(
        cast(AsyncEngine, _NoEngine()), concurrency=1, session_max_age_s=3600, read_timeout_s=0.0
    )
    await source._sem.acquire()  # the one permit, held as a hung read would
    try:
        with pytest.raises(ReadTimeoutError):
            await source.snapshot(uuid.uuid4())
    finally:
        source._sem.release()
    await asyncio.gather(*source._abandoned, return_exceptions=True)


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


async def test_the_probe_checks_the_session_path_without_a_permit() -> None:
    """Both session permits taken (the connects' batch and the recheck): not wedged while one may still come
    back (within twice the bound), wedged after, and the probe fails then without touching the database. It
    never takes a session permit itself: one is the recheck's (B30 re-read MINOR; security MINOR 1)."""
    clock = _Clock()
    source = DbLiveSource(
        cast(AsyncEngine, _NoEngine()), concurrency=1, session_max_age_s=3600, read_timeout_s=0.0,
        monotonic=clock,
    )  # fmt: skip
    for _ in range(2):
        await source._session_sem.acquire()
    try:
        assert not source.sessions_wedged()  # the start counts as movement: twice 0 s not yet passed
        clock.now += 0.1
        assert source.sessions_wedged()
        with pytest.raises(SessionChecksWedgedError):
            await source.probe()
    finally:
        for _ in range(2):
            source._session_sem.release()
    assert not source.sessions_wedged()  # a free permit: a session read could start now
    await source._sem.acquire()  # the snapshot path's only permit, held
    try:
        with pytest.raises(ReadTimeoutError, match="probe"):
            await source.probe()  # it queued for a snapshot permit, never for a session one
        assert not source._session_sem.locked()
    finally:
        source._sem.release()
    await asyncio.gather(*source._abandoned, return_exceptions=True)


class _TimeoutEngine:
    """A connection whose statement times out inside asyncpg (`command_timeout`)."""

    def connect(self) -> Any:
        raise TimeoutError


async def test_a_statement_timeout_inside_a_read_is_logged_as_a_read_timeout() -> None:
    """A dead connection's ping or statement ends with asyncpg's own `TimeoutError` before the bound: it logs
    `live_read_timeout` too (`kind="statement"`), the line B30a counts (re-read NIT c)."""
    source = DbLiveSource(
        cast(AsyncEngine, _TimeoutEngine()), concurrency=1, session_max_age_s=3600, read_timeout_s=GUARD_S
    )
    with capture_logs() as logs, pytest.raises(TimeoutError):
        await source.snapshot(uuid.uuid4())
    (line,) = [e for e in logs if e["event"] == "live_read_timeout"]
    assert (line["read"], line["kind"], line["count"]) == ("snapshot", "statement", 1)


async def test_the_probe_does_not_queue_behind_a_storm_being_served() -> None:
    """Every snapshot permit taken: a snapshot-path success within the bound counts (a storm being served),
    none does not (permits held by reads that never finish), and free permits never do (the probe reads)."""
    clock = _Clock()
    source = DbLiveSource(
        cast(AsyncEngine, _NoEngine()), concurrency=1, session_max_age_s=3600, read_timeout_s=10.0,
        monotonic=clock,
    )  # fmt: skip
    assert not source.storm_served()
    source._snapshot_path_ok_at = clock.now  # as a snapshot or `you` read that just succeeded
    assert not source.storm_served()  # a permit is free: the probe reads for itself
    await source._sem.acquire()
    try:
        assert source.storm_served()
        clock.now += 10.0
        assert source.storm_served()
        clock.now += 0.1
        assert not source.storm_served()  # nothing finished within the bound: the probe queues (and fails)
    finally:
        source._sem.release()


def test_read_timeouts_are_logged_once_per_interval_per_read() -> None:
    timeouts = TimeoutLog(every_s=10.0)
    assert timeouts.record("snapshot", 0.0) == 1  # the first at once
    assert timeouts.record("snapshot", 1.0) is None
    assert timeouts.record("you", 1.0) == 1  # its own interval
    assert timeouts.record("snapshot", 9.9) is None
    assert timeouts.record("snapshot", 10.0) == 3  # the two held back and this one
    assert timeouts.record("snapshot", 25.0) == 1
