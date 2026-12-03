"""The gateway process's surface (B01, B08) through Starlette's TestClient, with fake resources: tickets,
ping/pong (time sync), oversized and too many messages, routes, readiness, the proxy-header middleware, the
dev script's flags and the startup role check. The hub's logic has its own tests
(`tests/unit/live/test_hub.py`)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.websockets import WebSocketDisconnect
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.entrypoints import gateway
from app.modules.live.health import SocketPathProbe
from app.modules.live.tickets import TicketClaims
from tests.unit.live.fakes import DROP, FakeFeed, FakeSource, new_user, settings

ROOT = Path(__file__).resolve().parents[2]


class FakeTickets:
    def __init__(self, tickets: dict[str, TicketClaims]) -> None:
        self.tickets = dict(tickets)
        self.fail_ping = False

    async def redeem(self, ticket: str) -> TicketClaims | None:
        return self.tickets.pop(ticket, None)

    async def ping(self) -> None:  # B30's probe of the redeem path
        if self.fail_ping:
            raise ConnectionError("redis down")


class Rig:
    def __init__(self, **overrides: Any) -> None:
        self.feed = FakeFeed()
        self.source = FakeSource()
        self.tickets = FakeTickets({f"t{i}": new_user() for i in range(10)})
        resources = gateway.GatewayResources(self.tickets, self.feed, self.source)
        self.app = gateway.create_app(settings(**overrides), resources=resources)


@pytest.fixture
def rig() -> Iterator[tuple[Rig, TestClient]]:
    r = Rig()
    with TestClient(r.app) as client:
        yield r, client


def _validate(ws_schema: dict[str, Any], msg: dict[str, Any]) -> None:
    Draft202012Validator(ws_schema, format_checker=FormatChecker()).validate(msg)


def test_ping_returns_pong(rig: tuple[Rig, TestClient], ws_schema: dict[str, Any]) -> None:
    _, client = rig
    with client.websocket_connect("/v1/live?ticket=t0") as ws:
        ws.send_json({"type": "ping", "t0": 1764608400123})
        msg = ws.receive_json()
    assert msg["type"] == "pong"
    assert msg["t0"] == 1764608400123
    _validate(ws_schema, msg)


def test_garbage_is_ignored_then_ping_still_works(
    rig: tuple[Rig, TestClient], ws_schema: dict[str, Any]
) -> None:
    _, client = rig
    with client.websocket_connect("/v1/live?ticket=t0") as ws:
        ws.send_text("not json")
        ws.send_json({"type": "sub", "dropId": "not-a-uuid"})
        ws.send_json({"type": "sub", "dropId": str(DROP), "extra": 1})
        ws.send_bytes(b"\x00\x01")
        ws.send_json({"type": "ping", "t0": "evil"})
        msg = ws.receive_json()
    assert msg["type"] == "pong" and msg["t0"] == 0
    _validate(ws_schema, msg)


@pytest.mark.parametrize("raw", ['{"type":"ping","t0":NaN}', '{"type":"ping","t0":Infinity}'])
def test_non_finite_t0_is_not_echoed(
    rig: tuple[Rig, TestClient], ws_schema: dict[str, Any], raw: str
) -> None:
    _, client = rig
    with client.websocket_connect("/v1/live?ticket=t0") as ws:
        ws.send_text(raw)
        msg = ws.receive_json()
    assert msg["t0"] == 0
    _validate(ws_schema, msg)


def test_a_players_sub_gets_the_room(rig: tuple[Rig, TestClient], ws_schema: dict[str, Any]) -> None:
    r, client = rig
    player = r.tickets.tickets["t0"]
    r.source.registered_users.add(player.user_id)
    with client.websocket_connect("/v1/live?ticket=t0") as ws:
        ws.send_json({"type": "sub", "dropId": str(DROP)})
        msg, mine = ws.receive_json(), ws.receive_json()
    assert (msg["type"], msg["dropId"], msg["isRegistered"]) == ("snapshot", str(DROP), True)
    assert (mine["type"], mine["seq"]) == ("you", msg["seq"])
    _validate(ws_schema, msg)
    _validate(ws_schema, mine)


def test_an_outsiders_sub_gets_the_lobby(rig: tuple[Rig, TestClient], ws_schema: dict[str, Any]) -> None:
    """B21a: signed in but not registered in a LIVE drop: its clock and counts, not the room."""
    _, client = rig
    with client.websocket_connect("/v1/live?ticket=t0") as ws:
        ws.send_json({"type": "sub", "dropId": str(DROP)})
        msg = ws.receive_json()
    assert (msg["type"], msg["dropId"], msg["status"]) == ("lobby", str(DROP), "LIVE")
    assert "recentBids" not in msg and "leaderHandle" not in msg
    _validate(ws_schema, msg)


def test_a_spectator_ticket_from_before_b21a_closes_4401() -> None:
    """A Redis value `{"u": null, "s": null}` (a spectator ticket minted before the deploy) redeems as no
    ticket (`tickets._decode`), so the socket is closed 4401 like a used one."""
    from app.modules.live.tickets import _decode

    assert _decode(b'{"u":null,"s":null}') is None
    assert _decode(b'{"u":null,"s":"0190f0a0-0000-7000-8000-0000000000a1"}') is None  # half a ticket: a bug


@pytest.mark.parametrize("url", ["/v1/live", "/v1/live?ticket=", "/v1/live?ticket=unknown"])
def test_no_valid_ticket_closes_4401(rig: tuple[Rig, TestClient], url: str) -> None:
    _, client = rig
    with client.websocket_connect(url) as ws, pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_json()
    assert exc.value.code == 4401


def test_a_ticket_works_once(rig: tuple[Rig, TestClient]) -> None:
    _, client = rig
    with client.websocket_connect("/v1/live?ticket=t1") as ws:
        ws.send_json({"type": "ping", "t0": 1})
        assert ws.receive_json()["type"] == "pong"
    with client.websocket_connect("/v1/live?ticket=t1") as ws, pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_json()
    assert exc.value.code == 4401


def test_oversized_message_closes_1009(rig: tuple[Rig, TestClient]) -> None:
    _, client = rig
    with client.websocket_connect("/v1/live?ticket=t0") as ws:
        ws.send_text("x" * (gateway.MAX_MESSAGE_BYTES + 1))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 1009


def test_too_many_messages_closes_1008() -> None:
    # B21b: a limit this low needs pings and subs that fit it (the settings guard): 1 ping, 1 late, 1 sub
    r = Rig(gateway_client_msg_limit=3, gateway_max_subscriptions=1, live_min_ping_interval_ms=10_000)
    with TestClient(r.app) as client, client.websocket_connect("/v1/live?ticket=t0") as ws:
        for t0 in range(4):
            ws.send_json({"type": "ping", "t0": t0})
        got = [ws.receive_json()["t0"] for _ in range(3)]
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert got == [0, 1, 2] and exc.value.code == 1008


def test_feed_down_refuses_new_sockets_and_readyz_503(rig: tuple[Rig, TestClient]) -> None:
    r, client = rig
    assert client.get("/readyz").status_code == 200
    r.feed.up = False
    assert client.get("/readyz").status_code == 503
    with client.websocket_connect("/v1/live?ticket=t0") as ws, pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_json()
    assert exc.value.code == 1013
    assert client.get("/healthz").json() == {"status": "ok"}  # liveness stays up


def test_gateway_routes_are_allowlisted() -> None:
    """The gateway isn't covered by the REST drift check; pin its surface here."""
    from starlette.routing import Route, WebSocketRoute

    app = Rig().app
    routes = {
        (type(r).__name__, r.path, frozenset(getattr(r, "methods", None) or ()))
        for r in app.routes
        if isinstance(r, Route | WebSocketRoute)
    }
    assert routes == {
        ("Route", "/healthz", frozenset({"GET", "HEAD"})),
        ("Route", "/readyz", frozenset({"GET", "HEAD"})),
        ("Route", "/livez", frozenset({"GET", "HEAD"})),  # B30: Render's health check
        ("WebSocketRoute", "/v1/live", frozenset()),
    }
    assert len(app.routes) == len(routes)


