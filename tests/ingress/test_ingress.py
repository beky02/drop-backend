"""B12 criterion 4: the B04/B05 launch blockers that need an ingress, checked through a real one.

nginx (`infra/deploy/nginx/`) in front of a `public` API, an `admin` API and a gateway
(tests/ingress/conftest.py).
"Reached the API" means the answer carries the API's `X-Request-ID`; nginx's own answers don't.
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from pathlib import Path

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import ClientConnection, connect

from tests._api import CONSENT_VERSION
from tests.ingress.conftest import (
    LOG_READS_BURST,
    LOGIN_LIMIT,
    ME_WRITES_LIMIT,
    NGINX_DIR,
    SOCKETS_PER_ADDRESS,
    Edge,
    Response,
    assert_logs_clean,
)

pytestmark = pytest.mark.slow

SECRETS: set[str] = (
    set()
)  # every token, ticket and auth code this module hands out: the last test scans for them
JSON = {"Content-Type": "application/json"}


def _login(edge: Edge, msisdn: str, headers: dict[str, str] | None = None) -> Response:
    code = f"test-{msisdn}"
    SECRETS.add(code)
    r = edge.request(
        "POST",
        "/v1/auth/telebirr",
        headers={**JSON, **(headers or {})},
        body=json.dumps({"authCode": code}).encode(),
    )
    if r.status == 200:
        body = json.loads(r.body)
        SECRETS.update({body["accessToken"], body["refreshToken"]})
    return r


def _phone(i: int) -> str:
    return f"2519{70_000_000 + i:08d}"


# ------------------------------------------------------------------ the public allowlist
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/drops?status=live"),
        ("GET", "/v1/drops/not-a-uuid"),
        ("POST", "/v1/auth/refresh"),
        ("GET", "/v1/me"),
        ("GET", "/v1/wallet"),
        ("GET", "/v1/wallet/ledger"),
        ("GET", f"/v1/awards/{uuid.UUID(int=1)}"),
        ("POST", "/v1/support/cases"),
        ("POST", "/v1/live/ticket"),
        ("GET", "/v1/drops?status=live%2F"),  # an escape in the query, not the path, is the API's to judge
    ],
)
def test_public_prefixes_reach_the_api(fresh: Edge, method: str, path: str) -> None:
    r = fresh.request(method, path, headers=JSON, body=b"{}" if method == "POST" else None)
    assert r.from_api, (r.status, r.body[:200])
    assert r.status < 500


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/healthz",
        "/readyz",
        "/docs",
        "/openapi.json",
        "/v1",
        "/v1/",
        "/v2/drops",
        "/v1/dropsx",
        "/v1/mex",
        "/metrics",
        "/v1/webhooks/other",
        "/v1/awards",
        "/v1/public",
    ],
)
def test_everything_else_is_404_at_the_edge(edge: Edge, path: str) -> None:
    r = edge.request("GET", path)
    assert (r.status, r.from_api) == (404, False)


@pytest.mark.parametrize(
    "path",
    [
        "/v1/admin",
        "/v1/admin/drops",
        "/v1/admin/drops/",
        "/v1/ADMIN/drops",
        "/V1/admin/drops",
        "/v1/%61dmin/drops",
        "/v1/./admin/drops",
        "/v1/drops/../admin/drops",
        "/v1/me/../../v1/admin/drops",
        "/v1/admin;/drops",
        "/v1/%41dmin/drops",
    ],
)
@pytest.mark.parametrize("method", ["GET", "POST", "PATCH"])
def test_admin_paths_never_pass_the_public_ingress(edge: Edge, path: str, method: str) -> None:
    """ADR-010: the public LB serves an allowlist matched on the normalised path, deny by default. Whatever
    the spelling, nginx answers it itself (404, or 400 for an encoded separator): no admin path reaches an
    API."""
    r = edge.request(method, path, headers=JSON, body=b"{}" if method != "GET" else None)
    assert r.status in (400, 404)
    assert not r.from_api


@pytest.mark.parametrize(
    "path",
    [
        "/v1/drops%2F00000000-0000-0000-0000-000000000001",
        "/v1/drops/%2e%2e/admin/drops",
        "/v1/%2E%2E/v1/admin/drops",
        "/v1/drops//x",
        "//v1/drops",
        "/v1/me%2fpreferences",
        "/v1/drops/%5c..",
        "/v1/me%00",
    ],
)
def test_encoded_separators_and_double_slashes_are_400(edge: Edge, path: str) -> None:
    r = edge.request("GET", path)
    assert (r.status, r.from_api) == (400, False)


# ------------------------------------------------------------------ body size
def test_body_over_the_limit_is_413_at_the_edge(fresh: Edge) -> None:
    """The largest public request is a support case (2,000 characters): 16 KiB at the public edge."""
    big = fresh.request("POST", "/v1/support/cases", headers=JSON, body=b"{" + b" " * 17_000 + b"}")
    assert (big.status, big.from_api) == (413, False)
    fits = fresh.request("POST", "/v1/support/cases", headers=JSON, body=b"{" + b" " * 15_000 + b"}")
    assert fits.from_api and fits.status == 401  # no session: the API answered


def test_webhook_path_is_closed_and_capped(edge: Edge) -> None:
    """Q3b: closed at the edge until telebirr's addresses are known; 8 KiB (WEBHOOK_MAX_BODY_BYTES) all the
    same, so a later allowlist can't open a bigger hole."""
    closed = edge.request("POST", "/v1/webhooks/telebirr/payment", headers=JSON, body=b"{}")
    assert (closed.status, closed.from_api) == (403, False)
    big = edge.request("POST", "/v1/webhooks/telebirr/payment", headers=JSON, body=b"x" * 9_000)
    assert (big.status, big.from_api) == (413, False)


