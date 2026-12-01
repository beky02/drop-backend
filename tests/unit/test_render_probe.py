"""B28 plan D4: `tools/render_probe.py` shows what the app takes as a caller's address behind Render's proxy
chain (plan criterion 7). The chains below are the community-reported ones: the peer is a 10.x address,
`X-Forwarded-For` ends with the Cloudflare edge Render's proxy saw."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from tools.render_launch import TRUSTED_PROXIES
from tools.render_probe import build

ALL = ",".join(TRUSTED_PROXIES)
SENT: list[list[dict[str, Any]]] = []  # each call's ASGI messages, for the header check
PEER = ("10.21.157.68", 41000)


def _call(app: Any, *, path: str = "/", headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": PEER,
        "server": ("10.0.0.5", 10000),
    }
    sent: list[dict[str, Any]] = []
    SENT.append(sent)

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return sent[0]["status"], json.loads(body)


@pytest.mark.parametrize(
    ("xff", "trusted", "derived"),
    [
        ("99.61.165.29, 104.22.17.40", ALL, "99.61.165.29"),  # the phone's own address
        ("6.6.6.6, 99.61.165.29, 104.22.17.40", ALL, "99.61.165.29"),  # a forged first entry is ignored
        ("2001:db8::1, 2a06:98c3::5", ALL, "2001:db8::1"),  # Cloudflare's split /29 over IPv6
        ("99.61.165.29, 104.22.17.40", "10.0.0.0/8", "104.22.17.40"),  # Render alone: everyone on an edge
        ("99.61.165.29, 104.22.17.40", "127.0.0.1", "10.21.157.68"),  # nothing trusted: the proxy itself
    ],
)
def test_probe_reports_what_the_app_would_take(xff: str, trusted: str, derived: str) -> None:
    status, report = _call(build(trusted), headers={"x-forwarded-for": xff, "true-client-ip": "99.61.165.29"})
    assert status == 200
    assert report["peer"] == PEER[0]
    assert report["derived"] == derived
    assert report["x-forwarded-for"] == xff
    assert report["true-client-ip"] == "99.61.165.29"
    assert report["trusted_proxy_ips"] == trusted


def test_probe_logs_nothing(capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture) -> None:
    status, _ = _call(build(ALL), headers={"x-forwarded-for": "99.61.165.29, 104.22.17.40"})
    assert SENT[-1][0]["headers"][-1] == (b"x-content-type-options", b"nosniff")
    missing, body = _call(build(ALL), path="/v1/admin/drops")
    assert (status, missing, body) == (200, 404, {"detail": "not found"})
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""
    assert caplog.records == []


def test_an_expired_probe_tells_nothing() -> None:
    status, body = _call(build(ALL, lifetime_s=0), headers={"x-forwarded-for": "99.61.165.29, 104.22.17.40"})
    assert (status, body) == (410, {"detail": "this probe has expired: delete the service"})
