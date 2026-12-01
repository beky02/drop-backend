"""Render staging (B28, plan D4): a one-off probe of Render's proxy chain. `python -m tools.render_probe`.

Run once as a throwaway free web service (docs/runbooks/render-staging.md, "Check the client address"), open
its URL from the laptop and from a phone on mobile data, compare `derived` with each one's own public address,
then delete the service. `derived` is what the API and the gateway take as the caller's address: uvicorn's
`ProxyHeadersMiddleware` with `TRUSTED_PROXY_IPS` (the environment's, else `render_launch.TRUSTED_PROXIES`,
the list `render.yaml` sets).

It answers each caller with that caller's own addresses only (its peer, its headers), logs no request (no
access log, nothing printed per request) and stores nothing. Any path but `/` is 404.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any, Final

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from tools.render_launch import TRUSTED_PROXIES, render_port

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]

PEER_KEY: Final = "drop.probe.peer"
TRUSTED_KEY: Final = "drop.probe.trusted"
LIFETIME_S: Final = 3600.0
_HEADERS: Final = [
    (b"content-type", b"application/json"),
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
]
HEADERS: Final = ("x-forwarded-for", "x-forwarded-proto", "true-client-ip", "cf-connecting-ip", "x-real-ip")


def _host(client: Any) -> str | None:
    return str(client[0]) if client else None


async def _answer(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] != "http":
        return
    if scope["path"] != "/" or scope["method"] != "GET":
        body, status = b'{"detail":"not found"}', 404
    else:
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        report = {
            "peer": _host(scope.get(PEER_KEY)),
            "derived": _host(scope.get("client")),
            "trusted_proxy_ips": scope.get(TRUSTED_KEY),
            **{name: headers.get(name) for name in HEADERS},
        }
        body, status = json.dumps(report, indent=2).encode(), 200
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": _HEADERS,
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _gone(send: Send) -> None:
    await send({"type": "http.response.start", "status": 410, "headers": _HEADERS})
    await send(
        {"type": "http.response.body", "body": b'{"detail":"this probe has expired: delete the service"}'}
    )


def build(
    trusted: str, *, lifetime_s: float = LIFETIME_S
) -> Callable[[Scope, Receive, Send], Awaitable[None]]:
    """The probe app: the caller's peer is kept before the middleware rewrites `client`. After `lifetime_s` it
    answers 410 with no address (security-privacy NIT 1: a process that exits is restarted by Render, so a
    probe nobody deleted stays up but tells nothing)."""
    inner = ProxyHeadersMiddleware(_answer, trusted_hosts=trusted)  # type: ignore[arg-type]
    until = time.monotonic() + lifetime_s

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and time.monotonic() >= until:
            await _gone(send)
            return
        if scope["type"] == "http":
            scope = {**scope, PEER_KEY: scope.get("client"), TRUSTED_KEY: trusted}
        elif scope["type"] == "lifespan":
            message = await receive()
            while message["type"] != "lifespan.shutdown":
                await send({"type": "lifespan.startup.complete"})
                message = await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        await inner(scope, receive, send)  # type: ignore[arg-type]

    return app


def trusted_from_env() -> str:
    return os.environ.get("TRUSTED_PROXY_IPS") or ",".join(TRUSTED_PROXIES)


def main() -> None:
    import uvicorn

    uvicorn.run(
        build(trusted_from_env()),
        host="0.0.0.0",  # noqa: S104  # nosec B104 - Render's rule for web services
        port=int(render_port(os.environ)),
        proxy_headers=False,
        access_log=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