def test_admin_body_limit(edge: Edge) -> None:
    big = edge.request("POST", "/v1/admin/drops", admin=True, headers=JSON, body=b"x" * 66_000)
    assert (big.status, big.from_api) == (413, False)


# ------------------------------------------------------------------ X-Forwarded-For and the limits
def test_client_forwarded_header_is_replaced(fresh: Edge) -> None:
    """ADR-011: the API keys per-IP limits on the address nginx puts in `X-Forwarded-For`. A client's own
    header (or `Forwarded`, `X-Real-IP`) is dropped, so changing it never buys a fresh login window."""
    for i in range(LOGIN_LIMIT):
        forged = {
            "X-Forwarded-For": f"10.9.8.{i}",
            "Forwarded": f"for=10.7.6.{i}",
            "X-Real-IP": f"10.5.4.{i}",
        }
        assert _login(fresh, _phone(i), forged).status == 200
    over = _login(fresh, _phone(99), {"X-Forwarded-For": "10.1.1.1"})
    assert over.status == 429
    assert over.from_api


def test_auth_limit_passes_through_the_ingress(fresh: Edge) -> None:
    for i in range(LOGIN_LIMIT):
        assert _login(fresh, _phone(100 + i)).status == 200
    over = _login(fresh, _phone(199))
    assert over.status == 429
    assert over.headers["content-type"] == "application/problem+json"
    assert json.loads(over.body)["code"] == "RATE_LIMITED"
    assert int(over.headers["retry-after"]) >= 1


def test_me_writes_limit_passes_through_the_ingress(fresh: Edge) -> None:
    login = _login(fresh, _phone(200))
    assert login.status == 200
    auth = {"Authorization": f"Bearer {json.loads(login.body)['accessToken']}"}
    body = json.dumps({"version": CONSENT_VERSION, "isAdult": True}).encode()
    statuses = [
        fresh.request(
            "POST",
            "/v1/me/consent",
            headers={**JSON, **auth, "Idempotency-Key": str(uuid.uuid4())},
            body=body,
        ).status
        for _ in range(ME_WRITES_LIMIT + 1)
    ]
    assert statuses == [204] * ME_WRITES_LIMIT + [429]


def test_two_clients_two_buckets(fresh: Edge) -> None:
    """Two real client addresses (the client containers): each has its own login window."""
    statuses = [
        fresh.from_client(
            0, "POST", "/v1/auth/telebirr", json_body=json.dumps({"authCode": f"test-{_phone(300 + i)}"})
        )
        for i in range(LOGIN_LIMIT + 1)
    ]
    assert statuses == [200] * LOGIN_LIMIT + [429]
    other = fresh.from_client(
        1, "POST", "/v1/auth/telebirr", json_body=json.dumps({"authCode": f"test-{_phone(399)}"})
    )
    assert other == 200


# ------------------------------------------------------------------ the live gateway
def _ticket(edge: Edge) -> str:
    r = edge.request("POST", "/v1/live/ticket", headers=JSON, body=b"")
    assert r.status == 200, r.body[:200]
    ticket: str = json.loads(r.body)["ticket"]
    SECRETS.add(ticket)
    return ticket


