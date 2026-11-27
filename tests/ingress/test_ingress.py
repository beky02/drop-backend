"""B12 criterion 4: the B04/B05 launch blockers that need an ingress, checked through a real one.

nginx (`infra/deploy/nginx/`) in front of a `public` API, an `admin` API and a gateway
(tests/ingress/conftest.py).
"Reached the API" means the answer carries the API's `X-Request-ID`; nginx's own answers don't. The PII scan
of every log runs at the module's teardown (conftest).
"""

from __future__ import annotations

import contextlib
import json
import re
import time
import uuid

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import ClientConnection, connect

from tests._api import CONSENT_VERSION
from tests.ingress.conftest import (
    DECOYS,
    FORGED,
    LOG_READS_BURST,
    LOGIN_LIMIT,
    ME_WRITES_LIMIT,
    NGINX_DIR,
    SOCKETS_PER_ADDRESS,
    Edge,
    Response,
)

pytestmark = pytest.mark.slow

JSON = {"Content-Type": "application/json"}
UVICORN_KEEP_ALIVE_S = 5  # uvicorn's default `--timeout-keep-alive`; the Dockerfile doesn't change it


def _login(edge: Edge, msisdn: str, headers: dict[str, str] | None = None) -> Response:
    code = f"test-{msisdn}"
    edge.secrets.add(code)
    edge.phones.add(msisdn)
    r = edge.request(
        "POST",
        "/v1/auth/telebirr",
        headers={**JSON, **(headers or {})},
        body=json.dumps({"authCode": code}).encode(),
    )
    _keep_tokens(edge, r)
    return r


def _keep_tokens(edge: Edge, r: Response) -> None:
    if r.status == 200:
        body = json.loads(r.body)
        edge.secrets.update({body["accessToken"], body["refreshToken"]})


def _phone(i: int) -> str:
    return f"2519{70_000_000 + i:08d}"


def assert_problem(r: Response, status: int, code: str) -> None:
    """One of nginx's own answers (drop/problems.conf): problem+json like the API's, never cached."""
    assert (r.status, r.from_api) == (status, False), (r.status, r.body[:200])
    assert r.headers["content-type"] == "application/problem+json"
    assert r.headers["cache-control"] == "no-store"
    body = json.loads(r.body)
    assert (body["status"], body["code"]) == (status, code)
    assert body["type"].startswith("https://drop.et/problems/") and body["title"]


