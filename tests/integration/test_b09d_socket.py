"""B09d (S2-14): after the 400 for a body that didn't arrive whole, the server closes the socket, even while
the client keeps sending (which would otherwise keep uvicorn's keep-alive timer from ever firing)."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import time
from collections.abc import AsyncIterator

import pytest
import uvicorn

from tests._db import DbUrls
from tests._keys import KeySet
from tests._payments import PayRig, pay_rig

pytestmark = pytest.mark.slow

HTTP_IMPLS = ["h11", "httptools"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.asynccontextmanager
async def _served(rig: PayRig, http: str) -> AsyncIterator[int]:
    port = _free_port()
    app = rig.api.client._transport.app  # type: ignore[attr-defined]
    config = uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", http=http, log_level="warning")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    async with asyncio.timeout(5):
        while not server.started:  # noqa: ASYNC110  (uvicorn offers no event)
            await asyncio.sleep(0.01)
    try:
        yield port
    finally:
        server.should_exit = True
        await task


async def _closed_after_answer(port: int, first: bytes, length: int) -> tuple[bytes, float | None]:
    """Sends headers and `first`, then a byte every 50 ms. Returns the answer's head and how long after it the
    server closed the socket (None: still open 1.5 s later)."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    head = (
        "POST /v1/webhooks/telebirr/payment HTTP/1.1\r\nHost: api\r\nContent-Type: application/json\r\n"
        f"Content-Length: {length}\r\n\r\n"
    ).encode()
    writer.write(head + first)
    await writer.drain()

    async def dribble() -> None:
        with contextlib.suppress(OSError, ConnectionError):
            while True:
                await asyncio.sleep(0.05)
                writer.write(b" ")
                await writer.drain()

    feeder = asyncio.create_task(dribble())
    try:
        async with asyncio.timeout(5):
            answer = await reader.readuntil(b"\r\n\r\n")
        answered = time.monotonic()
        try:
            async with asyncio.timeout(1.5):
                while await reader.read(4096):
                    pass
            return answer, time.monotonic() - answered
        except (ConnectionResetError, BrokenPipeError):  # B11 follow-up 12: a reset is a closed socket too
            return answer, time.monotonic() - answered
        except TimeoutError:
            return answer, None
    finally:
        feeder.cancel()
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


@pytest.mark.parametrize("http", HTTP_IMPLS)
@pytest.mark.parametrize("cut", ["deadline", "too_large"])
async def test_cut_body_closes_the_socket(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, http: str, cut: str
) -> None:
    async with (
        pay_rig(clean_db, telebirr_keys, redis_url, webhook_read_timeout_s=0.3) as rig,
        _served(rig, http) as port,
    ):
        first = b"{" if cut == "deadline" else b"x" * 9000
        answer, closed_after = await _closed_after_answer(port, first, 100_000)
    assert answer.startswith(b"HTTP/1.1 400"), answer
    assert b"connection: close" in answer.lower(), answer
    assert closed_after is not None and closed_after < 1.0, closed_after