def test_websocket_upgrade_through_the_ingress(fresh: Edge) -> None:
    url = f"ws://127.0.0.1:{fresh.public_port}/v1/live?ticket={_ticket(fresh)}"
    with connect(url, open_timeout=10) as socket:
        socket.send(json.dumps({"type": "ping", "t0": 1}))
        while (message := json.loads(socket.recv(timeout=10)))["type"] != "pong":
            pass
        assert message["t0"] == 1


def test_read_timeout_is_above_the_websocket_ping() -> None:
    """infra/README.md: the LB's idle timeout must be longer than uvicorn's 20 s ping."""
    text = (NGINX_DIR / "drop" / "proxy_live.conf").read_text()
    seconds = int(text.split("proxy_read_timeout", 1)[1].split("s;", 1)[0])
    assert seconds > 20


def _open(edge: Edge) -> ClientConnection:
    """A socket, retried while nginx still counts one an earlier test closed (until it sees the close)."""
    for _ in range(30):
        try:
            return connect(
                f"ws://127.0.0.1:{edge.public_port}/v1/live?ticket={_ticket(edge)}", open_timeout=10
            )
        except InvalidStatus as refused:
            if refused.response.status_code != 429:
                raise
        time.sleep(0.1)
    raise AssertionError("no socket within 3 s")


def test_sockets_per_address_are_capped(fresh: Edge) -> None:
    """B08 security review: a per-address cap on sockets at the edge (generous in production; 2 here)."""
    with contextlib.ExitStack() as opened:
        for _ in range(SOCKETS_PER_ADDRESS):
            opened.enter_context(_open(fresh))
        with pytest.raises(InvalidStatus) as refused:
            connect(f"ws://127.0.0.1:{fresh.public_port}/v1/live?ticket={_ticket(fresh)}", open_timeout=10)
        assert refused.value.response.status_code == 429


# ------------------------------------------------------------------ public log reads
def test_public_log_reads_are_limited_per_address(fresh: Edge) -> None:
    """B11 follow-up 4: per-address limits for the public log at the edge. A bid on that path isn't one."""
    drop = uuid.UUID(int=7)
    reads = [fresh.request("GET", f"/v1/drops/{drop}/bids") for _ in range(LOG_READS_BURST + 2)]
    assert [r.from_api for r in reads[: LOG_READS_BURST + 1]] == [True] * (LOG_READS_BURST + 1)
    assert (reads[-1].status, reads[-1].from_api) == (429, False)
    daily = fresh.request("GET", "/v1/public/hash/daily/2026-11-25")  # the same window: also a log read
    assert (daily.status, daily.from_api) == (429, False)
    bid = fresh.request("POST", f"/v1/drops/{drop}/bids", headers=JSON, body=b"{}")
    assert bid.from_api  # never limited by the log-read zone (401 here: no session)


# ------------------------------------------------------------------ the admin ingress
def test_admin_ingress_serves_admin_only(edge: Edge) -> None:
    r = edge.request("GET", "/v1/admin/drops", admin=True)
    assert r.from_api and r.status == 401  # the admin API: no token
    for path in ("/v1/drops?status=live", "/v1/auth/telebirr", "/healthz", "/", "/v1/admin"):
        other = edge.request("GET", path, admin=True)
        assert (other.status, other.from_api) == (404, False), path


def test_admin_ingress_refuses_other_networks(edge: Edge) -> None:
    """TDD §8.2: only the allowlisted addresses (here: this test process, not the client containers)."""
    assert edge.from_client(0, "GET", "/v1/admin/drops", admin=True) == 403
    assert edge.from_client(1, "GET", "/v1/admin/drops", admin=True) == 403


def test_the_public_api_never_serves_admin_even_when_reached(edge: Edge) -> None:
    """D6: a public LB that forwards an admin path by mistake still reaches no admin route."""
    direct = edge.request_api(edge.api, "GET", "/v1/admin/drops")
    assert (direct.status, json.loads(direct.body)["code"]) == (404, "NOT_FOUND")


# ------------------------------------------------------------------ last: the logs
def test_no_secret_in_any_log(edge: Edge) -> None:
    """Rule 11: tickets, tokens, auth codes and phone numbers of this module appear in no log line (nginx's
    access and error logs, the APIs', the gateway's, the mock's)."""
    assert_logs_clean(edge, SECRETS)
    assert Path(edge.api.log).stat().st_size > 0