# ------------------------------------------------------------------ the public allowlist
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/drops?status=live"),
        ("GET", "/v1/drops/not-a-uuid"),
        ("GET", "/v1/config"),  # B18
        ("POST", "/v1/auth/refresh"),
        ("GET", "/v1/me"),
        ("GET", "/v1/wallet"),
        ("GET", "/v1/wallet/ledger"),
        ("GET", f"/v1/awards/{uuid.UUID(int=1)}"),
        ("POST", "/v1/support/cases"),
        ("POST", "/v1/live/ticket"),
        ("GET", "/v1/drops?status=live%2F"),  # an escape in the query, not the path, is the API's to judge
        ("GET", "/v1/drops?status=live&x=/../"),  # so is a dot segment there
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
        "/v1/winners/",  # B23a: the exact path only
        "/v1/winnersx",
        "/metrics",
        "/v1/webhooks/other",
        "/v1/awards",
        "/v1/public",
        "/v1/public.json",  # the extension never picks the answer's type (drop/problem.conf)
    ],
)
def test_everything_else_is_404_at_the_edge(edge: Edge, path: str) -> None:
    assert_problem(edge.request("GET", path), 404, "NOT_FOUND")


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
    the spelling, nginx answers it itself (404, or 400 for an encoded separator or a dot segment): no admin
    path reaches an API."""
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
        # B12 security review M1: literal dot segments. nginx would match `/v1/admin/../drops` as /v1/drops
        # and forward it as sent, a spelling the API routes for itself.
        "/v1/admin/../drops",
        "/v1/admin/drops/../../drops",
        "/v1/drops/./x",
        "/v1/drops/.",
        "/v1/drops/..",
        "/v1/drops/..?status=live",
        # B12 security re-review L2: nginx ends the path at a "#" when it normalises; uvicorn drops the
        # fragment, so `/v1/me/x/..#` would reach the API as `/v1/me/x/..`
        "/v1/me/x/..#",
        "/v1/drops#x",
        "/v1/drops#?/../x",
    ],
)
def test_encoded_separators_double_slashes_and_dot_segments_are_400(edge: Edge, path: str) -> None:
    assert_problem(edge.request("GET", path), 400, "VALIDATION")


@pytest.mark.parametrize("path", ["/v1/admin/../drops", "/v1/admin/drops/./x", "/v1/admin/drops/.."])
def test_dot_segments_are_400_at_the_admin_ingress_too(edge: Edge, path: str) -> None:
    assert_problem(edge.request("GET", path, admin=True), 400, "VALIDATION")


def test_a_dotted_name_is_not_a_dot_segment(fresh: Edge) -> None:
    """Only a whole `.` or `..` segment is refused: `x.csv`, `.well-known` or `..x` are names. (Not on a log
    read: nginx's limit counts every request this module makes, and the log-read test needs its burst.)"""
    for path in ("/v1/me/x.csv", "/v1/me/.well-known", "/v1/me/..x"):
        r = fresh.request("GET", path)
        assert r.from_api and r.status < 500, (path, r.status)


# ------------------------------------------------------------------ body size
def test_body_over_the_limit_is_413_at_the_edge(fresh: Edge) -> None:
    """The largest public request is a support case (2,000 characters): 16 KiB at the public edge."""
    big = fresh.request("POST", "/v1/support/cases", headers=JSON, body=b"{" + b" " * 17_000 + b"}")
    assert_problem(big, 413, "VALIDATION")
    fits = fresh.request("POST", "/v1/support/cases", headers=JSON, body=b"{" + b" " * 15_000 + b"}")
    assert fits.from_api and fits.status == 401  # no session: the API answered


def test_webhook_path_is_closed_and_capped(edge: Edge) -> None:
    """Q3b: closed at the edge until telebirr's addresses are known; 8 KiB (WEBHOOK_MAX_BODY_BYTES) all the
    same, so a later allowlist can't open a bigger hole."""
    closed = edge.request("POST", "/v1/webhooks/telebirr/payment", headers=JSON, body=b"{}")
    assert_problem(closed, 403, "FORBIDDEN")
    big = edge.request("POST", "/v1/webhooks/telebirr/payment", headers=JSON, body=b"x" * 9_000)
    assert_problem(big, 413, "VALIDATION")


def test_admin_body_limit(edge: Edge) -> None:
    big = edge.request("POST", "/v1/admin/drops", admin=True, headers=JSON, body=b"x" * 66_000)
    assert_problem(big, 413, "VALIDATION")


# ------------------------------------------------------------------ what reaches the processes
def test_the_edge_sets_the_forwarding_headers_itself(edge: Edge) -> None:
    """ADR-011 (B12 security review L1): what a process behind nginx got for a request carrying a client's
    own forwarding headers (FORGED), recorded before the APIs started. `X-Forwarded-For` is exactly the
    client's address (set, not appended: uvicorn would take the right-most hop of an appended one, so the
    login-limit tests can't tell), `Forwarded` and `X-Real-IP` are gone, and the request id is the edge's."""
    seen = edge.probe_headers
    assert seen["x-forwarded-for"] == [edge.host_address]  # exactly one, exactly the client's address
    assert "forwarded" not in seen
    assert "x-real-ip" not in seen
    assert len(seen["x-request-id"]) == 1
    assert seen["x-request-id"] != [FORGED["X-Request-ID"]]
    assert re.fullmatch(r"[0-9a-f]{32}", seen["x-request-id"][0])


FORWARDING = (
    "proxy_set_header X-Forwarded-For $remote_addr;",
    'proxy_set_header Forwarded "";',
    'proxy_set_header X-Real-IP "";',
    "proxy_set_header X-Request-ID $request_id;",
)


@pytest.mark.parametrize("snippet", ["proxy_api.conf", "proxy_admin.conf", "proxy_live.conf"])
def test_every_proxy_snippet_sets_the_forwarding_headers(snippet: str) -> None:
    """The probe above goes through `proxy_api.conf`; the admin and live snippets must set the same headers
    (B12 security re-review L7): a config check, so a regression there can't pass unseen."""
    text = (NGINX_DIR / "drop" / snippet).read_text()
    lines = {line.split("#", 1)[0].strip() for line in text.splitlines()}  # a directive, without its comment
    assert set(FORWARDING) <= lines
    assert not any("proxy_add_x_forwarded_for" in line for line in lines)  # set, never appended


def _logged(edge: Edge, needle: str) -> str:
    """nginx's access line holding `needle`, sleep-paced while docker passes the log on."""
    for _ in range(50):
        line = next((ln for ln in edge.nginx_logs().splitlines() if needle in ln), None)
        if line is not None:
            return line
        time.sleep(0.1)
    raise AssertionError(f"nginx logged no line with {needle!r}")


def test_the_access_log_keeps_the_path_as_sent_and_never_the_query(fresh: Edge) -> None:
    """B12 security re-review L4: a refused spelling is logged as it came (not as /_drop/400), and the query
    (where a WebSocket ticket travels) is cut off, also after an encoded or odd path."""
    marker = uuid.uuid4().hex
    assert fresh.request("GET", f"/v1/admin/{marker}/../drops").status == 400
    assert f'"GET /v1/admin/{marker}/../drops"' in _logged(fresh, marker)
    other = uuid.uuid4().hex
    fresh.request("GET", f"/v1/drops/{other}?ticket=secret-{other}")
    line = _logged(fresh, other)
    assert f'"GET /v1/drops/{other}"' in line
    assert "ticket" not in line and "?" not in line


def test_a_typed_drop_code_is_logged_only_when_code_shaped(fresh: Edge) -> None:
    """B19a security review M1: someone may type a phone number into the code box; nginx logs a by-code path
    that isn't code-shaped as `/v1/drops/by-code/-`, and a code (any case, with or without `DR-`) as sent."""
    for typed, logged in (
        ("0911234567", "/v1/drops/by-code/-"),
        ("%2B251911234567", "/v1/drops/by-code/-"),
        ("DR-7K2Q9", "/v1/drops/by-code/DR-7K2Q9"),
        ("dr7k2q9", "/v1/drops/by-code/dr7k2q9"),
        ("7K2Q9", "/v1/drops/by-code/7K2Q9"),
    ):
        r = fresh.request("GET", f"/v1/drops/by-code/{typed}")
        line = _logged(fresh, r.headers["x-request-id"])
        assert f'"GET {logged}"' in line, (typed, line)
        assert "911234567" not in line


def test_the_request_id_is_the_edges(fresh: Edge) -> None:
    """B12 security review L3: a client doesn't choose the id on the API's log lines, and nginx's access log
    carries the same id, so its line and the API's join up."""
    r = fresh.request("GET", "/v1/drops?status=live", headers={"X-Request-ID": "client-chosen-id"})
    assert r.from_api
    request_id = r.headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)
    for _ in range(50):  # sleep-paced: docker passes nginx's line on within moments
        if request_id in fresh.nginx_logs():
            return
        time.sleep(0.1)
    raise AssertionError("nginx logged no line with the request id the API answered with")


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

    def login(client: int, i: int) -> int:
        fresh.phones.add(_phone(i))
        body = json.dumps({"authCode": f"test-{_phone(i)}"})
        r = fresh.from_client(client, "POST", "/v1/auth/telebirr", json_body=body)
        _keep_tokens(fresh, r)
        return r.status

    assert [login(0, 300 + i) for i in range(LOGIN_LIMIT + 1)] == [200] * LOGIN_LIMIT + [429]
    assert login(1, 399) == 200


