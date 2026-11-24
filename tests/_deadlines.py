"""B13a: how long each guarded wait in the tests really took, against its bound (opt-in, measures only).

`DROP_MEASURE_DEADLINES=1` (with `make verify` or pytest) writes `build/deadlines.json` at the end of the run:
per call site in `tests/` ("tests/x.py:123"), the bound it gave, the longest it waited, the call with the
least room, and how often the bound fired. That is where `seen_ms` in `tests/meta/timed_in_verify.py` comes
from for a wait; junit call times are too coarse for a 10 s wait inside a 15 s engine test.

What it wraps, and only for a call made directly from a file in `tests/`: `asyncio.wait_for`,
`asyncio.timeout`, `subprocess.run` / `Popen.wait` with a timeout, `tests._engine.wait_until` and the gateway
client's `wait_for` / `wait_closed` / `hub_ready`. Off by default: nothing is patched unless asked.
"""

from __future__ import annotations

import asyncio
import json
import subprocess  # nosec B404 - wrapped, never called here with input of ours
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from types import TracebackType
from typing import Any

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
SITES: dict[str, dict[str, Any]] = {}


def _caller(depth: int = 2) -> str | None:
    """The call site, if the code that called the wrapped function is a test file (not app code)."""
    frame = sys._getframe(depth)
    path = Path(frame.f_code.co_filename)
    if path.name == "_deadlines.py" or not path.is_relative_to(TESTS):
        return None
    return f"{path.relative_to(ROOT).as_posix()}:{frame.f_lineno}"


def record(site: str, bound_s: float, elapsed_s: float, *, fired: bool = False) -> None:
    entry = SITES.setdefault(site, {"n": 0, "fired": 0, "max_s": 0.0, "tightest": None})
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
    except TimeoutError:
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
    from tests import _engine, _gateway

    _wrap_bounded(_engine, "wait_until", None)  # `within` is required
    _wrap_bounded(_gateway.LiveClient, "wait_for", 10.0)
    _wrap_bounded(_gateway.LiveClient, "wait_closed", 10.0)
    _wrap_bounded(_gateway.GatewayRig, "hub_ready", 10.0)


def write(path: Path = ROOT / "build" / "deadlines.json") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(SITES.items())), indent=1) + "\n", encoding="utf-8")
