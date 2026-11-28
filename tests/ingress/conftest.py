"""B12 ingress rig: a real nginx (`infra/deploy/nginx/`) in front of real processes.

One per module: an nginx container renders the repo's templates and serves the public listener (8080) and the
admin listener (8081). Behind it run a `public` API, an `admin` API (D6) and a gateway, as subprocesses on the
host. Two client containers on nginx's network give two distinct client addresses.

The API trusts exactly the address nginx's traffic arrives from (`TRUSTED_PROXY_IPS`, ADR-011), found before
the APIs start: a probe server on the API's port answers nginx's first proxied request (one with forged
forwarding headers) and records its peer and the headers it got. Docker Desktop and Linux differ there, so it
is never assumed.

The PII scan (rule 11) runs when the module is done, over nginx's log and every process's, for every secret
the tests added to `Edge.secrets`: it fails the module's last test at teardown.
"""

from __future__ import annotations

import http.client
import re
import shutil
import socketserver
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, ClassVar

import pytest
from redis import Redis
from testcontainers.core.container import DockerContainer
from testcontainers.core.network import Network

from tests._db import DbUrls
from tests._keys import KeySet
from tests._logscan import scan
from tests._processes import free_port
from tests._stack import LISTEN_HOST, Proc, Stack

ROOT = Path(__file__).resolve().parents[2]
NGINX_DIR = ROOT / "infra" / "deploy" / "nginx"
# the official image, pinned (B12 plan: "one new Docker image, pinned by digest")
NGINX_IMAGE = "nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10"
PUBLIC, ADMIN = 8080, 8081
LOGIN_LIMIT = 5  # per client address per minute, low so a test can reach it
ME_WRITES_LIMIT = 3
SOCKETS_PER_ADDRESS = 2
LOG_READS_BURST = 2  # then 1 a minute
SHARE_HOST = "s.drop.test"  # B23e: the share host's server (a network alias of nginx's for the clients)
SHARE_READS_BURST = 20  # then 1 a second: the tests' share reads from this process stay under it
# a client's own forwarding headers, sent on the probe's request: none of them may reach a process
FORGED = {
    "X-Forwarded-For": "203.0.113.7",
    "Forwarded": "for=203.0.113.8",
    "X-Real-IP": "203.0.113.9",
    "X-Request-ID": "client-chosen-id",
}
# envsubst must leave nginx's own $variables alone even when the environment defines one by that name
DECOYS = {"remote_addr": "decoy", "request_id": "decoy"}


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def from_api(self) -> bool:
        """The API stamps every response with `X-Request-ID` (RequestIdMiddleware); nginx's pages don't."""
        return "x-request-id" in self.headers


