"""Every B04 response body validates against its schema in `contracts/openapi.yaml` (drift checks only paths).

Bodies come from the real app on the Testcontainers DB (slow). The contract's `$ref`s are resolved locally.
"""

from __future__ import annotations

from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from tests._api import ApiRig

pytestmark = pytest.mark.slow


def _validator(contract: dict[str, Any], schema: dict[str, Any]) -> Draft202012Validator:
    registry: Registry[Any] = Registry().with_resource(
        "urn:contract", Resource.from_contents(contract, default_specification=DRAFT202012)
    )
    resolved = {"$ref": "urn:contract" + schema["$ref"]} if "$ref" in schema else schema
    return Draft202012Validator(
        resolved, registry=registry, format_checker=Draft202012Validator.FORMAT_CHECKER
    )


def _response_schema(contract: dict[str, Any], method: str, path: str, status: str) -> dict[str, Any]:
    response = contract["paths"][path][method.lower()]["responses"][status]
    if "$ref" in response:
        name = response["$ref"].rsplit("/", 1)[-1]
        response = contract["components"]["responses"][name]
    content = response["content"]
    media = "application/json" if "application/json" in content else "application/problem+json"
    schema: dict[str, Any] = content[media]["schema"]
    return schema


def _check(contract: dict[str, Any], method: str, path: str, status: int, body: Any) -> None:
    schema = _response_schema(contract, method, path, str(status))
    errors = sorted(_validator(contract, schema).iter_errors(body), key=str)
    assert not errors, f"{method} {path} {status}: {[e.message for e in errors]}"


async def test_b04_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    session = await api.login()
    _check(contract, "POST", "/auth/telebirr", 200, session)
    _check(contract, "GET", "/me", 200, await api.me(session))

    gated = await api.client.put(
        "/v1/me/limits", json={"dailyLimitSantim": 1}, headers=api.write_headers(session)
    )
    _check(contract, "PUT", "/me/limits", 403, gated.json())
    bad = await api.client.post(
        "/v1/me/consent", json={"version": "x", "isAdult": True}, headers=api.write_headers(session)
    )
    _check(contract, "POST", "/me/consent", 422, bad.json())
    await api.consent(session)

    calls = [
        ("PATCH", "/me/preferences", {"locale": "en"}),
        ("PUT", "/me/limits", {"dailyLimitSantim": 10_000}),
        ("PUT", "/me/limits", {"dailyLimitSantim": 20_000}),  # pending raise: non-null pending fields
        ("POST", "/me/break", {"duration": "24h"}),
    ]
    for method, path, body in calls:
        resp = await api.client.request(method, "/v1" + path, json=body, headers=api.write_headers(session))
        _check(contract, method, path, resp.status_code, resp.json())
    _check(contract, "GET", "/me", 200, await api.me(session))  # breakUntil + pending set

    refreshed = await api.client.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    _check(contract, "POST", "/auth/refresh", 200, refreshed.json())
    reused = await api.client.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    _check(contract, "POST", "/auth/refresh", 401, reused.json())
    for code, status in [("test-nope", 401), ("test-251912345642-minor", 403)]:
        resp = await api.client.post("/v1/auth/telebirr", json={"authCode": code})
        assert resp.status_code == status
        _check(contract, "POST", "/auth/telebirr", status, resp.json())
    unauth = await api.client.get("/v1/me")
    _check(contract, "GET", "/me", 401, unauth.json())
