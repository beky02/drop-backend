"""B13a: how long each guarded wait in the tests really took, against its bound (opt-in, measures only).

`DROP_MEASURE_DEADLINES=1` (with `make verify` or pytest) writes `build/deadlines.json` (or
`$DROP_DEADLINES_OUT`) at the end of the run:
per call site in `tests/` ("tests/x.py:123"), the bound it gave, the longest it waited, the call with the
least room, and how often the bound fired. That is where `seen_ms` in `tests/meta/timed_in_verify.py` comes
from for a wait; junit call times are too coarse for a 10 s wait inside a 15 s engine test.

What it wraps, and only for a call made directly from a file in `tests/`: `asyncio.wait_for`,
`asyncio.timeout`, `subprocess.run` / `Popen.wait` with a timeout, `tests._engine.wait_until` and the gateway
client's `wait_for` / `wait_closed` / `hub_ready` / `open`. Off by default: nothing is patched unless asked.

**Bid races** (`bids` in the file): a test drop's deadline is set ahead on the DB clock (`live_drop`'s
`deadline_in`, then each accepted bid's reset), and the next bid must be accepted before it. For each
accepted bid, `post_bid`'s call site gets the deadline's length as the bound and how much of it the bid used
(its `acceptedAt` minus when that deadline was set) as the wait. Only deadlines under a minute count.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import subprocess  # nosec B404 - wrapped, never called here with input of ours
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
SITES: dict[str, dict[str, Any]] = {}
BIDS: dict[str, dict[str, Any]] = {}
RACE_UNDER_S = 60.0
_DEADLINES: dict[
    Any, tuple[float, float]
] = {}  # drop → (when its deadline was set, the deadline), DB clock s


def _caller(depth: int = 2) -> str | None:
    """The call site ("tests/x.py:123:test_a.<locals>.burst": the line and the function's qualified name,
    which outlives a line moving), if the code that called the wrapped function is a test file."""
    frame = sys._getframe(depth)
    path = Path(frame.f_code.co_filename)
    if path.name == "_deadlines.py" or not path.is_relative_to(TESTS):
        return None
    return f"{path.relative_to(ROOT).as_posix()}:{frame.f_lineno}:{frame.f_code.co_qualname}"


def record(
    site: str, bound_s: float, elapsed_s: float, *, fired: bool = False, into: dict[str, Any] = SITES
) -> None:
    entry = into.setdefault(site, {"n": 0, "fired": 0, "max_s": 0.0, "tightest": None})
    entry["n"] += 1
    entry["fired"] += int(fired)
    entry["max_s"] = max(entry["max_s"], elapsed_s)
    ratio = elapsed_s / bound_s if bound_s > 0 else float("inf")
    if entry["tightest"] is None or ratio > entry["tightest"]["ratio"]:
        entry["tightest"] = {"bound_s": bound_s, "elapsed_s": elapsed_s, "ratio": ratio}


async def _timed(awaitable: Awaitable[Any], site: str, bound_s: float) -> Any:
    began = time.monotonic()
    fired = False
    try:
        return await awaitable
    except (
        TimeoutError,
        AssertionError,
    ):  # the helpers (`wait_until`, the gateway client's) raise the latter
        fired = True
        raise
    finally:
        record(site, bound_s, time.monotonic() - began, fired=fired)


class _TimedTimeout:
    def __init__(self, inner: Any, site: str, bound_s: float) -> None:
        self.inner, self.site, self.bound_s, self.began = inner, site, bound_s, 0.0

    async def __aenter__(self) -> Any:
        self.began = time.monotonic()
        return await self.inner.__aenter__()

    async def __aexit__(
        self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> bool | None:
        fired = False
        try:
            result: bool | None = await self.inner.__aexit__(kind, exc, tb)
        except TimeoutError:
            fired = True
            raise
        finally:
            record(self.site, self.bound_s, time.monotonic() - self.began, fired=fired)
        return result


def install() -> None:
    real_wait_for = asyncio.wait_for
    real_timeout = asyncio.timeout
    real_run = subprocess.run
    real_wait = subprocess.Popen.wait

    def wait_for(fut: Any, timeout: float | None, *args: Any, **kwargs: Any) -> Coroutine[Any, Any, Any]:
        site = _caller()
        coro = real_wait_for(fut, timeout, *args, **kwargs)
        return coro if site is None or timeout is None else _timed(coro, site, timeout)

    def timeout(delay: float | None) -> Any:
        site = _caller()
        inner = real_timeout(delay)
        return inner if site is None or delay is None else _TimedTimeout(inner, site, delay)

    def run(*args: Any, **kwargs: Any) -> Any:
        site, bound = _caller(), kwargs.get("timeout")
        began = time.monotonic()
        try:
            return real_run(*args, **kwargs)  # the caller's own arguments
        finally:
            if site is not None and bound is not None:
                record(site, bound, time.monotonic() - began)

    def wait(self: subprocess.Popen[Any], timeout: float | None = None) -> int:
        site = _caller()
        began = time.monotonic()
        try:
            return real_wait(self, timeout)
        finally:
            if site is not None and timeout is not None:
                record(site, timeout, time.monotonic() - began)

    asyncio.wait_for = wait_for
    asyncio.timeout = timeout
    subprocess.run = run
    subprocess.Popen.wait = wait  # type: ignore[method-assign]
    _wrap_helpers()


def _wrap_bounded(owner: Any, name: str, default_s: float | None) -> None:
    real: Callable[..., Awaitable[Any]] = getattr(owner, name)

    def wrapper(*args: Any, **kwargs: Any) -> Coroutine[Any, Any, Any]:
        site = _caller()
        bound = kwargs.get("within", default_s)
        coro = real(*args, **kwargs)
        return _timed(coro, site, bound) if site is not None and bound is not None else coro  # type: ignore[return-value]

    setattr(owner, name, wrapper)


def _wrap_helpers() -> None:
    from tests import _bidders

    _wrap_bid_races(_bidders)  # first: a helper module may take `post_bid` by name when it is imported
    from tests import _engine, _gateway

    _wrap_bounded(_engine, "wait_until", None)  # `within` is required
    _wrap_bounded(_gateway.LiveClient, "wait_for", 10.0)
    _wrap_bounded(_gateway.LiveClient, "wait_closed", 10.0)
    _wrap_bounded(_gateway.GatewayRig, "hub_ready", 10.0)
    real_open = _gateway.LiveClient.open.__func__  # type: ignore[attr-defined]

    def open_(cls: Any, url: str) -> Coroutine[Any, Any, Any]:
        site = _caller()
        coro = real_open(cls, url)
        return coro if site is None else _timed(coro, site, 5.0)  # `open_timeout=5`

    _gateway.LiveClient.open = classmethod(open_)  # type: ignore[method-assign, assignment]


def _iso_s(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def _wrap_bid_races(bidders: Any) -> None:
    from sqlalchemy import text

    real_live_drop = bidders.live_drop
    real_post_bid = bidders.post_bid
    default_length = inspect.signature(real_live_drop).parameters["deadline_in"].default

    async def live_drop(engine: Any, **kwargs: Any) -> Any:
        drop = await real_live_drop(engine, **kwargs)
        async with engine.connect() as conn:
            deadline = (
                await conn.execute(text("SELECT deadline_at FROM drops WHERE id = :d"), {"d": drop})
            ).scalar_one()
        end = deadline.timestamp()
        _DEADLINES[drop] = (end - kwargs.get("deadline_in", default_length).total_seconds(), end)
        return drop

    def post_bid(*args: Any, **kwargs: Any) -> Coroutine[Any, Any, Any]:
        site = _caller()

        async def run() -> Any:
            resp = await real_post_bid(*args, **kwargs)
            drop = args[2] if len(args) > 2 else kwargs.get("drop_id")
            raced = _DEADLINES.get(drop)
            if raced is not None and site is not None and 0 < raced[1] - raced[0] < RACE_UNDER_S:
                set_at, deadline = raced
                if resp.status_code == 201:
                    body = resp.json()
                    accepted = _iso_s(body["acceptedAt"])
                    record(site, deadline - set_at, accepted - set_at, into=BIDS)
                    _DEADLINES[drop] = (accepted, _iso_s(body["deadlineAt"]))
                elif resp.status_code == 409 and resp.json().get("code") == "TOO_LATE":  # a lost race shows
                    late_s = resp.json().get("lateByMs", 0) / 1000
                    record(site, deadline - set_at, deadline - set_at + late_s, fired=True, into=BIDS)
            elif resp.status_code == 201 and raced is not None:
                body = resp.json()
                _DEADLINES[drop] = (_iso_s(body["acceptedAt"]), _iso_s(body["deadlineAt"]))
            return resp

        return run()

    bidders.live_drop = live_drop
    bidders.post_bid = post_bid


def write(path: Path | None = None) -> None:
    path = path or Path(os.environ.get("DROP_DEADLINES_OUT", ROOT / "build" / "deadlines.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(  # which code the numbers are for
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    out = {"commit": commit, "waits": dict(sorted(SITES.items())), "bids": dict(sorted(BIDS.items()))}
    path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
