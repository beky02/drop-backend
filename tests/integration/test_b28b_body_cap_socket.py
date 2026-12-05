"""B28b (criterion 1) on a real uvicorn, h11 and httptools: the body cap answers before the body. A
`Content-Length` over the cap gets its 413 before the client has sent a byte of the body. A chunked body gets
its 413 once its bytes pass the cap. Either way the server closes the socket after the answer (`Connection:
close`), even while the client keeps sending: the rest of the body is never read. No database: the cap answers
before any route (the engine points at a closed port, as in `tests/unit/test_b28b_body_cap.py`)."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
import uvicorn
from fastapi import FastAPI

from app.entrypoints.api import AppResources, create_app
from app.modules.auth.interface import load_jwt_keys
from app.shared.config import PUBLIC_MAX_BODY_BYTES, Settings
from app.shared.db import create_engine
from tests._keys import APP_ID, KeySet, mock_telebirr

pytestmark = pytest.mark.slow

HTTP_IMPLS = ["h11", "httptools"]
KIB = 1024
HEAD = "POST /v1/auth/otp/request HTTP/1.1\r\nHost: api\r\nContent-Type: application/json\r\n"
ORIGIN = "https://app.drop.et"


def _app(keys: KeySet) -> FastAPI:
    settings = Settings(
        _env_file=None,
        drop_env="test",
        api_surface="public",
        jwt_private_key_path=keys.jwt_private,
        jwt_public_key_path=keys.jwt_public,
        admin_jwt_public_key_path=keys.admin_public,
        telebirr_mode="mock",
        telebirr_app_id=APP_ID,
        cors_origins=ORIGIN,
    )
    resources = AppResources(
        create_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none"),  # refused at once
        mock_telebirr(keys).adapter,
        load_jwt_keys(keys.jwt_private, keys.jwt_public),
    )
    return create_app(settings, resources=resources)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.asynccontextmanager
async def _served(app: FastAPI, http: str) -> AsyncIterator[int]:
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, http=http, log_level="warning")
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


Feed = Callable[[asyncio.StreamWriter], Awaitable[None]]


async def _answered_and_closed(port: int, head: bytes, feed: Feed) -> tuple[bytes, float | None]:
    """Sends `head`, then runs `feed` until the end. Returns the answer's head and how long after it the
    server closed the socket (None: still open 1.5 s later)."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(head)
    await writer.drain()

    async def feeding() -> None:
        with contextlib.suppress(OSError, ConnectionError):
            await feed(writer)

    feeder = asyncio.create_task(feeding())
    try:
        async with asyncio.timeout(5):
            answer = await reader.readuntil(b"\r\n\r\n")
        answered = time.monotonic()
        try:
            async with asyncio.timeout(1.5):
                while await reader.read(4096):
                    pass
            return answer, time.monotonic() - answered
        except (ConnectionResetError, BrokenPipeError):  # a reset is a closed socket too
            return answer, time.monotonic() - answered
        except TimeoutError:
            return answer, None
    finally:
        feeder.cancel()
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


@pytest.mark.parametrize("http", HTTP_IMPLS)
async def test_length_over_the_cap_is_answered_before_the_body(telebirr_keys: KeySet, http: str) -> None:
    """2 MiB declared, nothing sent after the head but a space every 50 ms: the 413 comes at once."""

    async def dribble(writer: asyncio.StreamWriter) -> None:
        while True:
            await asyncio.sleep(0.05)
            writer.write(b" ")
            await writer.drain()

    head = (HEAD + f"Content-Length: {2 * KIB * KIB}\r\n\r\n").encode()
    async with _served(_app(telebirr_keys), http) as port:
        answer, closed_after = await _answered_and_closed(port, head, dribble)
    assert answer.startswith(b"HTTP/1.1 413"), answer
    assert b"connection: close" in answer.lower() and b"cache-control: no-store" in answer.lower(), answer
    assert closed_after is not None and closed_after < 1.0, closed_after


@pytest.mark.parametrize("http", HTTP_IMPLS)
async def test_a_chunked_body_is_cut_at_the_cap(telebirr_keys: KeySet, http: str) -> None:
    """A KiB chunk every 5 ms, without end: the 413 once the cap is passed, then the close while they still
    come."""
    sent = [0]

    async def chunks(writer: asyncio.StreamWriter) -> None:
        while True:
            writer.write(b"400\r\n" + b"x" * KIB + b"\r\n")  # 0x400 = 1024
            await writer.drain()
            sent[0] += 1
            await asyncio.sleep(0.005)

    head = (HEAD + "Transfer-Encoding: chunked\r\n\r\n").encode()
    async with _served(_app(telebirr_keys), http) as port:
        answer, closed_after = await _answered_and_closed(port, head, chunks)
    assert answer.startswith(b"HTTP/1.1 413"), answer
    assert b"connection: close" in answer.lower(), answer
    assert sent[0] > PUBLIC_MAX_BODY_BYTES // KIB  # the answer waited for the bytes past the cap
    assert closed_after is not None and closed_after < 1.0, closed_after


async def _chunks_forever(writer: asyncio.StreamWriter) -> None:
    while True:
        writer.write(b"400\r\n" + b"x" * KIB + b"\r\n")
        await writer.drain()
        await asyncio.sleep(0.005)


@pytest.mark.parametrize("http", HTTP_IMPLS)
@pytest.mark.parametrize(
    ("line", "extra", "status"),
    [
        ("POST /v1/admin/drops", "", b"404"),  # SurfaceGuard on a public process
        ("POST /v1/%61dmin/drops", "", b"404"),  # RawPathGuard
        ("OPTIONS /v1/support/cases", f"Origin: {ORIGIN}\r\nAccess-Control-Request-Method: POST\r\n", b"200"),
        ("GET /v1/webhooks/telebirr/payment", "", b"413"),  # only the webhook's POST caps its own body
    ],
    ids=["surface 404", "spelling 404", "preflight", "webhook GET"],
)
async def test_an_answer_outside_the_cap_closes_on_a_body(
    telebirr_keys: KeySet, http: str, line: str, extra: str, status: bytes
) -> None:
    """Security review m1: an answer given without reading the body (a guard's 404, a preflight; the webhook's
    path answers another method through the cap) closes the socket while a chunked body keeps coming."""
    head = f"{line} HTTP/1.1\r\nHost: api\r\n{extra}Transfer-Encoding: chunked\r\n\r\n".encode()
    async with _served(_app(telebirr_keys), http) as port:
        answer, closed_after = await _answered_and_closed(port, head, _chunks_forever)
    assert answer.startswith(b"HTTP/1.1 " + status), answer
    assert b"connection: close" in answer.lower(), answer
    assert closed_after is not None and closed_after < 1.0, closed_after