# ------------------------------------------------------------- B30: the self-probe, /readyz and /livez
class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _check(client: TestClient, probe: SocketPathProbe) -> bool:
    """One probe on the app's own event loop (the TestClient's portal)."""
    assert client.portal is not None
    return client.portal.call(probe.check)


def test_the_first_probe_runs_before_serving() -> None:
    """The lifespan probes once before the first request, so `/readyz` is right from the start."""
    r = Rig()
    with TestClient(r.app) as client:
        assert r.source.probe_reads == 1
        assert client.get("/readyz").json() == {"status": "ok"}
        assert client.get("/livez").json() == {"status": "ok"}


def test_readyz_follows_the_probe() -> None:
    """A failed probe makes `/readyz` 503 while the feed is up; `/livez` stays 200 (a blip restarts nothing);
    both are 200 again once a probe passes."""
    r = Rig()
    with TestClient(r.app) as client:
        probe = r.app.state.probe
        r.source.fail_probe = True
        assert _check(client, probe) is False
        assert client.get("/readyz").status_code == 503
        assert client.get("/livez").json() == {"status": "ok"}
        r.source.fail_probe, r.tickets.fail_ping = False, True  # Redis now
        assert _check(client, probe) is False
        assert client.get("/readyz").status_code == 503
        r.tickets.fail_ping = False
        assert _check(client, probe) is True
        assert client.get("/readyz").status_code == 200


