"""B28b (contract 0.13.42): the API's own request-body cap, for where no ingress stands (Render staging). A
body over 16 KiB, or over 128 KiB on the admin paths, answers 413 `VALIDATION` before routing, so before any
dependency. It is refused by its `Content-Length`, or by the bytes of a body sent without one. The webhook
keeps its own 8 KiB rule.

The first half drives `BodyCap` alone, over a hand-made `receive` that counts what was taken from it: that's
the proof that nothing is read past the cap. The second half goes through `create_app`, with no database: the
engine points at a closed port, so a request that got past the cap to a dependency that reads the database
answers 503. A 413 in its place shows nothing behind the cap ran. No clock is read here (B13a).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any, cast

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.types import Message, Receive, Scope, Send

from app.entrypoints.api import (
    OWN_BODY_CAP,
    AppResources,
    BodyCap,
    GuardedCORSMiddleware,
    RawPathGuard,
    ResponseHeadersMiddleware,
    SurfaceGuard,
    create_app,
)
from app.modules.admin.schemas import MAX_SPECS, AdminProductCreateIn
from app.modules.auth.interface import load_jwt_keys
from app.modules.auth.tokens import issue_access_token
from app.modules.live.interface import DbClock
from app.shared.config import ADMIN_MAX_BODY_BYTES, PUBLIC_MAX_BODY_BYTES, Settings
from app.shared.db import create_engine
from app.shared.logging import RequestIdMiddleware
from app.shared.shared_reads import SharedReadCache
from tests._keys import APP_ID, KeySet, mock_telebirr
from tests._settings import deployed
from tools.admin_token import load_signing_key, mint_admin_token

PUBLIC, ADMIN = PUBLIC_MAX_BODY_BYTES, ADMIN_MAX_BODY_BYTES
KIB = 1024
ORIGIN = "https://app.drop.et"
JSON = {"Content-Type": "application/json"}
WEBHOOK = "/v1/webhooks/telebirr/payment"


# ------------------------------------------------------------------ BodyCap alone
class _Client:
    """A body as uvicorn hands it to the app: one `http.request` per chunk, then `http.disconnect` for good.
    `taken` counts the messages the app (or the cap) took."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.taken = 0

    async def receive(self) -> Message:
        self.taken += 1
        if self.taken > len(self.chunks):
            return {"type": "http.disconnect"}
        return {
            "type": "http.request",
            "body": self.chunks[self.taken - 1],
            "more_body": self.taken < len(self.chunks),
        }


class _Reader:
    """The app behind the cap: reads the whole body (as FastAPI does for a body parameter) and answers 200
    with its length. `receives` holds each `receive` it was called with."""

    def __init__(self) -> None:
        self.receives: list[Receive] = []
        self.calls = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.calls += 1
        self.receives.append(receive)
        body = await Request(scope, receive).body()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": str(len(body)).encode()})


def _scope(
    path: str = "/v1/support/cases", headers: list[tuple[bytes, bytes]] | None = None, method: str = "POST"
) -> Scope:
    return {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": headers or [],
    }


def _length(n: int) -> list[tuple[bytes, bytes]]:
    return [(b"content-length", str(n).encode())]


async def _call(app: Any, scope: Scope, client: _Client) -> tuple[int, dict[bytes, bytes], bytes]:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, client.receive, send)
    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert len(starts) == 1  # one answer, never two
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(starts[0]["status"]), dict(starts[0]["headers"]), body


def _cap(reader: _Reader) -> BodyCap:
    return BodyCap(reader, public_bytes=PUBLIC, admin_bytes=ADMIN)


def _assert_413(status: int, headers: dict[bytes, bytes], body: bytes, cap: int) -> None:
    assert status == 413
    assert headers[b"content-type"] == b"application/problem+json"
    assert headers[b"connection"] == b"close"  # the rest of the body is never read: uvicorn closes (S2-14)
    assert json.loads(body) == {
        "type": "https://drop.et/problems/validation",
        "title": "Validation",
        "status": 413,
        "code": "VALIDATION",
        "detail": f"the request body is over {cap} bytes",
    }


