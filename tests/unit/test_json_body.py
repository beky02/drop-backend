"""B09j: how a JSON request body is read (`app/shared/json_body.py`)."""

from __future__ import annotations

import json
from typing import Final

import httpx
import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel, ConfigDict

from app.entrypoints import api
from app.entrypoints.api import create_app
from app.shared.idempotency import request_hash
from app.shared.json_body import JsonRoute, read_json
from tests._bodies import UNREADABLE, answer, json_operations, unreadable
from tests.property._settings import PROPERTY


def test_v1_router_refuses_a_router_without_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = APIRouter()

    @plain.post("/forgot")
    async def forgot() -> None:  # pragma: no cover - never served
        return None

    monkeypatch.setattr(api, "MODULE_ROUTERS", (*api.MODULE_ROUTERS, plain))
    with pytest.raises(RuntimeError, match=r"not a JsonRoute: \['/forgot'\]"):
        api.build_v1_router()


def test_v1_router_refuses_a_single_route_without_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review F1: each route is checked, not only the router's class: a plain router included into a module
    router, and one route added with another class."""
    module, nested = APIRouter(prefix="/m", route_class=JsonRoute), APIRouter()

    async def endpoint() -> None:  # pragma: no cover - never served
        return None

    nested.add_api_route("/nested", endpoint, methods=["POST"])
    module.include_router(nested)
    module.add_api_route("/override", endpoint, methods=["POST"], route_class_override=APIRoute)
    module.add_api_route("/kept", endpoint, methods=["POST"])
    monkeypatch.setattr(api, "MODULE_ROUTERS", (*api.MODULE_ROUTERS, module))
    with pytest.raises(RuntimeError, match=r"not a JsonRoute: \['/m/nested', '/m/override'\]"):
        api.build_v1_router()


def test_v1_router_accepts_the_modules() -> None:
    assert any(route for route in api.build_v1_router().routes)


@pytest.mark.parametrize("name", UNREADABLE)
def test_refused(name: str) -> None:
    body, pos = UNREADABLE[name]
    with pytest.raises(json.JSONDecodeError) as caught:
        read_json(body)
    assert caught.value.pos == pos


@pytest.mark.parametrize("name", UNREADABLE)
def test_error_carries_no_body(name: str) -> None:
    """Review F4: FastAPI copies the error's `doc` into `RequestValidationError.body` and its telemetry data.
    It is always empty, also for the errors `json` raises itself."""
    body, _ = UNREADABLE[name]
    with pytest.raises(json.JSONDecodeError) as caught:
        read_json(body)
    assert (caught.value.doc, caught.value.__cause__) == ("", None)


def test_syntax_error_keeps_no_token() -> None:
    with pytest.raises(json.JSONDecodeError) as caught:
        read_json(b'{"refreshToken": "secret-token-123",}')
    assert "secret" not in caught.value.doc + caught.value.msg
    assert caught.value.pos == 36


def test_position_counts_characters() -> None:
    """Where a UTF-8 error is, in characters like any other `json_invalid`, not in bytes."""
    body = '{"a": "é€"'.encode() + b"\xff}"
    with pytest.raises(json.JSONDecodeError) as caught:
        read_json(body)
    assert caught.value.pos == len('{"a": "é€"') == 10


JSON_VALUES: Final = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(10**30), max_value=10**30)
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(),
    lambda children: st.lists(children, max_size=4) | st.dictionaries(st.text(), children, max_size=4),
    max_leaves=12,
)


@PROPERTY
@given(value=JSON_VALUES, ascii_only=st.booleans(), indent=st.sampled_from([None, 0, 2]))
def test_reads_what_json_loads_reads(value: object, ascii_only: bool, indent: int | None) -> None:
    """Criterion 3: a good body (UTF-8, no byte-order mark) reads as Starlette read it, so every request hash
    and stored Idempotency-Key still matches."""
    raw = json.dumps(value, ensure_ascii=ascii_only, indent=indent).encode("utf-8")
    assert read_json(raw) == json.loads(raw)
    assert request_hash("POST", "/x", read_json(raw)) == request_hash("POST", "/x", json.loads(raw))


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    a: int


async def test_walk_catches_a_route_without_the_read() -> None:
    """Criterion 2: the walk finds a route nobody listed, and a route that skips `JsonRoute` fails it."""
    app = create_app()
    plain, strict = APIRouter(), APIRouter(route_class=JsonRoute)

    @plain.post("/v1/forgot")
    async def forgot(body: _Body) -> None:
        return None

    @strict.post("/v1/kept")
    async def kept(body: _Body) -> None:
        return None

    app.include_router(plain)
    app.include_router(strict)
    assert {("POST", "/v1/forgot"), ("POST", "/v1/kept")} <= set(json_operations(app.openapi()))
    body, pos = UNREADABLE["UTF-16"]
    headers = {"content-type": "application/json"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client:
        assert answer(await client.post("/v1/forgot", content=body, headers=headers)) != unreadable(pos)
        assert answer(await client.post("/v1/kept", content=body, headers=headers)) == unreadable(pos)