def test_livez_body_is_status_only() -> None:
    """503 `{"status": "stuck"}` once no probe has passed for `GATEWAY_STUCK_AFTER_S`; nothing else is said
    (a public URL: no step, error or time)."""
    r = Rig()
    with TestClient(r.app) as client:
        clock = Clock()
        probe = SocketPathProbe(
            lambda: True, r.tickets, r.source, every_s=5, timeout_s=12, stuck_after_s=30, monotonic=clock
        )
        r.app.state.probe = probe
        assert _check(client, probe) is True
        r.source.fail_probe = True
        clock.now += 30
        assert _check(client, probe) is False
        assert client.get("/livez").status_code == 200  # 30 s exactly: not past the window
        clock.now += 0.5
        stuck = client.get("/livez")
        assert (stuck.status_code, stuck.json()) == (503, {"status": "stuck"})
        assert client.get("/healthz").json() == {"status": "ok"}  # the constant answer stays


def test_livez_without_a_lifespan_is_503() -> None:
    client = TestClient(Rig().app)  # no `with`: the lifespan never ran, nothing is probed
    assert client.get("/livez").status_code == 503
    assert client.get("/healthz").status_code == 200


async def test_the_gateway_engine_takes_the_pool_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    """B30: the read-only engine waits at most `DB_POOL_TIMEOUT_S` for a pooled connection and
    `DB_CONNECT_TIMEOUT_S` for a new one, as the API's (not SQLAlchemy's 30 s and 10 s)."""
    seen: dict[str, Any] = {}

    class StopError(Exception):
        pass

    def fake_engine(url: str, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise StopError

    monkeypatch.setattr(gateway, "create_engine", fake_engine)
    with pytest.raises(StopError):
        await gateway.build_resources(settings(db_pool_timeout_s=1.5, db_connect_timeout_s=2.5))
    assert (seen["pool_timeout"], seen["connect_timeout"]) == (1.5, 2.5)
    # concurrency MAJOR 1: asyncpg's client-side bound on every statement and protocol wait, equal to the
    # server's statement_timeout
    assert seen["command_timeout"] == gateway.COMMAND_TIMEOUT_S == 5.0
    assert gateway.SERVER_SETTINGS["statement_timeout"] == "5000"


def test_gateway_has_the_proxy_headers_middleware() -> None:
    """ADR-011: the client address is read only through TRUSTED_PROXY_IPS, as in the API (B06 hand-off)."""
    app = Rig().app
    classes: list[object] = [m.cls for m in app.user_middleware]
    assert classes[0] is ProxyHeadersMiddleware  # outermost
    assert app.user_middleware[0].kwargs == {"trusted_hosts": "127.0.0.1"}


def test_dev_script_runs_the_gateway_with_the_safe_flags() -> None:
    """Plan D18: no proxy headers (the app reads them), no access log (it would print `?ticket=`), no
    per-message deflate (CPU per socket), and frames capped at the protocol's 4096 bytes."""
    (line,) = [
        ln for ln in (ROOT / "tools" / "dev.sh").read_text().splitlines() if "app.entrypoints.gateway" in ln
    ]
    for flag in (
        "--no-proxy-headers",
        "--no-access-log",
        "--ws-per-message-deflate false",
        "--ws-max-size 4096",
    ):
        assert flag in line, flag


@pytest.mark.parametrize(
    ("ts", "expected"),
    [
        (datetime(2026, 12, 1, 17, 0, 0, 0, tzinfo=UTC), "2026-12-01T17:00:00.000Z"),
        (datetime(2026, 12, 1, 17, 1, 3, 1999, tzinfo=UTC), "2026-12-01T17:01:03.001Z"),
        (datetime(2026, 12, 1, 17, 3, 59, 999999, tzinfo=UTC), "2026-12-01T17:03:59.999Z"),
    ],
)
def test_iso_ms_format(ts: datetime, expected: str) -> None:
    assert gateway.iso_ms(ts) == expected
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", gateway.iso_ms(ts))


class _RoleCheckConn:
    """Answers `assert_read_only_primary`'s one query with the given row (the write branch runs against a real
    role in `tests/integration/test_gateway_sessions.py`; a streaming replica is too heavy for a test rig)."""

    def __init__(self, *, replica: bool, writes: bool) -> None:
        self.row = SimpleNamespace(replica=replica, writes=writes)

    async def execute(self, *_: Any) -> SimpleNamespace:
        return SimpleNamespace(one=lambda: self.row)


@pytest.mark.parametrize(
    ("replica", "writes", "refusal"),
    [
        (True, False, "points at a replica"),
        (True, True, "points at a replica"),
        (False, True, "role can write"),
    ],
)
async def test_gateway_refuses_a_replica_or_a_writer(replica: bool, writes: bool, refusal: str) -> None:
    conn = cast(AsyncConnection, _RoleCheckConn(replica=replica, writes=writes))
    with pytest.raises(RuntimeError, match=refusal):
        await gateway.assert_read_only_primary(conn)


async def test_gateway_accepts_a_read_only_role_on_the_primary() -> None:
    await gateway.assert_read_only_primary(cast(AsyncConnection, _RoleCheckConn(replica=False, writes=False)))
