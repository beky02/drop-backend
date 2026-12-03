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

from app.modules.live.source import DbLiveSource, ReadTimeoutError, bounded

GUARD_S = 60.0


async def test_a_read_that_never_ends_raises_at_the_bound() -> None:
    keep: set[asyncio.Task[Any]] = set()
    never = asyncio.Event()

    async def work() -> int:
        await never.wait()
        return 1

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

    with pytest.raises(ReadTimeoutError):
        await bounded("you", work, 0.0, keep)
    assert len(keep) == 1 and not cleanup_done.is_set()  # returned while the cleanup still runs
    finish_cleanup.set()
    (task,) = keep
    with pytest.raises(asyncio.CancelledError):
        await task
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
    database, and so does the probe (that is how a wedged gateway shows)."""
    source = DbLiveSource(
        cast(AsyncEngine, _NoEngine()), concurrency=1, session_max_age_s=3600, read_timeout_s=0.0
    )
    await source._sem.acquire()  # the one permit, held as a hung read would
    try:
        with pytest.raises(ReadTimeoutError):
            await source.snapshot(uuid.uuid4())
        with pytest.raises(ReadTimeoutError):
            await source.probe()
    finally:
        source._sem.release()
    await asyncio.gather(*source._abandoned, return_exceptions=True)
