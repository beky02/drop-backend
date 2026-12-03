"""B29 `/admin/products` vs `contracts/openapi.yaml` beyond path drift (B05's `check`): every response these
flows produce (201, its replay, 200, 401, 403, 422, 503 not reached) validates against the schema the contract
declares for its status, with ms dates, http(s) URIs and integer santim; and the contract's
`AdminProductCreate` and the code accept and refuse the same bodies (the public-text and image-host rules are
in the description, not the schema, so those aren't compared)."""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest

from tests._api import ApiRig
from tests.contract.test_b05_responses_match_contract import _validator, check

pytestmark = pytest.mark.slow
MS_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
IMG = "https://cdn.example.et/p/a17.webp"
BODY: dict[str, Any] = {
    "name": "Galaxy A17 128 GB",
    "condition": "NEW",
    "category": "PHONE",
    "costSantim": 3_300_000,
    "images": [IMG],
}
# (overrides, accepted by both): the schema's own rules only
REQUEST_CASES: list[tuple[dict[str, Any], bool]] = [
    ({}, True),
    ({"specs": {"Storage": "128 GB"}, "stock": 0, "referencePriceSantim": None, "imageSmall": None}, True),
    ({"imageMedium": "https://cdn.example.et:8443/m.webp?v=2", "warranty": "1 year"}, True),
    ({"name": ""}, False),
    ({"name": "x" * 121}, False),
    ({"condition": "BROKEN"}, False),
    ({"category": "CAR"}, False),
    ({"costSantim": -1}, False),
    ({"costSantim": 1_000_000_001}, False),
    ({"costSantim": 1.5}, False),
    ({"images": []}, False),
    ({"images": [IMG] * 11}, False),
    ({"images": ["http://cdn.example.et/p.webp"]}, False),
    ({"images": ["https://cdn.example.et"]}, False),
    ({"imageSmall": "https://cdn.example.et/a b.webp"}, False),
    ({"specs": {"k": 1}}, False),
    ({"specs": {"k": "v" * 301}}, False),
    ({"specs": {f"k{i}": "v" for i in range(31)}}, False),
    ({"stock": -1}, False),
    ({"referenceEvidence": {}}, False),
    (
        {"specs": {"k" * 60: "v"}, "warranty": "x" * 500, "deliveryTerms": "x" * 2000, "stock": 1_000_000},
        True,
    ),
    (
        {"referencePriceSantim": 1_000_000_000, "referenceSource": "r" * 500, "retailerReference": "s" * 500},
        True,
    ),
    ({"specs": {"k" * 61: "v"}}, False),
    ({"warranty": "x" * 501}, False),
    ({"deliveryTerms": "x" * 2001}, False),
    ({"referenceSource": "x" * 501}, False),
    ({"retailerReference": "x" * 501}, False),
    ({"stock": 1_000_001}, False),
    ({"referencePriceSantim": 1_000_000_001}, False),
    ({"referencePriceSantim": -1}, False),
]


async def test_b29_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    c, seen, path = api.client, set[str](), "/admin/products"
    key = uuid.uuid4()
    for _ in range(2):  # 201 and its replay
        created = await c.post("/v1" + path, json=BODY, headers=api.admin_headers("OPS", key))
        check(contract, "POST", path, created, seen)
        assert MS_UTC.fullmatch(created.json()["createdAt"])
    reused = await c.post("/v1" + path, json={**BODY, "name": "Other"}, headers=api.admin_headers("OPS", key))
    check(contract, "POST", path, reused, seen)  # 422: the key's other body
    for headers in (api.admin_headers("FINANCE"), {}):  # 403, 401
        check(contract, "POST", path, await c.post("/v1" + path, json=BODY, headers=headers), seen)
    for headers in (api.admin_headers("COMPLIANCE"), api.admin_headers("SUPPORT"), {}):  # 200, 403, 401
        listed = await c.get("/v1" + path, headers=headers)
        check(contract, "GET", path, listed, seen)
    post, get = "POST /admin/products", "GET /admin/products"
    assert seen >= {
        f"{post} 201", f"{post} 422 VALIDATION", f"{post} 403 FORBIDDEN", f"{post} 401 UNAUTHENTICATED",
        f"{get} 200", f"{get} 403 FORBIDDEN", f"{get} 401 UNAUTHENTICATED",
    }  # fmt: skip


@pytest.mark.parametrize(("overrides", "accepted"), REQUEST_CASES)
async def test_b29_request_schema_agrees(
    api: ApiRig, contract: dict[str, Any], overrides: dict[str, Any], accepted: bool
) -> None:
    body = {**BODY, **overrides}
    schema = contract["components"]["schemas"]["AdminProductCreate"]
    assert _validator(contract, schema).is_valid(body) is accepted, body
    resp = await api.client.post("/v1/admin/products", json=body, headers=api.admin_headers())
    assert resp.status_code == (201 if accepted else 422), resp.text
