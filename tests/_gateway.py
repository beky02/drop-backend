"""B08 test helpers: the gateway on a real port in the test's event loop, and WebSocket clients that validate
every frame they receive against `contracts/ws-events.schema.json`.

- `running_gateway(urls, redis_url, **overrides)` → `GatewayRig`: the app `create_app` builds, with its real
  resources (the read-only engine on `GATEWAY_DATABASE_URL`, Redis tickets and feed), served by uvicorn with
  the production flags (no proxy headers, no access log, no per-message deflate, 4096-byte frames) on
  127.0.0.1. On exit the fixture's check runs: the gateway's own validator saw no invalid message.
- `LiveClient`: a `websockets` client. Every frame is parsed and validated (an invalid one fails the test at
  `assert_valid`); `wait_for(...)` waits for a message matching a predicate; `closed_code` after a close.
- Tickets: `ticket(rig, ...)` mints one straight into Redis like `POST /live/ticket` does (spectator, or bound
  to a user's session).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import uuid
from collections.abc import AsyncIterator, Callable, Generator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import uvicorn
from jsonschema import Draft202012Validator, FormatChecker
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.applications import Starlette
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.entrypoints.gateway import create_app
from app.modules.live.hub import Hub
from app.modules.live.tickets import SPECTATOR, TicketClaims, issue
from app.shared.config import Settings
from tests._db import DbUrls
from tools.contract_marks import implemented_view

SCHEMA = Path(__file__).resolve().parents[1] / "contracts" / "ws-events.schema.json"
_DEFS = implemented_view(json.loads(SCHEMA.read_text(encoding="utf-8")))["$defs"]  # not built: refused (B17)
SERVER_MESSAGE = Draft202012Validator(
    {"$ref": "#/$defs/ServerMessage", "$defs": _DEFS}, format_checker=FormatChecker()
)


def gateway_settings(urls: DbUrls, redis_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "drop_env": "test",
        "database_url": urls.app,
        "gateway_database_url": urls.readonly,
        "redis_url": redis_url,
        "gateway_session_recheck_s": 60.0,
        "gateway_clock_sync_s": 1.0,
        "gateway_validate_outgoing": True,
        "log_json": True,
        "log_level": "DEBUG",
    }
    return Settings(_env_file=None, **{**values, **overrides})


class _InProcessServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:  # the test runner owns the signals
        yield


@dataclass
class GatewayRig:
    app: Starlette
    settings: Settings
    redis: Redis
    port: int
    clients: list[LiveClient] = field(default_factory=list)

    @property
    def hub(self) -> Hub:
        hub = self.app.state.hub
        assert isinstance(hub, Hub)
        return hub

    def url(self, ticket: str | None) -> str:
        base = f"ws://127.0.0.1:{self.port}/v1/live"
        return base if ticket is None else f"{base}?ticket={ticket}"

    async def ticket(self, claims: TicketClaims = SPECTATOR) -> str:
        issued = await issue(self.redis, claims, ttl_s=60, timeout_s=2.0, now=datetime.now(UTC))
        return issued.ticket

    async def client(self, claims: TicketClaims = SPECTATOR, *, ticket: str | None = None) -> LiveClient:
        """A connected client (spectator by default), its frames validated as they arrive."""
        live = await LiveClient.open(self.url(ticket or await self.ticket(claims)))
        self.clients.append(live)
        return live

    async def hub_ready(self, within: float = 10.0) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + within
        while not self.hub.ready:
            if loop.time() > deadline:
                raise AssertionError("the gateway's feed never came up")
            await asyncio.sleep(0.02)


@asynccontextmanager
async def running_gateway(
    urls: DbUrls, redis_url: str, *, uvicorn_log_level: str = "warning", **overrides: Any
) -> AsyncIterator[GatewayRig]:
    settings = gateway_settings(urls, redis_url, **overrides)
    app = create_app(settings)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    config = uvicorn.Config(
        app,
        log_level=uvicorn_log_level,
        access_log=False,
        proxy_headers=False,
        ws_per_message_deflate=False,
        ws_max_size=4096,
        lifespan="on",
        timeout_graceful_shutdown=3,
    )
    server = _InProcessServer(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if task.done():
            task.result()  # startup failed: raise it here
        await asyncio.sleep(0.01)
    redis = Redis.from_url(redis_url, socket_timeout=2.0)
    rig = GatewayRig(app, settings, redis, port)
    try:
        await rig.hub_ready()
        yield rig
    finally:
        for live in rig.clients:
            await live.close()
        server.should_exit = True
        await asyncio.wait_for(task, timeout=15)
        await redis.aclose()
        sock.close()
    invalid = [c for c in rig.clients if c.invalid]
    assert not invalid, [c.invalid[:3] for c in invalid]
    validator = app.state.hub.validator
    assert validator is not None and validator.invalid == 0, "the gateway dropped an invalid message"


class LiveClient:
    def __init__(self, ws: ClientConnection) -> None:
        self.ws = ws
        self.messages: list[dict[str, Any]] = []
        self.raw: list[str] = []
        self.invalid: list[str] = []
        self.closed_code: int | None = None
        self._changed = asyncio.Event()
        self._reader = asyncio.create_task(self._read())

    @classmethod
    async def open(cls, url: str) -> LiveClient:
        ws = await connect(url, compression=None, max_size=2**20, open_timeout=5)
        return cls(ws)

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                text_ = raw if isinstance(raw, str) else raw.decode()
                self.raw.append(text_)
                message = json.loads(text_)
                errors = [e.message for e in SERVER_MESSAGE.iter_errors(message)]
                if errors:
                    self.invalid.append(f"{message.get('type')}: {errors[:2]}")
                self.messages.append(message)
                self._changed.set()
        except ConnectionClosed as exc:
            self.closed_code = exc.rcvd.code if exc.rcvd is not None else None
        finally:
            if self.closed_code is None and self.ws.close_code is not None:
                self.closed_code = self.ws.close_code
            self._changed.set()

    @property
    def closed(self) -> bool:
        return self._reader.done()

    async def send(self, message: dict[str, Any]) -> None:
        await self.ws.send(json.dumps(message))

    async def sub(self, drop_id: uuid.UUID) -> dict[str, Any]:
        """`sub` and wait for the snapshot it answers with (or an error)."""
        start = len(self.messages)
        await self.send({"type": "sub", "dropId": str(drop_id)})
        return await self.wait_for(
            lambda m: m["type"] in ("snapshot", "error") and m.get("dropId") == str(drop_id), since=start
        )

    def of(self, kind: str, drop_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
        return [
            m
            for m in self.messages
            if m["type"] == kind and (drop_id is None or m.get("dropId") == str(drop_id))
        ]

    def types(self) -> list[str]:
        return [m["type"] for m in self.messages]

    async def wait_for(
        self, predicate: Callable[[dict[str, Any]], bool], *, within: float = 10.0, since: int = 0
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + within
        seen = since
        while True:
            for message in self.messages[seen:]:
                if predicate(message):
                    return message
            seen = len(self.messages)
            if self.closed:
                raise AssertionError(f"closed ({self.closed_code}) before the message came: {self.types()}")
            left = deadline - loop.time()
            if left <= 0:
                raise AssertionError(f"timed out waiting; got {self.types()}")
            self._changed.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), timeout=left)

    async def wait_closed(self, within: float = 10.0) -> int | None:
        await asyncio.wait_for(asyncio.shield(self._reader), timeout=within)
        return self.closed_code

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self.ws.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._reader, timeout=5)


async def session_of(engine: AsyncEngine, user_id: uuid.UUID) -> uuid.UUID:
    async with engine.connect() as conn:
        sid = (
            await conn.execute(
                text("SELECT id FROM auth_sessions WHERE user_id = :u ORDER BY created_at DESC LIMIT 1"),
                {"u": user_id},
            )
        ).scalar_one()
    return uuid.UUID(str(sid))


async def user_claims(engine: AsyncEngine, user_id: uuid.UUID) -> TicketClaims:
    return TicketClaims(user_id, await session_of(engine, user_id))
