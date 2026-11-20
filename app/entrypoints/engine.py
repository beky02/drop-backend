"""Drop engine process: `python -m app.entrypoints.engine`.

B01: heartbeat loop with clean shutdown. B07 adds the advisory-lock leader, scheduler, funding gate,
start, closer, sweeper and outbox relay — all deciding time with the DB clock, never this process's.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal

from app.shared.config import get_settings
from app.shared.logging import configure_logging, get_logger
from app.shared.observability import init_sentry, init_tracing

log = get_logger("engine")


async def run(stop: asyncio.Event, heartbeat_s: float) -> int:
    beats = 0
    log.info("engine_started")
    while not stop.is_set():
        beats += 1
        log.info("engine_heartbeat", beat=beats)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=heartbeat_s)
    log.info("engine_stopped", beats=beats)
    return beats


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "engine")
    init_tracing(settings, "engine")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await run(stop, settings.engine_heartbeat_s)


if __name__ == "__main__":
    asyncio.run(main())
