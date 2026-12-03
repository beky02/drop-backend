"""B05 endpoints vs `contracts/openapi.yaml` beyond path drift (same approach as the B04 file).

- Every response these flows produce (successes, replays, 401/403/404/409/422) validates against the schema
  the contract declares for that status, every date-time has milliseconds and a `Z`, and every `*Santim` value
  is a JSON integer (B24, the BACKLOG's "Integers in every contract check").
- Beyond the schema: problem bodies are `application/problem+json`, their `code` is one the operation lists
  for that status, `LADDER_INVALID` always carries `reason`, and every `format: uri` value is an http(s) URL
  (jsonschema checks `uri` only with an extra package, so it's done here).
- The contract's admin request schemas and the code accept and refuse the same bodies. Phase and schedule
  rules are guardrails the schema can't express (they are in its description), so those aren't compared.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from sqlalchemy import text

from app.shared.errors import ErrorCode
from tests._api import ApiRig
from tests.contract.test_b04_responses_match_contract import _operation, _response_schema

pytestmark = pytest.mark.slow
MS_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
DATE_FIELDS = {
    "startAt",
    "registrationOpensAt",
    "registrationClosesAt",
    "deadlineAt",
    "registeredAt",
    "breakUntil",
    "requestedAt",  # B07 AdminApproval
    "expiresAt",
    "approvedAt",
}


def _rebase(schema: Any) -> Any:
    """Point every local `#/…` ref at the contract, so inline schemas with nested refs resolve too."""
    if isinstance(schema, dict):
        return {
            k: ("urn:contract" + v if k == "$ref" and v.startswith("#/") else _rebase(v))
            for k, v in schema.items()
        }
    if isinstance(schema, list):
        return [_rebase(v) for v in schema]
    return schema


def _validator(contract: dict[str, Any], schema: dict[str, Any]) -> Draft202012Validator:
    resource = Resource.from_contents(contract, default_specification=DRAFT202012)
    registry: Registry[Any] = Registry().with_resource("urn:contract", resource)
    return Draft202012Validator(
        _rebase(schema), registry=registry, format_checker=Draft202012Validator.FORMAT_CHECKER
    )


URI_FIELDS = {"image", "url"}
URL = re.compile(r"^https?://\S+$")
CODES = {c.value for c in ErrorCode}


def _uris_are_urls(body: Any) -> None:
    if isinstance(body, dict):
        for key, value in body.items():
            if key in URI_FIELDS:
                assert isinstance(value, str) and URL.match(value), (key, value)
            if key == "images":
                assert value and all(isinstance(v, str) and URL.match(v) for v in value), value
            _uris_are_urls(value)
    elif isinstance(body, list):
        for item in body:
            _uris_are_urls(item)


def _listed_codes(contract: dict[str, Any], method: str, path: str, status: int) -> set[str]:
    """The ErrorCodes an operation's response description names for this status (empty = not listed)."""
    response = _operation(contract, method, path)["responses"][str(status)]
    if "$ref" in response:  # B18: a shared response (Unauthenticated, ConsentRequired, …) names its codes
        response = contract["components"]["responses"][response["$ref"].rsplit("/", 1)[-1]]
    words = set(re.findall(r"\b[A-Z][A-Z_]{3,}\b", str(response.get("description", ""))))
    return words & CODES


def _santim_are_integers(body: Any) -> None:
    """Every `*Santim` value is a JSON integer (or null, or a list of them): the schema's `integer` takes
    `100.0` too (JSON Schema reads a zero fraction as an integer), so `check()` holds money to integers
    itself. Only `*Santim` keys: `fundingRatio` is the contract's one `number`."""
    if isinstance(body, dict):
        for key, value in body.items():
            if key.endswith("Santim"):
                values = value if isinstance(value, list) else [value]
                assert all(v is None or type(v) is int for v in values), (key, value)
            _santim_are_integers(value)
    elif isinstance(body, list):
        for item in body:
            _santim_are_integers(item)