# ------------------------------------------------------------------ the live gateway
def _ticket(edge: Edge) -> str:
    r = edge.request("POST", "/v1/live/ticket", headers=JSON, body=b"")
    assert r.status == 200, r.body[:200]
    ticket: str = json.loads(r.body)["ticket"]
    edge.secrets.add(ticket)
    return ticket


def test_websocket_upgrade_through_the_ingress(fresh: Edge) -> None:
    url = f"ws://127.0.0.1:{fresh.public_port}/v1/live?ticket={_ticket(fresh)}"
    with connect(url, open_timeout=10) as socket:
        socket.send(json.dumps({"type": "ping", "t0": 1}))
        while (message := json.loads(socket.recv(timeout=10)))["type"] != "pong":
            pass
        assert message["t0"] == 1


def test_the_live_location_logs_emerg_only() -> None:
    """B12 security re-review L1: on `/v1/live` an error line quotes the request, `?ticket=…` included, and
    so do the ALERT lines of a socket flood: only EMERG is logged there."""
    text = (NGINX_DIR / "templates" / "drop-public.conf.template").read_text()
    live = text.split("location = /v1/live {", 1)[1].split("\n    }", 1)[0]  # to the location's own brace
    assert "error_log /var/log/nginx/error.log emerg;" in live


