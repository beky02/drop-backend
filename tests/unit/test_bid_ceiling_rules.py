"""B21c: where the bid decision ceiling starts, and its arithmetic (no database)."""

from __future__ import annotations

from fastapi.routing import APIRoute

from app.modules.bids import router as bids_router
from app.modules.bids.service import Ceiling


def test_the_ceiling_is_the_routes_first_dependency() -> None:
    """FastAPI solves a route's dependencies in declaration order: the ceiling's comes before the session's
    check, so its pool wait counts against the ceiling (B21c reviews: concurrency-clock M2, contract-keeper
    m1)."""
    (route,) = [
        r
        for r in bids_router.router.routes
        if isinstance(r, APIRoute) and r.path == "/drops/{dropId}/bids" and "POST" in (r.methods or set())
    ]
    calls = [dependency.call for dependency in route.dependant.dependencies]
    assert calls[0] is bids_router._ceiling
    assert len(calls) > 1  # the session's check (and its own) come after it


def test_a_ceiling_counts_down() -> None:
    assert Ceiling.after_ms(0).passed()
    assert Ceiling.after_ms(0).left_ms() <= 0
    far = Ceiling.after_ms(60_000)
    assert not far.passed() and 0 < far.left_ms() <= 60_000