def _dates_have_ms(body: Any) -> None:
    if isinstance(body, dict):
        for key, value in body.items():
            if key in DATE_FIELDS and value is not None:
                assert isinstance(value, str) and MS_UTC.fullmatch(value), (key, value)
            _dates_have_ms(value)
    elif isinstance(body, list):
        for item in body:
            _dates_have_ms(item)


def check(contract: dict[str, Any], method: str, path: str, resp: httpx.Response, seen: set[str]) -> None:
    schema = _response_schema(contract, method, path, resp.status_code)
    seen.add(f"{method} {path} {resp.status_code}")
    if schema is None:
        assert resp.content == b"", f"{method} {path} {resp.status_code} should have no body"
        return
    body = resp.json()
    errors = sorted(_validator(contract, schema).iter_errors(body), key=str)
    assert not errors, f"{method} {path} {resp.status_code}: {[e.message for e in errors]} in {body}"
    _dates_have_ms(body)
    _uris_are_urls(body)
    _santim_are_integers(body)
    if resp.status_code >= 400:
        assert resp.headers["content-type"].startswith("application/problem+json"), resp.headers
        listed = _listed_codes(contract, method, path, resp.status_code)
        assert not listed or body["code"] in listed, (
            f"{method} {path} {resp.status_code}: {body['code']} not in {listed}"
        )
        seen.add(f"{method} {path} {resp.status_code} {body['code']}")
        assert ("reason" in body) == (body["code"] == "LADDER_INVALID"), body


