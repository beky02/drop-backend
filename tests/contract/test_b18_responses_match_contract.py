"""B18 vs contract 0.13.1 beyond path drift (the B05–B11 approach): `GET /config`'s 200 and 304 validate
against the schema and headers the contract declares; the shared 401/403 responses (request 001) are
referenced wherever they fit; `$defs/base` declares every name it requires (request 006); B18's marks are
gone."""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.entrypoints.api import CORS_EXPOSED_HEADERS, CORS_METHODS, CORS_REQUEST_HEADERS
from tests._api import ApiRig
from tests.contract.test_b05_responses_match_contract import check
from tools.contract_marks import PENDING

CONFIG = "/config"
USER_SHARED = {"Unauthenticated", "ConsentRequired", "Forbidden"}
METHODS = ("get", "put", "post", "patch", "delete")


@pytest.mark.slow
async def test_config_matches_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    seen: set[str] = set()
    ok = await api.client.get("/v1/config")
    check(contract, "GET", CONFIG, ok, seen)
    same = await api.client.get("/v1/config", headers={"If-None-Match": ok.headers["etag"]})
    check(contract, "GET", CONFIG, same, seen)
    assert seen == {"GET /config 200", "GET /config 304"}
    declared = contract["paths"][CONFIG]["get"]["responses"]
    for resp in (ok, same):
        status = str(resp.status_code)
        assert set(declared[status]["headers"]) == {"ETag", "Cache-Control"}
        assert (
            resp.headers["cache-control"] == declared[status]["headers"]["Cache-Control"]["schema"]["const"]
        )
    for rule in ("handle", "claimName"):
        re.compile(ok.json()[rule]["pattern"])


def _operations(contract: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (method, path, op)
        for path, item in contract["paths"].items()
        for method, op in item.items()
        if method in METHODS
    ]


def _ref(response: dict[str, Any]) -> str | None:
    ref = response.get("$ref")
    return str(ref).rsplit("/", 1)[-1] if ref else None


def test_shared_auth_responses(contract_full: dict[str, Any]) -> None:
    """001: every user operation that declares a plain 401 references `Unauthenticated`, every admin one
    `AdminUnauthenticated`; the 403s that said exactly `ConsentRequired`'s or `Forbidden`'s codes reference
    them. Each shared response is a problem with an example of its code."""
    shared = contract_full["components"]["responses"]
    for name, code in [
        ("Unauthenticated", "UNAUTHENTICATED"),
        ("AdminUnauthenticated", "UNAUTHENTICATED"),
        ("ConsentRequired", "CONSENT_REQUIRED"),
        ("Forbidden", "FORBIDDEN"),
    ]:
        media = shared[name]["content"]["application/problem+json"]
        assert media["schema"] == {"$ref": "#/components/schemas/Problem"}
        assert media["example"]["code"] == code, name
    for method, path, op in _operations(contract_full):
        responses = op.get("responses", {})
        admin = path.startswith("/admin/")
        optional = {} in op.get("security", contract_full.get("security", []))  # no token is fine there
        if "401" in responses and _ref(responses["401"]) is not None:
            assert not optional, (method, path)  # their 401: a token that doesn't verify, call without one
            assert _ref(responses["401"]) == ("AdminUnauthenticated" if admin else "Unauthenticated"), path
        if "403" in responses:
            ref = _ref(responses["403"])
            if ref is not None:
                assert not admin and ref in USER_SHARED, (method, path, ref)
            else:
                text = responses["403"]["description"]
                assert text not in (
                    "FORBIDDEN (account suspended or closed)",
                    "CONSENT_REQUIRED | FORBIDDEN (account suspended or closed)",
                ), (method, path)
    used = {
        _ref(r)
        for _, _, op in _operations(contract_full)
        for r in op.get("responses", {}).values()
        if _ref(r)
    }
    assert used >= USER_SHARED | {"AdminUnauthenticated"}


def test_ws_base_declares_type(ws_schema_full: dict[str, Any]) -> None:
    base = ws_schema_full["$defs"]["base"]
    assert set(base["required"]) <= set(base["properties"])
    assert base["properties"]["type"] == {"type": "string"}


def test_b18s_marks_are_gone(contract_full: dict[str, Any], ws_schema_full: dict[str, Any]) -> None:
    """0.13.1 retires every B18 mark; the paid-bids-only ones belong to B18a."""
    assert [e for e in contract_full.get(PENDING, []) if e["task"] == "B18"] == []
    text = str(contract_full) + str(ws_schema_full)
    assert "'B18'" not in text and '"B18"' not in text


def test_cors_rules_match_the_contract(contract_full: dict[str, Any]) -> None:
    """The headers and methods the contract lets a cross-origin client use are the ones the API allows."""
    rule = contract_full["info"]["description"]
    for header in (*CORS_REQUEST_HEADERS, *CORS_EXPOSED_HEADERS):
        assert f"`{header}`" in rule, header
    assert "GET, POST, PUT, PATCH or DELETE" in rule and CORS_METHODS == (
        "GET",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
    )
    assert "Access-Control-Expose-Headers: Retry-After, X-Server-Time" in rule