def test_the_winners_location_logs_emerg_only() -> None:
    """B23a security review MINOR 1: `/v1/winners?q=` is free text (people type phone numbers), and an error
    line quotes the request: only EMERG is logged there. It is a log read for the per-address limit."""
    text = (NGINX_DIR / "templates" / "drop-public.conf.template").read_text()
    winners = text.split("location = /v1/winners {", 1)[1].split("\n    }", 1)[0]
    assert "error_log /var/log/nginx/error.log emerg;" in winners
    assert "limit_req zone=drop_log_reads" in winners
    assert '"~^GET:/v1/winners$" $binary_remote_addr;' in text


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
    """B11 follow-up 4: per-address limits for the public log at the edge, answered as the contract's 429
    (problem+json, `Retry-After`). A bid on that path isn't one."""
    drop = uuid.UUID(int=7)
    # B23a: the winners list reaches the API, and counts as a log read (nginx's own zone isn't flushed between
    # tests, so the reach check is here, in this window, not in the allowlist test)
    winners = fresh.request("GET", "/v1/winners?q=galaxy&cursor=x")
    assert winners.from_api and winners.status == 422, (winners.status, winners.body[:200])
    reads = [fresh.request("GET", f"/v1/drops/{drop}/bids") for _ in range(LOG_READS_BURST + 1)]
    assert [r.from_api for r in reads[:LOG_READS_BURST]] == [True] * LOG_READS_BURST
    assert_problem(reads[-1], 429, "RATE_LIMITED")
    assert int(reads[-1].headers["retry-after"]) >= 1
    for path in ("/v1/public/hash/daily/2026-11-25", f"/v1/public/drops/{drop}/log.csv", "/v1/winners?q=a"):
        limited = fresh.request("GET", path)  # the same window: also log reads (B23a: the winners list too)
        assert_problem(limited, 429, "RATE_LIMITED")
        assert int(limited.headers["retry-after"]) >= 1
    bid = fresh.request("POST", f"/v1/drops/{drop}/bids", headers=JSON, body=b"{}")
    assert bid.from_api  # never limited by the log-read zone (401 here: no session)


# ------------------------------------------------------------------ the admin ingress
def test_admin_ingress_serves_admin_only(edge: Edge) -> None:
    r = edge.request("GET", "/v1/admin/drops", admin=True)
    assert r.from_api and r.status == 401  # the admin API: no token
    for path in ("/v1/drops?status=live", "/v1/auth/telebirr", "/healthz", "/", "/v1/admin"):
        assert_problem(edge.request("GET", path, admin=True), 404, "NOT_FOUND")


def test_admin_ingress_refuses_other_networks(edge: Edge) -> None:
    """TDD §8.2: only the allowlisted addresses (here: this test process, not the client containers). (busybox
    wget keeps no body on an error: the 403's problem body is checked on the webhook path.)"""
    for client in (0, 1):
        assert edge.from_client(client, "GET", "/v1/admin/drops", admin=True).status == 403


def test_the_public_api_never_serves_admin_even_when_reached(edge: Edge) -> None:
    """D6: a public LB that forwards an admin path by mistake still reaches no admin route."""
    direct = edge.request_api(edge.api, "GET", "/v1/admin/drops")
    assert (direct.status, json.loads(direct.body)["code"]) == (404, "NOT_FOUND")


# ------------------------------------------------------------------ nginx itself
def _dump(edge: Edge) -> str:
    code, out = edge.nginx.exec(["nginx", "-T"])
    assert code == 0, out[-500:]
    return bytes(out).decode("utf-8", errors="replace")


def test_the_images_own_config_is_not_loaded(edge: Edge) -> None:
    """B12 security review M3: infra/deploy/nginx/nginx.conf replaces the image's, so its port-80 server
    (whose log line holds the query string, `?ticket=` included) and its 1,024 connections a worker are
    gone."""
    config = _dump(edge)
    assert not re.search(r"listen\s+(\[::\]:)?80\b", config)
    assert "# configuration file /etc/nginx/conf.d/default.conf:" not in config
    assert re.search(r"worker_connections\s+16384;", config)
    code, out = edge.nginx.exec(["wget", "-q", "-O", "/dev/null", "-T", "2", "http://127.0.0.1:80/"])
    assert code != 0 and b"refused" in bytes(out), out[-300:]


def test_only_drop_variables_are_rendered(edge: Edge) -> None:
    """B12 security review L8: envsubst renders `DROP_*` only (NGINX_ENVSUBST_FILTER), so a variable that
    happens to share a name with one of nginx's own (DECOYS) doesn't rewrite the config."""
    config = _dump(edge)
    assert "$remote_addr" in config and "$request_id" in config
    assert not any(value in config for value in DECOYS.values())


def test_upstream_keepalive_is_shorter_than_uvicorns() -> None:
    """B12 security review L4: nginx drops an idle upstream connection before uvicorn does, so it never
    sends a request on one uvicorn is closing (a 502 that a refresh would read as "log in again")."""
    for name in ("drop-public.conf.template", "drop-admin.conf.template"):
        text = (NGINX_DIR / "templates" / name).read_text()
        seconds = [int(s) for s in re.findall(r"^\s*keepalive_timeout (\d+)s;", text, re.M)]
        assert seconds and all(s < UVICORN_KEEP_ALIVE_S for s in seconds), name