@pytest.mark.usefixtures("paid_flags_on")
async def test_b05_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    c, seen = api.client, set[str]()
    session = await api.consented_session()
    await api.fund(session, 5000)
    poor = await api.consented_session("251911000300")
    await api.fund(poor, 600)
    unconsented = await api.login("251911000301")

    # admin create / list / publish
    body = await api.drop_body(entry_fee_santim=1000)
    created = await c.post("/v1/admin/drops", json=body, headers=api.admin_headers("OPS"))
    check(contract, "POST", "/admin/drops", created, seen)
    drop = created.json()["id"]
    for bad in (
        {**body, "ladderSantim": [200, 400]},  # LADDER_INVALID + reason
        {**body, "phases": [{"fromS": 0, "resetS": 10}]},  # VALIDATION (guardrail)
        {**body, "entryFeeSantim": "1000"},  # VALIDATION (schema)
    ):
        check(contract, "POST", "/admin/drops", await c.post("/v1/admin/drops", json=bad,
                                                             headers=api.admin_headers()), seen)  # fmt: skip
    check(contract, "POST", "/admin/drops", await c.post("/v1/admin/drops", json=body), seen)  # 401
    forbidden = await c.post("/v1/admin/drops", json=body, headers=api.admin_headers("FINANCE"))
    check(contract, "POST", "/admin/drops", forbidden, seen)  # 403
    action = "/admin/drops/{dropId}/{action}"
    key = uuid.uuid4()
    for _ in range(2):  # 200 and its replay
        published = await c.post(
            f"/v1/admin/drops/{drop}/publish",
            json={"reason": "go live"},
            headers=api.admin_headers("OPS", key),
        )
        check(contract, "POST", action, published, seen)
    for path, payload, headers in (
        (f"/v1/admin/drops/{drop}/publish", {"reason": "again please"}, api.admin_headers()),  # 409
        (f"/v1/admin/drops/{uuid.uuid4()}/publish", {"reason": "go live"}, api.admin_headers()),  # 404
        (f"/v1/admin/drops/{drop}/pause", {"reason": "not yet"}, api.admin_headers()),  # 422
        (f"/v1/admin/drops/{drop}/publish", {"reason": "go"}, api.admin_headers()),  # 422
        (f"/v1/admin/drops/{drop}/publish", {"reason": "go live"}, api.admin_headers("SUPPORT")),  # 403
        (f"/v1/admin/drops/{drop}/publish", {"reason": "go live"}, {}),  # 401
    ):
        check(contract, "POST", action, await c.post(path, json=payload, headers=headers), seen)
    for headers in (api.admin_headers("COMPLIANCE"), api.admin_headers("SUPPORT"), {}):
        check(contract, "GET", "/admin/drops", await c.get("/v1/admin/drops", headers=headers), seen)

    # public reads
    for headers in ({}, api.bearer(session), {"Authorization": "Bearer nope"}):
        check(contract, "GET", "/drops", await c.get("/v1/drops", params={"status": "upcoming"},
                                                     headers=headers), seen)  # fmt: skip
        check(contract, "GET", "/drops/{dropId}", await c.get(f"/v1/drops/{drop}", headers=headers), seen)
    check(
        contract,
        "GET",
        "/drops",
        await c.get("/v1/drops", params={"status": "upcoming", "cursor": "x"}),
        seen,
    )
    check(contract, "GET", "/drops/{dropId}", await c.get(f"/v1/drops/{uuid.uuid4()}"), seen)
    check(contract, "GET", "/drops/{dropId}", await c.get("/v1/drops/nope"), seen)

    # join / leave / me / share
    reg = "/drops/{dropId}/registrations"

    async def join(s: dict[str, Any] | None, d: object, key: uuid.UUID | None = None) -> httpx.Response:
        headers = {} if s is None else api.write_headers(s, key)
        return await c.post(f"/v1/drops/{d}/registrations", headers=headers)

    async def leave(s: dict[str, Any], d: object) -> httpx.Response:
        return await c.delete(f"/v1/drops/{d}/registrations", headers=api.write_headers(s))

    key = uuid.uuid4()
    for _ in range(2):  # 201 and its replay
        check(contract, "POST", reg, await join(session, drop, key), seen)
    for s in (session, poor, unconsented):  # 200 ALREADY_JOINED, 409 INSUFFICIENT_FUNDS, 403 CONSENT_REQUIRED
        check(contract, "POST", reg, await join(s, drop), seen)
    check(contract, "POST", reg, await join(session, uuid.uuid4()), seen)  # 404
    check(contract, "POST", reg, await join(None, drop), seen)  # 401
    no_key = await c.post(f"/v1/drops/{drop}/registrations", headers=api.bearer(session))
    check(contract, "POST", reg, no_key, seen)  # 422
    check(contract, "DELETE", reg, await leave(session, drop), seen)  # 409 CANNOT_LEAVE_PAID
    free = await api.scheduled_drop(entry_fee_santim=0)
    await join(session, free)
    check(contract, "DELETE", reg, await leave(session, free), seen)  # 204
    check(contract, "DELETE", reg, await leave(session, uuid.uuid4()), seen)  # 404
    closed = await api.scheduled_drop(entry_fee_santim=0, start_in=timedelta(days=3))  # not open yet
    check(contract, "POST", reg, await join(session, closed), seen)  # 409 JOIN_CLOSED
    breaker = await api.consented_session("251911000302")
    await c.post("/v1/me/break", json={"duration": "24h"}, headers=api.write_headers(breaker))
    check(contract, "POST", reg, await join(breaker, free), seen)  # 409 ON_BREAK + breakUntil
    unticked = await api.consented_session("251911000304", acknowledged=False)  # B20b
    check(contract, "POST", reg, await join(unticked, free), seen)  # 409 ENTRY_FEE_ACK_REQUIRED
    ticked = await c.post(
        f"/v1/drops/{free}/registrations",
        headers=api.write_headers(unticked),
        json={"acknowledgeNonRefundable": True},
    )
    assert ticked.status_code == 201, ticked.text
    check(contract, "POST", reg, ticked, seen)  # 201 with the tick
    me = await c.get("/v1/me", headers=api.bearer(unticked))
    assert me.json()["entryFeeAcknowledged"] is True
    check(contract, "GET", "/me", me, seen)
    check(contract, "DELETE", reg, await c.delete(f"/v1/drops/{free}/registrations"), seen)  # 401
    check(contract, "DELETE", reg, await leave(unconsented, free), seen)  # 403 CONSENT_REQUIRED
    no_key = await c.delete(f"/v1/drops/{free}/registrations", headers=api.bearer(session))
    check(contract, "DELETE", reg, no_key, seen)  # 422
    suspended = await api.consented_session("251911000303")
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE msisdn = '+251911000303'"))
    for path in ("/drops", "/drops/{dropId}", "/drops/{dropId}/me", "/drops/{dropId}/share"):
        concrete = path.replace("{dropId}", str(drop))
        params = {"status": "upcoming"} if path == "/drops" else None
        check(
            contract,
            "GET",
            path,
            await c.get("/v1" + concrete, params=params, headers=api.bearer(suspended)),
            seen,
        )
    check(contract, "POST", reg, await join(suspended, free), seen)  # 403 FORBIDDEN
    for path in ("/drops/{dropId}/me", "/drops/{dropId}/share"):
        check(
            contract,
            "GET",
            path,
            await c.get("/v1" + path.replace("{dropId}", "nope"), headers=api.bearer(session)),
            seen,
        )
    for path in ("/drops/{dropId}/me", "/drops/{dropId}/share"):
        concrete = path.replace("{dropId}", str(drop))
        check(contract, "GET", path, await c.get("/v1" + concrete, headers=api.bearer(session)), seen)
        check(contract, "GET", path, await c.get("/v1" + concrete), seen)  # 401
        missing = path.replace("{dropId}", str(uuid.uuid4()))
        check(contract, "GET", path, await c.get("/v1" + missing, headers=api.bearer(session)), seen)  # 404

    expected = {
        *(f"POST /admin/drops {n}" for n in (201, 401, 403, 422)),
        *(f"POST {action} {n}" for n in (200, 401, 403, 404, 409, 422)),
        *(f"GET /admin/drops {n}" for n in (200, 401, 403)),
        *(f"GET /drops {n}" for n in (200, 401, 422)),
        *(f"GET /drops/{{dropId}} {n}" for n in (200, 401, 404, 422)),
        *(f"POST {reg} {n}" for n in (200, 201, 401, 403, 404, 409, 422)),
        *(f"DELETE {reg} {n}" for n in (204, 401, 403, 404, 409, 422)),
        *(f"GET /drops {n}" for n in (403,)),
        *(f"GET /drops/{{dropId}} {n}" for n in (403,)),
        *(f"GET /drops/{{dropId}}/{leaf} {n}" for leaf in ("me", "share") for n in (200, 401, 403, 404, 422)),
        f"POST {reg} 409 INSUFFICIENT_FUNDS",
        f"POST {reg} 409 JOIN_CLOSED",
        f"POST {reg} 409 ON_BREAK",
        f"POST {reg} 409 ENTRY_FEE_ACK_REQUIRED",
        f"POST {reg} 403 CONSENT_REQUIRED",
        f"POST {reg} 403 FORBIDDEN",
        f"DELETE {reg} 409 CANNOT_LEAVE_PAID",
        "POST /admin/drops 422 LADDER_INVALID",
        "POST /admin/drops 422 VALIDATION",
        f"POST {action} 409 INVALID_STATE",
    }
    assert expected <= seen, expected - seen


