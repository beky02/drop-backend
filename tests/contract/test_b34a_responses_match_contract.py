"""B34a `/polls/current` and `/admin/polls*` vs `contracts/openapi.yaml` beyond path drift (B05's `check`):
every response these flows produce validates against the schema the contract declares for its status (ms
dates, listed `ErrorCode`s); and the contract's `AdminPollCreate` and the code accept and refuse the same
bodies (the text rules and the database clock's check are in the description, not the schema, so those aren't
compared)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.shared.ratelimit import InFlightCap
from tests._api import ApiRig
from tests._polls import poll_body, votes
from tests.contract.test_b05_responses_match_contract import _validator, check

pytestmark = pytest.mark.slow

# (overrides, accepted by both): the schema's own rules only
REQUEST_CASES: list[tuple[dict[str, Any], bool]] = [
    ({}, True),
    ({"options": [{"label": "A"}, {"label": "B"}]}, True),
    ({"options": [{"label": f"P{n}"} for n in range(6)]}, True),
    ({"title": "x" * 120}, True),
    ({"options": [{"label": "A"}]}, False),
    ({"options": [{"label": f"P{n}"} for n in range(7)]}, False),
    ({"options": [{"label": ""}, {"label": "B"}]}, False),
    ({"options": [{"label": "x" * 121}, {"label": "B"}]}, False),
    ({"options": [{"label": "A", "position": 1}, {"label": "B"}]}, False),
    ({"options": [{}, {"label": "B"}]}, False),
    ({"title": ""}, False),
    ({"title": "x" * 121}, False),
    ({"title": None}, False),
    ({"opensAt": None}, False),
    ({"endsAt": 1764608400000}, False),
    ({"status": "OPEN"}, False),
]


async def test_b34a_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    c, seen = api.client, set[str]()
    current, admin, opened_path, closed_path = (
        "/polls/current",
        "/admin/polls",
        "/admin/polls/{pollId}/open",
        "/admin/polls/{pollId}/close",
    )
    check(contract, "GET", current, await c.get("/v1" + current), seen)  # 200, null
    body, key = await poll_body(api), uuid.uuid4()
    for _ in range(2):  # 201 and its replay
        check(
            contract,
            "POST",
            admin,
            await c.post("/v1" + admin, json=body, headers=api.admin_headers(key=key)),
            seen,
        )
    created = (await c.post("/v1" + admin, json=body, headers=api.admin_headers(key=key))).json()
    other = await c.post("/v1" + admin, json={**body, "title": "Other"}, headers=api.admin_headers(key=key))
    check(contract, "POST", admin, other, seen)  # 422: the key's other body
    for headers in (api.admin_headers("FINANCE"), {}):  # 403, 401
        check(contract, "POST", admin, await c.post("/v1" + admin, json=body, headers=headers), seen)
        check(contract, "GET", admin, await c.get("/v1" + admin, headers=headers), seen)
    poll_id = created["id"]
    url = f"/v1/admin/polls/{poll_id}"
    check(
        contract, "POST", opened_path, await c.post(url + "/open", headers=api.admin_headers()), seen
    )  # 200
    check(
        contract, "POST", opened_path, await c.post(url + "/open", headers=api.admin_headers()), seen
    )  # 409
    missing = f"/v1/admin/polls/{uuid.uuid4()}"
    check(
        contract, "POST", opened_path, await c.post(missing + "/open", headers=api.admin_headers()), seen
    )  # 404
    check(
        contract,
        "POST",
        opened_path,
        await c.post("/v1/admin/polls/x/open", headers=api.admin_headers()),
        seen,
    )
    check(
        contract, "POST", opened_path, await c.post(url + "/open", headers=api.admin_headers("SUPPORT")), seen
    )
    check(contract, "POST", opened_path, await c.post(url + "/open"), seen)  # 401
    await votes(api.engine, poll_id, [2, 1, 0])
    check(contract, "GET", current, await c.get("/v1" + current), seen)  # 200, the poll
    check(contract, "GET", admin, await c.get("/v1" + admin, headers=api.admin_headers()), seen)  # 200
    check(
        contract, "POST", closed_path, await c.post(url + "/close", headers=api.admin_headers()), seen
    )  # 200
    check(
        contract, "POST", closed_path, await c.post(url + "/close", headers=api.admin_headers()), seen
    )  # 409
    check(contract, "POST", closed_path, await c.post(missing + "/close", headers=api.admin_headers()), seen)
    check(
        contract,
        "POST",
        closed_path,
        await c.post(url + "/close", headers=api.admin_headers("FINANCE")),
        seen,
    )
    check(contract, "POST", closed_path, await c.post(url + "/close"), seen)  # 401
    app = api.client._transport.app  # type: ignore[attr-defined]  # the ASGI app the rig drives
    cap = InFlightCap(1)
    app.state.polls_shared_in_flight = cap
    async with cap.slot():
        check(contract, "GET", current, await c.get("/v1" + current), seen)  # 503
    post_admin, get_admin, post_open, post_close = (
        f"POST {admin}",
        f"GET {admin}",
        f"POST {opened_path}",
        f"POST {closed_path}",
    )
    assert seen >= {
        f"GET {current} 200", f"GET {current} 503 INTERNAL",
        f"{post_admin} 201", f"{post_admin} 422 VALIDATION", f"{post_admin} 403 FORBIDDEN",
        f"{post_admin} 401 UNAUTHENTICATED", f"{get_admin} 200", f"{get_admin} 403 FORBIDDEN",
        f"{get_admin} 401 UNAUTHENTICATED",
        f"{post_open} 200", f"{post_open} 409 INVALID_STATE", f"{post_open} 404 NOT_FOUND",
        f"{post_open} 422 VALIDATION", f"{post_open} 403 FORBIDDEN", f"{post_open} 401 UNAUTHENTICATED",
        f"{post_close} 200", f"{post_close} 409 INVALID_STATE", f"{post_close} 404 NOT_FOUND",
        f"{post_close} 403 FORBIDDEN", f"{post_close} 401 UNAUTHENTICATED",
    }  # fmt: skip


@pytest.mark.parametrize(("overrides", "accepted"), REQUEST_CASES)
async def test_b34a_request_schema_agrees(
    api: ApiRig, contract: dict[str, Any], overrides: dict[str, Any], accepted: bool
) -> None:
    body = {**await poll_body(api), **overrides}
    schema = contract["components"]["schemas"]["AdminPollCreate"]
    assert _validator(contract, schema).is_valid(body) is accepted, body
    resp = await api.client.post("/v1/admin/polls", json=body, headers=api.admin_headers())
    assert resp.status_code == (201 if accepted else 422), resp.text
