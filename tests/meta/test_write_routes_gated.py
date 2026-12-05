"""Every state-changing /v1 route that takes a session must be consent-gated (B04 criterion 2, plan D3), and
every /v1/admin route must take an admin token and check its role (B05, ADR-010).

Walks the real app's routes, so a route added later without `ConsentedUserDep` (or, under /admin, without
`require_admin_roles`) fails here, not in prod.
"""

from __future__ import annotations

import ast
import inspect
import textwrap

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts

from app.entrypoints.api import create_app
from app.modules.auth.interface import (
    CurrentUserDep,
    admin_principal,
    consented_user,
    current_user,
    optional_user,
    require_consent,
)

# Writes that are allowed before consent: the consent itself, the session endpoints, and the WebSocket ticket
# (B08: the contract exempts it from the consent gate and the Idempotency-Key rule; B21a: it needs a session).
EXEMPT = {
    ("POST", "/v1/me/consent"),
    ("POST", "/v1/auth/telebirr"),
    ("POST", "/v1/auth/refresh"),
    ("POST", "/v1/live/ticket"),
}
READ_METHODS = {"GET", "HEAD", "OPTIONS"}
# Writes whose body decides whether the consent is needed (B22d plan D5: a preferences patch that only turns
# notices or the mask off needs none, withdrawing is never gated). They take a session and call
# `require_consent` themselves for every other body: tests/integration/test_preferences_api.py holds them
# to it. B23c: the photo consent, where `show: false` (a withdrawal) needs none and `show: true` does
# (tests/integration/test_b23c_photo_consent.py). Each route with the line that decides, in its handler.
CONSENT_BY_BODY = {
    ("PATCH", "/v1/me/preferences"): "if not body.only_turns_off():",
    ("PUT", "/v1/awards/{dropId}/photo-consent"): "if body.show:",
}
# Writes that always need the consent but check it in their handler, after the body and the Idempotency-Key,
# in the order the contract states for them (a dependency runs before FastAPI reads the header and the body).
# B34b: the poll vote (plan D1), whose handler's first statement is the check
# (tests/integration/test_b34b_vote_api.py::test_consent_and_the_order_of_checks proves the 403).
CONSENT_IN_HANDLER = {("POST", "/v1/polls/{pollId}/votes")}


def _calls(dependant: Dependant) -> set[object]:
    found: set[object] = {dependant.call}
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


def _routes(*, writes_only: bool) -> list[tuple[str, str, set[object]]]:
    out = []
    # FastAPI keeps included routers lazily; walk them like tools/contract_drift does.
    for ctx in iter_route_contexts(create_app().routes):
        route, path = ctx.original_route, str(ctx.path or "")
        if isinstance(route, APIRoute) and path.startswith("/v1/"):
            methods = set(ctx.methods or set())
            for method in methods - READ_METHODS if writes_only else methods:
                out.append((method, path, _calls(route.dependant)))
    return out


def _write_routes() -> list[tuple[str, str, set[object]]]:
    return _routes(writes_only=True)


def test_every_write_route_requires_consent() -> None:
    writes = _write_routes()
    assert writes, "no write routes found"
    exempt = EXEMPT | set(CONSENT_BY_BODY) | CONSENT_IN_HANDLER
    ungated = [
        f"{m} {p}"
        for m, p, calls in writes
        if (m, p) not in exempt and current_user in calls and consented_user not in calls
    ]
    assert not ungated, f"write routes with a session but no consent gate: {ungated}"


def test_routes_whose_body_decides_take_a_session() -> None:
    """B22d: a `CONSENT_BY_BODY` route takes a session (never anonymous) and not the blanket gate, which would
    refuse its consent-free bodies; the list names only routes that exist."""
    by_route = {(m, p): calls for m, p, calls in _write_routes()}
    for route in CONSENT_BY_BODY:
        assert current_user in by_route[route], route
        assert consented_user not in by_route[route], route


def test_routes_whose_body_decides_call_the_consent_check() -> None:
    """B22d (security-privacy NIT-1): the handler of each `CONSENT_BY_BODY` route calls `require_consent`, the
    gate's one check, for every body but the consent-free ones (a fast guard; the slow
    `test_other_patches_still_need_consent` proves the 403)."""
    for ctx in iter_route_contexts(create_app().routes):
        route, path = ctx.original_route, str(ctx.path or "")
        if not isinstance(route, APIRoute):
            continue
        for method in set(ctx.methods or set()) & {m for m, _ in CONSENT_BY_BODY}:
            if (method, path) in CONSENT_BY_BODY:
                source = inspect.getsource(route.endpoint)
                assert "require_consent(request, user)" in source, (method, path)
                assert CONSENT_BY_BODY[(method, path)] in source, (method, path)


