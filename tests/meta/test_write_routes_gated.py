"""Every state-changing /v1 route that takes a session must be consent-gated (B04 criterion 2, plan D3).

Walks the real app's routes, so a route added in B05+ without `ConsentedUserDep` fails here, not in prod.
"""

from __future__ import annotations

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts

from app.entrypoints.api import create_app
from app.modules.auth.interface import consented_user, current_user

# Writes that are allowed before consent: the consent itself and the session endpoints.
EXEMPT = {("POST", "/v1/me/consent"), ("POST", "/v1/auth/telebirr"), ("POST", "/v1/auth/refresh")}
READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def _calls(dependant: Dependant) -> set[object]:
    found: set[object] = {dependant.call}
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


def _write_routes() -> list[tuple[str, str, set[object]]]:
    out = []
    # FastAPI keeps included routers lazily; walk them like tools/contract_drift does.
    for ctx in iter_route_contexts(create_app().routes):
        route, path = ctx.original_route, str(ctx.path or "")
        if isinstance(route, APIRoute) and path.startswith("/v1/"):
            for method in set(ctx.methods or set()) - READ_METHODS:
                out.append((method, path, _calls(route.dependant)))
    return out


def test_every_write_route_requires_consent() -> None:
    writes = _write_routes()
    assert writes, "no write routes found"
    ungated = [
        f"{m} {p}"
        for m, p, calls in writes
        if (m, p) not in EXEMPT and current_user in calls and consented_user not in calls
    ]
    assert not ungated, f"write routes with a session but no consent gate: {ungated}"


def test_b04_writes_are_gated_and_exemptions_exist() -> None:
    by_route = {(m, p): calls for m, p, calls in _write_routes()}
    for route in [("PATCH", "/v1/me/preferences"), ("PUT", "/v1/me/limits"), ("POST", "/v1/me/break")]:
        assert consented_user in by_route[route], route
    assert current_user in by_route[("POST", "/v1/me/consent")]
    assert consented_user not in by_route[("POST", "/v1/me/consent")]
    assert set(by_route) >= EXEMPT


def test_writes_without_any_session_are_only_the_auth_ones() -> None:
    """A write with neither dependency would skip both auth and consent (webhooks in B09 must be listed)."""
    anonymous = {(m, p) for m, p, calls in _write_routes() if current_user not in calls}
    assert anonymous == {("POST", "/v1/auth/telebirr"), ("POST", "/v1/auth/refresh")}
