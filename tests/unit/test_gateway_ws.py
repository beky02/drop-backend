from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from app.entrypoints import gateway


def _validate(ws_schema: dict[str, Any], msg: dict[str, Any]) -> None:
    Draft202012Validator(ws_schema, format_checker=FormatChecker()).validate(msg)


def test_ping_returns_pong(ws_schema: dict[str, Any]) -> None:
    with TestClient(gateway.create_app()) as client, client.websocket_connect("/v1/live") as ws:
        ws.send_json({"type": "ping", "t0": 1764608400123})
        msg = ws.receive_json()
    assert msg["type"] == "pong"
    assert msg["t0"] == 1764608400123
    _validate(ws_schema, msg)


def test_garbage_is_ignored_then_ping_still_works(ws_schema: dict[str, Any]) -> None:
    with TestClient(gateway.create_app()) as client, client.websocket_connect("/v1/live") as ws:
        ws.send_text("not json")
        ws.send_json({"type": "ping", "t0": "evil"})
        msg = ws.receive_json()
    assert msg["t0"] == 0
    _validate(ws_schema, msg)


@pytest.mark.parametrize("raw", ['{"type":"ping","t0":NaN}', '{"type":"ping","t0":Infinity}'])
def test_non_finite_t0_is_not_echoed(ws_schema: dict[str, Any], raw: str) -> None:
    with TestClient(gateway.create_app()) as client, client.websocket_connect("/v1/live") as ws:
        ws.send_text(raw)
        msg = ws.receive_json()
    assert msg["t0"] == 0
    _validate(ws_schema, msg)


def test_gateway_routes_are_allowlisted() -> None:
    """The gateway isn't covered by the REST drift check; pin its surface here (B08 extends it)."""
    from starlette.routing import Route, WebSocketRoute

    routes = {
        (type(r).__name__, r.path, frozenset(getattr(r, "methods", None) or ()))
        for r in gateway.create_app().routes
        if isinstance(r, Route | WebSocketRoute)
    }
    assert routes == {
        ("Route", "/healthz", frozenset({"GET", "HEAD"})),
        ("WebSocketRoute", "/v1/live", frozenset()),
    }
    assert len(gateway.create_app().routes) == len(routes)


def test_oversized_message_closes_socket() -> None:
    from starlette.websockets import WebSocketDisconnect

    with TestClient(gateway.create_app()) as client, client.websocket_connect("/v1/live") as ws:
        ws.send_text("x" * (gateway.MAX_MESSAGE_BYTES + 1))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 1009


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