# ------------------------------------------------------------ the contract's request schemas == the code's
def _request_schema(contract: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    schema: dict[str, Any] = _operation(contract, method, path)["requestBody"]["content"]["application/json"][
        "schema"
    ]
    return schema


async def test_admin_create_body_matches_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    base = await api.drop_body()
    bodies: list[Any] = [
        base,
        {
            **base,
            "ladderSantim": [100] * 11,
        },  # allowed by the schema, refused by a guardrail (not VALIDATION)
        {**base, "entryFeeSantim": 6000},  # same
        {**base, "minRegistrations": 2},  # B26c (B25c folded, 0.13.36): refused
        {**base, "minRegistrations": 0},
        {**base, "maxDurationS": 10_800},  # B26c: refused
        {**base, "phases": [{"fromS": 0, "resetS": 300}]},  # B26c: a phase needs its kind
        {**base, "phases": [{"fromS": 0, "resetS": 300, "kind": "BOOST"}]},
        {**base, "phases": [{"fromS": 0, "resetS": 300, "kind": None}]},
        {**base, "phases": [{"fromS": 0, "resetS": 300, "kind": "FINAL"}]},  # allowed (one FINAL phase)
        {**base, "entryFeeSantim": 10.5},
        {**base, "entryFeeSantim": "1000"},
        {**base, "ladderSantim": [200, "300"]},
        {**base, "phases": [{"fromS": 0}]},
        {**base, "phases": [{"fromS": 0, "resetS": 300, "x": 1}]},
        {**base, "productId": "1234"},
        {**base, "productId": uuid.uuid4().hex},
        {**base, "startAt": "tomorrow"},
        {**base, "startAt": "2030-01-01T10:00:00"},
        {**base, "maxDurationS": None},
        {**base, "extra": True},
        [],
    ]
    validator = _validator(contract, _request_schema(contract, "POST", "/admin/drops"))
    for body in bodies:
        allowed = validator.is_valid(body)
        resp = await api.client.post("/v1/admin/drops", json=body, headers=api.admin_headers())
        refused = resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
        assert allowed != refused, f"{body!r}: contract allows={allowed}, got {resp.status_code} {resp.text}"


async def test_join_body_matches_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    """B20b (contract-keeper n4): the join's optional body as the contract has it is what the server takes. A
    free drop, so an allowed body joins (201, then 200) and a refused one is 422 `VALIDATION`."""
    session = await api.consented_session(acknowledged=False)
    free = await api.scheduled_drop(entry_fee_santim=0)
    bodies: list[Any] = [
        {"acknowledgeNonRefundable": True},
        {},
        {"acknowledgeNonRefundable": False},
        {"acknowledgeNonRefundable": "true"},
        {"acknowledgeNonRefundable": 1},
        {"acknowledgeNonRefundable": None},
        {"acknowledgeNonRefundable": True, "extra": True},
        {"acknowledge_non_refundable": True},
        None,
        True,
        [],
        "true",
    ]
    validator = _validator(contract, _request_schema(contract, "POST", "/drops/{dropId}/registrations"))
    for body in bodies:
        allowed = validator.is_valid(body)
        resp = await api.client.post(
            f"/v1/drops/{free}/registrations",
            content=json.dumps(body).encode(),
            headers={**api.write_headers(session), "Content-Type": "application/json"},
        )
        refused = resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
        assert allowed != refused, f"{body!r}: contract allows={allowed}, got {resp.status_code} {resp.text}"


async def test_admin_action_body_matches_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    validator = _validator(contract, _request_schema(contract, "POST", "/admin/drops/{dropId}/{action}"))
    for body in (
        {"reason": "ready to go"},
        {"reason": "ready to go", "approvalId": "a-1"},
        {"reason": "go"},
        {"reason": "x" * 501},
        {"reason": "ready to go", "approvalId": None},
        {"reason": "ready to go", "extra": 1},
        {},
        {"reason": 12345},
    ):
        drop = (await api.create_drop())["id"]
        allowed = validator.is_valid(body)
        resp = await api.client.post(
            f"/v1/admin/drops/{drop}/publish", json=body, headers=api.admin_headers()
        )
        refused = resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
        assert allowed != refused, f"{body!r}: contract allows={allowed}, got {resp.status_code}"