@pytest.mark.parametrize(
    ("path", "declared", "cap"),
    [
        ("/v1/support/cases", PUBLIC + 1, PUBLIC),
        ("/v1/support/cases", 2 * KIB * KIB, PUBLIC),
        ("/v1/admin/drops", ADMIN + 1, ADMIN),
        ("/v1/nowhere", PUBLIC + 1, PUBLIC),  # a 404 path: refused before routing all the same
    ],
)
async def test_content_length_over_the_cap_is_413_at_once(path: str, declared: int, cap: int) -> None:
    """Criterion 1: the app isn't called and not one message of the body is taken."""
    reader, client = _Reader(), _Client([b"x" * KIB] * 3)
    _assert_413(*await _call(_cap(reader), _scope(path, _length(declared)), client), cap)
    assert reader.calls == 0 and client.taken == 0


@pytest.mark.parametrize(("path", "cap"), [("/v1/support/cases", PUBLIC), ("/v1/admin/drops", ADMIN)])
async def test_a_framed_body_within_the_cap_goes_through_untouched(path: str, cap: int) -> None:
    """At the cap, framed by its `Content-Length` (a bid's path): the app gets the server's own `receive`."""
    reader, client = _Reader(), _Client([b"x" * (cap // 2)] * 2)
    assert await _call(_cap(reader), _scope(path, _length(cap)), client) == (200, {}, str(cap).encode())
    assert reader.receives == [client.receive]


@pytest.mark.parametrize(("path", "cap"), [("/v1/support/cases", PUBLIC), ("/v1/admin/drops", ADMIN)])
async def test_a_streamed_body_stops_at_the_first_chunk_past_the_cap(path: str, cap: int) -> None:
    """Criterion 1, chunked: the KiB that crosses the cap is the last one taken; the app is never called."""
    reader, client = _Reader(), _Client([b"x" * KIB] * (cap // KIB + 50))
    headers = [(b"transfer-encoding", b"chunked")]
    _assert_413(*await _call(_cap(reader), _scope(path, headers), client), cap)
    assert client.taken == cap // KIB + 1 and reader.calls == 0


@pytest.mark.parametrize(("path", "cap"), [("/v1/support/cases", PUBLIC), ("/v1/admin/drops", ADMIN)])
async def test_at_the_cap_a_streamed_body_is_read_whole(path: str, cap: int) -> None:
    """Exactly the cap is accepted; the app reads the bytes as they came, then the server's own messages."""
    reader, client = _Reader(), _Client([b"x" * KIB] * (cap // KIB))
    assert await _call(_cap(reader), _scope(path), client) == (200, {}, str(cap).encode())
    assert client.taken == cap // KIB  # all read here, before the app ran
    assert await reader.receives[0]() == {"type": "http.disconnect"}  # then the server's: the client's end
    assert client.taken == cap // KIB + 1


@pytest.mark.parametrize(
    "headers",
    [
        [(b"content-length", b"10"), (b"transfer-encoding", b"chunked")],  # the length bounds nothing
        [(b"content-length", b"10"), (b"content-length", b"20000")],  # two lengths
        [(b"content-length", b"+10")],  # not all digits
        [(b"content-length", b"-1")],
    ],
)
async def test_a_length_that_frames_nothing_is_counted(headers: list[tuple[bytes, bytes]]) -> None:
    """uvicorn refuses these before the app; if anything ever passed one, the bytes are counted anyway."""
    reader, client = _Reader(), _Client([b"x" * KIB] * 40)
    _assert_413(*await _call(_cap(reader), _scope(headers=headers), client), PUBLIC)
    assert client.taken == PUBLIC // KIB + 1 and reader.calls == 0


async def test_a_disconnect_mid_body_reaches_the_app_as_it_came() -> None:
    """A client gone before the body's end: the app gets the disconnect, as it would without the cap."""
    came: list[Message] = [
        {"type": "http.request", "body": b"x" * KIB, "more_body": True},
        {"type": "http.disconnect"},
    ]
    pending = iter(came)
    seen: list[Message] = []

    async def receive() -> Message:
        return next(pending)

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.extend([await receive(), await receive()])
        await send({"type": "http.response.start", "status": 400, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    await BodyCap(app, public_bytes=PUBLIC, admin_bytes=ADMIN)(_scope(), receive, send)
    assert seen == came and sent[0]["status"] == 400


async def test_the_webhook_is_left_to_its_own_rule() -> None:
    """Criterion 2: the webhook reads and caps its own body (8 KiB, 400, evidence kept): untouched here, at
    any size, framed or not."""
    assert {WEBHOOK} == OWN_BODY_CAP
    for headers in (_length(20 * KIB), [(b"transfer-encoding", b"chunked")]):
        reader, client = _Reader(), _Client([b"x" * KIB] * 20)
        assert await _call(_cap(reader), _scope(WEBHOOK, headers), client) == (200, {}, b"20480")
        assert reader.receives == [client.receive]


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "PATCH"])
async def test_another_method_on_the_webhook_path_is_capped(method: str) -> None:
    """Security review m1: only the webhook's POST reads its own body; another method's 405 would leave a body
    unread, so it is capped like any path."""
    reader, client = _Reader(), _Client([b"x" * KIB] * 40)
    headers = [(b"transfer-encoding", b"chunked")]
    _assert_413(*await _call(_cap(reader), _scope(WEBHOOK, headers, method), client), PUBLIC)
    assert client.taken == PUBLIC // KIB + 1 and reader.calls == 0


async def test_refusals_are_said_at_most_once_a_minute() -> None:
    """Security review m3: deployed processes run without uvicorn's access log, so `BodyCap` says its refusals
    itself, counted, at most once a minute, with the cap only (no address, path or query: rule 11)."""
    at = [0.0]
    cap = BodyCap(_Reader(), public_bytes=PUBLIC, admin_bytes=ADMIN, now=lambda: at[0])
    with structlog.testing.capture_logs() as logs:
        for when, path in (
            (0.0, "/v1/support/cases"),
            (10.0, "/v1/x"),
            (30.0, "/v1/y"),
            (61.0, "/v1/admin/drops"),
        ):
            at[0] = when
            size = ADMIN + 1 if "admin" in path else PUBLIC + 1
            assert (await _call(cap, _scope(path, _length(size)), _Client([])))[0] == 413
        at[0] = 62.0  # within the minute again: counted, not said
        assert (
            await _call(
                cap, _scope(headers=[(b"transfer-encoding", b"chunked")]), _Client([b"x" * PUBLIC, b"y"])
            )
        )[0] == 413
    said = [entry for entry in logs if entry["event"] == "body_cap.refused"]
    assert said == [
        {"event": "body_cap.refused", "log_level": "warning", "refused": 1, "cap": PUBLIC},
        {"event": "body_cap.refused", "log_level": "warning", "refused": 3, "cap": ADMIN},
    ]
    assert cap.unsaid == 1


async def test_other_scopes_pass_through() -> None:
    reached: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(scope["type"])

    async def nothing() -> Message:  # pragma: no cover - never called
        raise AssertionError

    async def drop(message: Message) -> None:  # pragma: no cover - never called
        raise AssertionError

    cap = BodyCap(app, public_bytes=PUBLIC, admin_bytes=ADMIN)
    for kind in ("websocket", "lifespan"):
        await cap({"type": kind, "path": "/v1/live", "headers": _length(10 * ADMIN)}, nothing, drop)
    assert reached == ["websocket", "lifespan"]


# ------------------------------------------------------------------ through the app
def _client(keys: KeySet, **overrides: Any) -> TestClient:
    values: dict[str, Any] = {
        "drop_env": "test",
        "jwt_private_key_path": keys.jwt_private,
        "jwt_public_key_path": keys.jwt_public,
        "admin_jwt_public_key_path": keys.admin_public,
        "telebirr_mode": "mock",
        "telebirr_app_id": APP_ID,
        "cors_origins": ORIGIN,
    }
    settings = Settings(_env_file=None, **{**values, **overrides})
    engine = create_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none")  # refused at once
    resources = AppResources(
        engine,
        mock_telebirr(keys).adapter,
        load_jwt_keys(keys.jwt_private, keys.jwt_public),
        admin_keys=load_jwt_keys(None, keys.admin_public),
    )
    clock = DbClock(wall=lambda: 1_000.0, mono=lambda: 500.0)
    clock.add_sample(100.0, 10_000.0, 110.0)  # X-Server-Time 10395, as in test_api_headers
    return TestClient(
        create_app(settings, resources=resources, server_clock=clock), raise_server_exceptions=False
    )


@pytest.fixture
def public(telebirr_keys: KeySet) -> Iterator[TestClient]:
    with _client(telebirr_keys, api_surface="public") as client:
        yield client


@pytest.fixture
def admin(telebirr_keys: KeySet) -> Iterator[TestClient]:
    with _client(telebirr_keys, api_surface="admin") as client:
        yield client


def _user_token(keys: KeySet) -> dict[str, str]:
    jwt_keys = load_jwt_keys(keys.jwt_private, keys.jwt_public)
    token = issue_access_token(
        jwt_keys,
        user_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        issuer="drop-api",
        audience="drop-miniapp",
        ttl_s=900,
    )
    return {"Authorization": f"Bearer {token}"}


def _admin_token(keys: KeySet) -> dict[str, str]:
    return {"Authorization": f"Bearer {mint_admin_token(load_signing_key(keys.admin_private), role='OPS')}"}


def _body(size: int, how: str) -> dict[str, Any]:
    """`size` bytes of a JSON object (`{`, spaces, `}`), framed by `Content-Length` or chunked by KiB."""
    data = b"{" + b" " * (size - 2) + b"}"
    if how == "length":
        return {"content": data}

    def chunks() -> Iterator[bytes]:
        for at in range(0, size, KIB):
            yield data[at : at + KIB]

    return {"content": chunks()}


def _headers(keys: KeySet, token: str | None) -> dict[str, str]:
    headers = {**JSON, "Idempotency-Key": str(uuid.uuid4())}
    if token == "user":
        headers |= _user_token(keys)
    elif token == "admin":
        headers |= _admin_token(keys)
    return headers


@pytest.mark.parametrize("token", [None, "user"])
@pytest.mark.parametrize("how", ["length", "chunked"])
@pytest.mark.parametrize("path", ["/v1/support/cases", "/v1/live/ticket"])  # a body parameter, and none
def test_public_over_the_cap_is_413(
    public: TestClient, telebirr_keys: KeySet, path: str, how: str, token: str | None
) -> None:
    """Criterion 1 on the public surface: by length and chunked, with no token and with a valid one."""
    over = public.post(path, headers=_headers(telebirr_keys, token), **_body(PUBLIC + 1, how))
    assert over.status_code == 413 and over.json()["code"] == "VALIDATION"
    assert over.json()["detail"] == f"the request body is over {PUBLIC} bytes"


def test_a_valid_token_under_the_cap_reaches_the_dependency(
    public: TestClient, telebirr_keys: KeySet
) -> None:
    """The other side of the test above: under the cap the same token goes on to the session check, which
    needs the (closed) database: 503. So the 413 came before any dependency."""
    resp = public.post("/v1/live/ticket", headers=_headers(telebirr_keys, "user"), **_body(PUBLIC, "chunked"))
    assert resp.status_code == 503


@pytest.mark.parametrize("how", ["length", "chunked"])
def test_the_413_is_the_apis_answer(public: TestClient, how: str) -> None:
    """D5: the problem body nginx sends plus a `detail`; `no-store`, `X-Server-Time`, `X-Request-ID` and CORS
    like every API answer; `Connection: close`. No byte of the body comes back."""
    resp = public.post(
        "/v1/auth/otp/request",
        headers={**JSON, "Origin": ORIGIN, "X-Request-ID": "r-b28b"},
        **_body(PUBLIC + 1, how),
    )
    assert resp.status_code == 413
    assert resp.json() == {
        "type": "https://drop.et/problems/validation",
        "title": "Validation",
        "status": 413,
        "code": "VALIDATION",
        "detail": f"the request body is over {PUBLIC} bytes",
    }
    assert resp.headers["content-type"] == "application/problem+json"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-server-time"] == "10395"
    assert resp.headers["x-request-id"] == "r-b28b"
    assert resp.headers["access-control-allow-origin"] == ORIGIN
    assert resp.headers["connection"] == "close"


@pytest.mark.parametrize("how", ["length", "chunked"])
def test_public_at_the_cap_reaches_the_route(public: TestClient, how: str) -> None:
    """Exactly 16 KiB is the route's to answer: no session, 401 (as the ingress test's 15,000 bytes)."""
    resp = public.post("/v1/support/cases", headers=JSON, **_body(PUBLIC, how))
    assert resp.status_code == 401


@pytest.mark.parametrize("token", [None, "admin"])
@pytest.mark.parametrize("how", ["length", "chunked"])
def test_admin_over_the_cap_is_413(
    admin: TestClient, telebirr_keys: KeySet, how: str, token: str | None
) -> None:
    """Criterion 1 on the admin surface (128 KiB), with no token and with a valid admin token."""
    over = admin.post("/v1/admin/drops", headers=_headers(telebirr_keys, token), **_body(ADMIN + 1, how))
    assert over.status_code == 413
    assert over.json()["detail"] == f"the request body is over {ADMIN} bytes"


@pytest.mark.parametrize("how", ["length", "chunked"])
def test_admin_at_the_cap_reaches_the_route(admin: TestClient, telebirr_keys: KeySet, how: str) -> None:
    """Exactly 128 KiB with a valid token is the route's to answer: `{}` isn't a drop, 422."""
    resp = admin.post("/v1/admin/drops", headers=_headers(telebirr_keys, "admin"), **_body(ADMIN, how))
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    assert admin.post("/v1/admin/drops", headers=JSON, **_body(PUBLIC + 1, how)).status_code == 401


def test_all_takes_each_paths_number(telebirr_keys: KeySet) -> None:
    """D3: dev and test serve both surfaces on one process; each path keeps its own ingress's number."""
    with _client(telebirr_keys) as client:
        assert (
            client.post("/v1/support/cases", headers=JSON, **_body(PUBLIC + 1, "length")).status_code == 413
        )
        assert client.post("/v1/admin/drops", headers=JSON, **_body(PUBLIC + 1, "length")).status_code == 401
        assert client.post("/v1/admin/drops", headers=JSON, **_body(ADMIN + 1, "length")).status_code == 413


def test_a_path_a_guard_refuses_stays_404(public: TestClient, admin: TestClient) -> None:
    """D2: the guards run first, so a size never tells a surface's paths apart."""
    for client, path in (
        (public, "/v1/admin/drops"),
        (public, "/v1/%61dmin/drops"),
        (admin, "/v1/support/cases"),
    ):
        resp = client.post(path, headers=JSON, **_body(ADMIN + 1, "length"))
        assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND", path


@pytest.mark.parametrize("how", ["length", "chunked"])
def test_a_refusal_outside_the_cap_closes_when_a_body_was_sent(
    public: TestClient, admin: TestClient, how: str
) -> None:
    """Security review m1: the guards answer outside `BodyCap`, without reading the body, so a request that
    declared one gets `Connection: close` (else uvicorn reads and drops the rest for as long as it comes)."""
    for client, path in (
        (public, "/v1/admin/drops"),
        (public, "/v1/%61dmin/drops"),
        (admin, "/v1/support/cases"),
    ):
        resp = client.post(path, headers=JSON, **_body(2 * KIB, how))
        assert resp.status_code == 404 and resp.headers["connection"] == "close", path
    plain = public.get("/v1/admin/drops")
    assert plain.status_code == 404 and "connection" not in plain.headers  # nothing to leave unread


def test_a_preflight_closes_when_a_body_was_sent(public: TestClient) -> None:
    """Security review m1: a preflight is answered by CORS, outside `BodyCap`, without reading a body."""
    asks = {"Origin": ORIGIN, "Access-Control-Request-Method": "POST"}
    with_body = public.request("OPTIONS", "/v1/support/cases", headers=asks, content=b"x" * KIB)
    assert with_body.status_code == 200 and with_body.headers["connection"] == "close"
    plain = public.options("/v1/support/cases", headers=asks)
    assert plain.status_code == 200 and "connection" not in plain.headers


def test_the_webhook_route_keeps_its_answer(public: TestClient) -> None:
    """Criterion 2 through the app: a 20 KiB notify is the webhook's to refuse (its own rule), not 413."""
    resp = public.post(WEBHOOK, headers=JSON, content=b"x" * (20 * KIB))
    assert resp.status_code != 413


def _classes(middleware: list[Middleware]) -> list[object]:
    return [cast(object, m.cls) for m in middleware]


def test_the_cap_sits_inside_the_guards(telebirr_keys: KeySet) -> None:
    """D2: inside the guards, CORS, the response headers and the request id (so its 413 carries them); outside
    the shared-read cache and the routes. Its numbers are the settings'."""
    with _client(telebirr_keys) as client:
        assert isinstance(client.app, FastAPI)
        classes = _classes(client.app.user_middleware)
        outer = [
            RawPathGuard,
            SurfaceGuard,
            GuardedCORSMiddleware,
            ResponseHeadersMiddleware,
            RequestIdMiddleware,
        ]
        assert all(classes.index(c) < classes.index(BodyCap) for c in outer)
        assert classes.index(BodyCap) < classes.index(SharedReadCache)
        kwargs = client.app.user_middleware[classes.index(BodyCap)].kwargs
        assert kwargs == {"public_bytes": PUBLIC, "admin_bytes": ADMIN}
    with _client(telebirr_keys, public_max_body_bytes=2048, admin_max_body_bytes=4096) as client:
        assert client.post("/v1/support/cases", headers=JSON, **_body(2049, "length")).status_code == 413
        assert client.post("/v1/admin/drops", headers=JSON, **_body(2049, "length")).status_code == 401
        assert client.post("/v1/admin/drops", headers=JSON, **_body(4097, "length")).status_code == 413


# 4-byte: U+20000, a letter (CJK Extension B): since B33 a name needs a letter or a digit
@pytest.mark.parametrize("char", ["a", "\u1200", "\U00020000"], ids=["ASCII", "Amharic", "4-byte"])
def test_a_product_at_every_maximum_fits_the_admin_cap(char: str) -> None:
    """The owner (5 Dec 2026): 128 KiB on the admin surface, because 64 KiB refused valid products. An
    `AdminProductCreate` with every field at its maximum, sent as UTF-8 JSON (pretty-printed, as Postman may),
    fits with room for B33's kit items: 12 names of 120 characters, about 6 KB in 4-byte characters."""

    def url(n: int) -> str:
        return "https://img.example.com/" + "a" * (n - len("https://img.example.com/"))

    body = {
        "name": char * 120,
        "specs": {f"{i:02d}" + char * 58: char * 300 for i in range(MAX_SPECS)},
        "condition": "REFURBISHED",
        "category": "APPLIANCE",
        "costSantim": 1_000_000_000,
        "referencePriceSantim": 1_000_000_000,
        "referenceSource": char * 500,
        "retailerReference": char * 500,
        "images": [url(2048)] * 10,
        "imageSmall": url(2048),
        "imageMedium": url(2048),
        "warranty": char * 500,
        "deliveryTerms": char * 2000,
        "stock": 1_000_000,
    }
    AdminProductCreateIn.model_validate(body)  # every field at its maximum, and valid
    size = len(json.dumps(body, ensure_ascii=False, indent=2).encode())
    kit_items = 12 * (len(json.dumps({"qty": 99, "name": char * 120}, ensure_ascii=False).encode()) + 8)
    assert size + kit_items <= ADMIN
    assert (size > 64 * KIB) == (char != "a")  # what 64 KiB refused: any text past ASCII at every maximum


# ------------------------------------------------------------------ the settings
def test_the_caps_default_to_the_contracts_numbers() -> None:
    settings = Settings(_env_file=None, drop_env="test")
    assert (settings.public_max_body_bytes, settings.admin_max_body_bytes) == (16_384, 131_072)


@pytest.mark.parametrize("env", ["staging", "production"])
def test_staging_and_production_take_only_the_contracts_numbers(
    monkeypatch: pytest.MonkeyPatch, env: str
) -> None:
    """D6: lower refuses what the contract (and nginx) accepts; higher misses the 413 staging relies on."""
    deployed(monkeypatch, env)
    settings = Settings(_env_file=None)
    assert (settings.public_max_body_bytes, settings.admin_max_body_bytes) == (PUBLIC, ADMIN)
    for name, contract in (("PUBLIC_MAX_BODY_BYTES", PUBLIC), ("ADMIN_MAX_BODY_BYTES", ADMIN)):
        for other in (contract // 2, contract + 1, 1024 * 1024):
            monkeypatch.setenv(name, str(other))
            with pytest.raises(ValidationError, match=f"{name} must be {contract} in {env}"):
                Settings(_env_file=None)
        monkeypatch.setenv(name, str(contract))
        assert getattr(Settings(_env_file=None), name.lower()) == contract


@pytest.mark.parametrize("env", ["dev", "test"])
def test_dev_and_test_take_others_within_bounds(env: str) -> None:
    settings = Settings(
        _env_file=None, drop_env=env, public_max_body_bytes=1024, admin_max_body_bytes=1024 * 1024
    )
    assert (settings.public_max_body_bytes, settings.admin_max_body_bytes) == (1024, 1024 * 1024)
    for bad in (1023, 1024 * 1024 + 1, 0, -1):
        with pytest.raises(ValidationError, match="public_max_body_bytes"):
            Settings(_env_file=None, drop_env=env, public_max_body_bytes=bad)
        with pytest.raises(ValidationError, match="admin_max_body_bytes"):
            Settings(_env_file=None, drop_env=env, admin_max_body_bytes=bad)
