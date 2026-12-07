"""B36 (contract 0.13.45) vs `contracts/openapi.yaml` beyond path drift, as the B05 file does: a product and a
kit with every prize-content field, through admin create and list, admin drop create, the public detail, by
code and the list cards, and the 422s of the new rules, validate against the schema their status declares.
The pure checks (the bounds against the code and migration 0028) are
`tests/unit/test_b36_product_content_schema.py`'s."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from tests._api import ApiRig
from tests._db import DbUrls
from tests._keys import KeySet
from tests._public_log import log_rig
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow

CDN = "https://cdn.example.et/p"
TV = {
    "name": 'LG 55" 4K Smart TV',
    "specs": {"Brand": "LG", "Screen": "55 inch", "Ports": "3 HDMI"},
    "condition": "NEW",
    "category": "TV",
    "costSantim": 7_000_000,
    "referencePriceSantim": 8_500_000,
    "images": [f"{CDN}/tv.webp", f"{CDN}/tv-2.webp"],
    "imageSmall": f"{CDN}/tv-160.webp",
    "imagesSmall": [f"{CDN}/tv-160.webp", f"{CDN}/tv-2-160.webp"],
    "description": "A 55 inch 4K smart TV.\nSealed box.",
    "keyFacts": [{"value": '55"', "label": "Screen"}, {"value": "4K", "label": "HDR picture"}],
    "highlights": [{"title": "4K picture", "line": "Four times the detail of Full HD."}],
}
KIT = {
    "name": "Game zone kit",
    "condition": "NEW",
    "category": "GAMING",
    "kind": "KIT",
    "items": [
        {"qty": 2, "name": "PlayStation 5", "note": "Disc edition, 1 TB", "valueSantim": 13_600_000},
        {"qty": 4, "name": "Controller", "valueSantim": 1_800_000, "imageSmall": f"{CDN}/pad.webp"},
    ],
    "costSantim": 12_000_000,
    "referencePriceSantim": 15_400_000,
    "images": [f"{CDN}/kit.webp"],
    "keyFacts": [{"value": "6", "label": "items in one prize"}],
    "businessIdeas": ["Charge per hour or per match."],
}


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def test_b36_bodies_match_contract(rig: ApiRig, contract: dict[str, Any]) -> None:
    c, seen = rig.client, set[str]()
    admin = rig.admin_headers
    for body in (TV, KIT):
        made = await c.post("/v1/admin/products", json=body, headers=admin())
        check(contract, "POST", "/admin/products", made, seen)
        created = await c.post(
            "/v1/admin/drops", json=await rig.drop_body(uuid.UUID(made.json()["id"])), headers=admin()
        )
        check(contract, "POST", "/admin/drops", created, seen)
        drop = created.json()
        await rig.publish(drop["id"])
        detail = await c.get(f"/v1/drops/{drop['id']}")
        check(contract, "GET", "/drops/{dropId}", detail, seen)
        assert detail.json()["joinedLastHour"] == 0
        by_code = await c.get(f"/v1/drops/by-code/{drop['code']}")
        check(contract, "GET", "/drops/by-code/{code}", by_code, seen)
    check(contract, "GET", "/admin/products", await c.get("/v1/admin/products", headers=admin()), seen)
    check(contract, "GET", "/drops", await c.get("/v1/drops", params={"status": "upcoming"}), seen)
    bad = await c.post("/v1/admin/products", json={**KIT, "referencePriceSantim": 1}, headers=admin())
    check(contract, "POST", "/admin/products", bad, seen)
    assert bad.json()["errors"][0]["loc"] == ["body", "items"]

    assert seen == {
        "POST /admin/products 201",
        "POST /admin/products 422",
        "POST /admin/products 422 VALIDATION",
        "GET /admin/products 200",
        "POST /admin/drops 201",
        "GET /drops/{dropId} 200",
        "GET /drops/by-code/{code} 200",
        "GET /drops 200",
    }