def test_routes_that_check_consent_in_the_handler_do_so_first() -> None:
    """B34b plan D1: a `CONSENT_IN_HANDLER` route takes a session (never anonymous), not the blanket gate, and
    its handler's first statement (after the docstring) is `require_consent(request, user)`, so no branch can
    skip it and nothing runs before it. Hardened (security review NIT 1): the name is the gate's own function,
    the endpoint isn't wrapped (a wrapper could run first; `getsource` reads through it), its one decorator is
    the route's, and `user` is the session parameter."""
    by_route = {(m, p): calls for m, p, calls in _write_routes()}
    found = set()
    for ctx in iter_route_contexts(create_app().routes):
        route, path = ctx.original_route, str(ctx.path or "")
        if not isinstance(route, APIRoute):
            continue
        for method in set(ctx.methods or set()):
            if (method, path) not in CONSENT_IN_HANDLER:
                continue
            found.add((method, path))
            assert current_user in by_route[(method, path)], (method, path)
            assert consented_user not in by_route[(method, path)], (method, path)
            endpoint = route.endpoint
            assert inspect.unwrap(endpoint) is endpoint, (method, path)
            assert endpoint.__globals__["require_consent"] is require_consent, (method, path)
            session = inspect.signature(endpoint, eval_str=True).parameters["user"].annotation
            assert session is CurrentUserDep, (method, path)  # the object itself (security re-read NIT 2)
            (func,) = ast.parse(textwrap.dedent(inspect.getsource(endpoint))).body
            assert isinstance(func, ast.AsyncFunctionDef | ast.FunctionDef), (method, path)
            assert len(func.decorator_list) == 1, (method, path)
            assert ast.unparse(func.decorator_list[0]).startswith(f"router.{method.lower()}("), (method, path)
            body = [
                s for s in func.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
            ]
            assert ast.unparse(body[0]) == "require_consent(request, user)", (method, path)
    assert found == CONSENT_IN_HANDLER


def test_b04_writes_are_gated_and_exemptions_exist() -> None:
    by_route = {(m, p): calls for m, p, calls in _write_routes()}
    for route in [("PUT", "/v1/me/limits"), ("POST", "/v1/me/break")]:  # preferences: CONSENT_BY_BODY (B22d)
        assert consented_user in by_route[route], route
    assert current_user in by_route[("POST", "/v1/me/consent")]
    assert consented_user not in by_route[("POST", "/v1/me/consent")]
    assert set(by_route) >= EXEMPT


# B09: telebirr calls these. The signature is the authentication (tests/integration/test_payment_webhook.py).
WEBHOOKS = {("POST", "/v1/webhooks/telebirr/payment")}
# B16: the phone login. No user yet (request, verify; B16c: sign-up, the sign-up token is the credential), or
# the refresh token is the credential (logout).
PHONE_LOGIN = {
    ("POST", "/v1/auth/otp/request"),
    ("POST", "/v1/auth/otp/verify"),
    ("POST", "/v1/auth/signup"),
    ("POST", "/v1/auth/logout"),
}


def test_writes_without_any_session_are_only_the_auth_ones() -> None:
    """A write with neither a user session nor an admin token would skip auth (webhooks in B09 must be
    listed). No write takes an optional session: the ticket's was the last (B21a: no spectator tickets)."""
    by_route = {(m, p): calls for m, p, calls in _write_routes()}
    anonymous = {
        (m, p)
        for (m, p), calls in by_route.items()
        if current_user not in calls and admin_principal not in calls
    }
    assert anonymous == {
        ("POST", "/v1/auth/telebirr"),
        ("POST", "/v1/auth/refresh"),
        *PHONE_LOGIN,
        *WEBHOOKS,
    }
    ticket = by_route[("POST", "/v1/live/ticket")]
    assert current_user in ticket and consented_user not in ticket  # the contract: no consent for a ticket
    assert not any(optional_user in calls for calls in by_route.values())


def test_b05_user_writes_are_consent_gated() -> None:
    by_route = {(m, p): calls for m, p, calls in _write_routes()}
    for route in [
        ("POST", "/v1/drops/{dropId}/registrations"),
        ("DELETE", "/v1/drops/{dropId}/registrations"),
    ]:
        assert consented_user in by_route[route], route


def test_every_admin_route_checks_the_admin_token_and_a_role() -> None:
    """Reads too: the admin list shows fees and costs. A user session never opens an admin route."""
    admin = [(m, p, calls) for m, p, calls in _routes(writes_only=False) if p.startswith("/v1/admin/")]
    assert {(m, p) for m, p, _ in admin} >= {
        ("POST", "/v1/admin/drops"),
        ("GET", "/v1/admin/drops"),
        ("POST", "/v1/admin/drops/{dropId}/{action}"),
    }
    for m, p, calls in admin:
        assert admin_principal in calls, (m, p)
        assert any(getattr(c, "admin_roles", None) for c in calls), f"{m} {p} has no role check"
        assert current_user not in calls, (m, p)


def _every_route() -> list[tuple[str, set[object]]]:
    """Every HTTP and WebSocket route anywhere in the app, not only under /v1 (security review L6)."""
    out = []
    for ctx in iter_route_contexts(create_app().routes):
        route, path = ctx.original_route, str(ctx.path or "")
        if isinstance(route, APIRoute | APIWebSocketRoute):
            out.append((path, _calls(route.dependant)))
    return out


def test_admin_routes_live_only_under_admin() -> None:
    """The admin ingress rule (`/v1/admin/*` only on the admin ingress) relies on this: an admin dependency
    only under /v1/admin, and nothing that looks like an admin route without one."""
    for path, calls in _every_route():
        if admin_principal in calls:
            assert path.startswith("/v1/admin/"), path
        if "/admin" in path.lower():
            assert path.startswith("/v1/admin/") and admin_principal in calls, path


def test_b09_wallet_writes_are_consent_gated() -> None:
    by_route = {(m, p): calls for m, p, calls in _write_routes()}
    route = ("POST", "/v1/wallet/topups")
    assert consented_user in by_route[route], route