@dataclass
class Edge:
    public_port: int
    admin_port: int
    nginx: DockerContainer
    clients: tuple[DockerContainer, DockerContainer]
    stack: Stack
    api: Proc
    admin_api: Proc
    gateway: Proc
    redis_url: str
    nginx_peer: str  # the address the API sees nginx's traffic come from
    host_address: str  # the address nginx sees this test process's requests come from
    rendered: Path  # the snippets nginx includes (a copy the test may change)
    probe_headers: dict[str, list[str]]  # what a process behind nginx got for a request carrying FORGED
    secrets: set[str] = field(default_factory=set)  # every token, ticket and code the tests handed out
    phones: set[str] = field(default_factory=set)  # every number the tests logged in with

    def request(
        self,
        method: str,
        path: str,
        *,
        admin: bool = False,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> Response:
        """Through nginx. The path goes out as written: http.client doesn't normalise `..` or escapes."""
        return http_request(self.admin_port if admin else self.public_port, method, path, headers, body)

    def request_api(self, proc: Proc, method: str, path: str) -> Response:
        """Straight to a process, around nginx (what a misrouted load balancer would do)."""
        return http_request(proc.port or 0, method, path, None, None)

    def from_client(
        self, index: int, method: str, path: str, *, json_body: str | None = None, admin: bool = False
    ) -> Response:
        """What a client container gets (its own address), through nginx's network alias: the status and the
        body (no headers)."""
        url = f"http://ingress:{ADMIN if admin else PUBLIC}{path}"
        args = ["-T", "10"]
        if json_body is not None:
            args += ["--header", "Content-Type: application/json", "--post-data", json_body]
        script = 'wget -S -O /tmp/body "$@" 2>&1; echo "=== body"; cat /tmp/body 2>/dev/null; rm -f /tmp/body'
        _, output = self.clients[index].exec(["sh", "-c", script, "wget", *args, url])
        head, _, body = bytes(output).partition(b"=== body\n")
        statuses = re.findall(rb"HTTP/1\.[01] (\d{3})", head)
        assert statuses, head[-500:]
        return Response(int(statuses[-1]), {}, body)

    def nginx_logs(self) -> str:
        return container_logs(self.nginx)

    def flush_limits(self) -> None:
        client: Redis = Redis.from_url(self.redis_url)
        try:
            client.flushdb()
        finally:
            client.close()


def http_request(
    port: int, method: str, path: str, headers: dict[str, str] | None, body: bytes | None
) -> Response:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        return Response(r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
    finally:
        conn.close()


def container_logs(container: DockerContainer) -> str:
    out, err = container.get_logs()
    return bytes(out + err).decode("utf-8", errors="replace")


class _Probe(BaseHTTPRequestHandler):
    seen: ClassVar[list[tuple[str, dict[str, list[str]]]]] = []

    def do_GET(self) -> None:
        headers: dict[str, list[str]] = {}
        for name, value in self.headers.items():  # every copy of a repeated header, so a test can count them
            headers.setdefault(name.lower(), []).append(value)
        type(self).seen.append((self.client_address[0], headers))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_: Any) -> None:  # quiet
        return


def _until(predicate: Any, *, within: float, what: str) -> None:
    deadline = time.monotonic() + within
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {within} s waiting for {what}")
        time.sleep(0.1)


def _answers(port: int, path: str = "/", headers: dict[str, str] | None = None) -> bool:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        conn.request("GET", path, headers=headers or {})
        conn.getresponse().read()
        conn.close()
        return True
    except OSError:
        return False


@pytest.fixture(scope="module")
def edge(
    db_urls: DbUrls, telebirr_keys: KeySet, redis_url: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Edge]:
    work = tmp_path_factory.mktemp("ingress")
    rendered = work / "drop"
    shutil.copytree(NGINX_DIR / "drop", rendered)
    api_port, admin_port, gateway_port = free_port(), free_port(), free_port()
    stack = Stack(db_urls, telebirr_keys, redis_url, work / "logs")
    probe = socketserver.ThreadingTCPServer((LISTEN_HOST, api_port), _Probe)
    threading.Thread(target=probe.serve_forever, daemon=True).start()
    env = {
        "DROP_PUBLIC_LISTEN": str(PUBLIC),
        "DROP_ADMIN_LISTEN": str(ADMIN),
        "DROP_API_PUBLIC_SERVERS": f"server host.docker.internal:{api_port};",
        "DROP_API_ADMIN_SERVERS": f"server host.docker.internal:{admin_port};",
        "DROP_GATEWAY_SERVERS": f"server host.docker.internal:{gateway_port};",
        "DROP_LIVE_SOCKETS_PER_ADDRESS": str(SOCKETS_PER_ADDRESS),
        "DROP_LOG_READS_RATE": "1r/m",
        "DROP_LOG_READS_BURST": str(LOG_READS_BURST),
        "DROP_SHARE_HOST": SHARE_HOST,
        "DROP_SHARE_READS_RATE": "1r/s",
        "DROP_SHARE_READS_BURST": str(SHARE_READS_BURST),
        "NGINX_ENVSUBST_FILTER": "^DROP_",  # the README's deployment: only DROP_* variables are rendered
        **DECOYS,
    }
    with Network() as network:
        nginx = (
            DockerContainer(NGINX_IMAGE)
            .with_network(network)
            .with_network_aliases("ingress", SHARE_HOST)
            .with_exposed_ports(PUBLIC, ADMIN)
            .with_volume_mapping(str(NGINX_DIR / "nginx.conf"), "/etc/nginx/nginx.conf", "ro")
            .with_volume_mapping(str(NGINX_DIR / "templates"), "/etc/nginx/templates", "ro")
            .with_volume_mapping(str(rendered), "/etc/nginx/drop", "ro")
            .with_kwargs(extra_hosts={"host.docker.internal": "host-gateway"})
        )
        for name, value in env.items():
            nginx = nginx.with_env(name, value)
        clients = tuple(
            DockerContainer(NGINX_IMAGE).with_network(network).with_command("sleep 3600") for _ in range(2)
        )
        with nginx, clients[0], clients[1]:
            public_port = int(nginx.get_exposed_port(PUBLIC))
            admin_port_out = int(nginx.get_exposed_port(ADMIN))
            _until(lambda: _answers(public_port), within=30, what="nginx")
            # 1. who nginx's upstream traffic comes from, as the API will see it, and what it forwards
            assert _answers(public_port, "/v1/drops?status=live", FORGED)
            _until(lambda: bool(_Probe.seen), within=10, what="the probe to see nginx")
            nginx_peer, probe_headers = _Probe.seen[0]
            probe.shutdown()
            probe.server_close()
            # 2. who this process is to nginx: the admin listener lets only that address in
            _answers(public_port, "/b12-who-am-i")
            match = re.search(r"^(\S+) \[[^]]+\] \"GET /b12-who-am-i\"", container_logs(nginx), re.M)
            assert match, "nginx logged no request line"
            host_address = match.group(1)
            (rendered / "admin_sources.conf").write_text(f"allow {host_address};\ndeny all;\n")
            # 3. the processes behind it, then a reload: new sources, no keepalive to the probe
            api = stack.api(
                "api-public",
                port=api_port,
                API_SURFACE="public",
                TRUSTED_PROXY_IPS=nginx_peer,
                RATE_LIMIT_LOGIN_IP_COUNT=str(LOGIN_LIMIT),
                RATE_LIMIT_ME_WRITES_COUNT=str(ME_WRITES_LIMIT),
            )
            admin_api = stack.api(
                "api-admin", port=admin_port, API_SURFACE="admin", TRUSTED_PROXY_IPS=nginx_peer
            )
            gateway = stack.gateway("gateway", port=gateway_port, TRUSTED_PROXY_IPS=nginx_peer)
            for proc in (api, admin_api, gateway):
                _until(lambda p=proc: _answers(p.port or 0, "/healthz"), within=60, what=proc.name)
            code, out = nginx.exec(["nginx", "-s", "reload"])
            assert code == 0, out
            _until(lambda: _answers(admin_port_out), within=10, what="the reload")
            edge = Edge(
                public_port,
                admin_port_out,
                nginx,
                clients,
                stack,
                api,
                admin_api,
                gateway,
                redis_url,
                nginx_peer,
                host_address,
                rendered,
                probe_headers,
            )
            yield edge
            stack.close()
            _assert_logs_clean(edge)


@pytest.fixture
def fresh(edge: Edge) -> Edge:
    """Each test starts with no rate-limit window used."""
    edge.flush_limits()
    return edge


def _assert_logs_clean(edge: Edge) -> None:
    """Rule 11 for the whole module: no secret in nginx's log or any process's (tests/_logscan.py). At
    teardown, so a `-k` or `--lf` run scans what it ran too."""
    nginx_log = edge.rendered.parent / "nginx.log"
    nginx_log.write_text(edge.nginx_logs(), encoding="utf-8")
    busy = [nginx_log, edge.api.log]  # these served the logins: an empty one would be a broken capture
    quiet = [log for log in edge.stack.log_files() if log not in busy]
    hits = scan(busy, secrets=edge.secrets, phones=edge.phones, quiet=quiet)
    assert not hits, [str(h) for h in hits]
