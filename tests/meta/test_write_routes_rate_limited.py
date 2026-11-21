"""Every non-admin /v1 write route is rate limited (B06, ADR-011; security review L6).

Walks the real app's routes: a write route added later without a call to `app.shared.ratelimit.enforce` in its
handler fails here. Admin routes sit behind the admin identity proxy (ADR-010) and are out of scope.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from fastapi.routing import APIRoute, iter_route_contexts

from app.entrypoints.api import ADMIN_PREFIX, create_app

READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def _write_handlers() -> list[tuple[str, str, Callable[..., Any]]]:
    out: list[tuple[str, str, Callable[..., Any]]] = []
    for ctx in iter_route_contexts(create_app().routes):
        route, path = ctx.original_route, str(ctx.path or "")
        if isinstance(route, APIRoute) and path.startswith("/v1/") and not path.startswith(ADMIN_PREFIX):
            for method in set(ctx.methods or set()) - READ_METHODS:
                out.append((method, path, route.endpoint))
    return out


def test_every_user_write_route_calls_the_limiter() -> None:
    writes = _write_handlers()
    assert len(writes) >= 9, writes  # auth ×2, /me ×4, join, leave, bids
    unlimited = [f"{m} {p}" for m, p, handler in writes if "enforce(" not in inspect.getsource(handler)]
    assert not unlimited, f"write routes without a rate limit: {unlimited}"
