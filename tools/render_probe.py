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
            "headers": [
                (b"content-type", b"application/json"),
                (b"cache-control", b"no-store"),
                (b"x-content-type-options", b"nosniff"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def build(trusted: str) -> Callable[[Scope, Receive, Send], Awaitable[None]]:
    """The probe app: the caller's peer is kept before the middleware rewrites `client`."""
    inner = ProxyHeadersMiddleware(_answer, trusted_hosts=trusted)  # type: ignore[arg-type]

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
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


async def serve(lifetime_s: float = LIFETIME_S) -> None:
    """Serve until SIGTERM, or for `lifetime_s` at most: a probe nobody deleted stops answering by itself
    (security-privacy NIT 4; Render then restarts it, so delete it)."""
    import asyncio

    import uvicorn

    config = uvicorn.Config(
        build(trusted_from_env()),
        host="0.0.0.0",  # noqa: S104  # nosec B104 - Render's rule for web services
        port=int(render_port(os.environ)),
        proxy_headers=False,
        access_log=False,
        log_level="warning",
    )
    server = uvicorn.Server(config)

    async def stop_later() -> None:
        await asyncio.sleep(lifetime_s)
        server.should_exit = True

    stopper = asyncio.create_task(stop_later())
    try:
        await server.serve()
    finally:
        stopper.cancel()


def main() -> None:
    import asyncio

    asyncio.run(serve())


if __name__ == "__main__":
    main()
