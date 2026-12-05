"""B33 (contract 0.13.41) vs `contracts/openapi.yaml` beyond path drift, as the B05 file does: a business
kit's answers (admin create and list, admin drop create, the public detail, by-code, the `kind=kit` and
every-drop lists), a kit's and a product's winner rows, `GET /config`'s `display`, and the 422s of the new
rules (a kit with one item, a cursor from another kind, an unknown kind) validate against the schema their
status declares.
The pure checks (the kinds, the categories and the kit bounds against the code) are
`tests/unit/test_admin_product_schema.py`'s."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.modules.lifecycle.interface import close_due
from app.shared.db import db_now_ms, tx
from tests._api import ApiRig
from tests._bidders import make_bidders, post_bid, start_drop
from tests._claims import SHORT
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import log_rig
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow

GAME_ZONE = [
    {"qty": 2, "name": "55-inch TV"},
    {"qty": 2, "name": "PS5 console"},
    {"qty": 4, "name": "Controller"},
]
KIT = {
    "name": "Game zone kit",
    "condition": "NEW",
    "category": "GAMING",
    "kind": "KIT",
    "items": GAME_ZONE,
    "costSantim": 9_000_000,
    "referencePriceSantim": 12_000_000,
    "images": ["https://cdn.example.et/p/kit.webp"],
    "imageMedium": "https://cdn.example.et/p/kit-720.webp",
}


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _won(rig: ApiRig, product: uuid.UUID, entry: int) -> None:
    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        drop, _ = await insert_drop(
            conn,
            product,
            status="SCHEDULED",
            entry_fee_santim=entry,
            ladder=DEFAULT_LADDER_SANTIM,
            phases=SHORT,
            start_at=now - timedelta(minutes=1),
        )
        await start_drop(conn, drop, deadline_in=timedelta(seconds=2), started_ago=timedelta(minutes=1))
    people = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2, entry_fee_santim=entry)
    for who in people:
        assert (await post_bid(rig.client, who, drop, 1)).status_code == 201
    for _ in range(100):
        if (await close_due(rig.engine, drop)).status == "AWARDED":
            return
        await asyncio.sleep(0.1)
    raise AssertionError("the drop didn't close")  # pragma: no cover


async def test_b33_bodies_match_contract(rig: ApiRig, contract: dict[str, Any]) -> None:
    c, seen = rig.client, set[str]()
    admin = rig.admin_headers

    made = await c.post("/v1/admin/products", json=KIT, headers=admin())
    check(contract, "POST", "/admin/products", made, seen)
    kit = made.json()
    assert (kit["kind"], kit["items"]) == ("KIT", GAME_ZONE)
    one = await c.post("/v1/admin/products", json={**KIT, "items": GAME_ZONE[:1]}, headers=admin())
    check(contract, "POST", "/admin/products", one, seen)
    check(contract, "GET", "/admin/products", await c.get("/v1/admin/products", headers=admin()), seen)

    created = await c.post("/v1/admin/drops", json=await rig.drop_body(uuid.UUID(kit["id"])), headers=admin())
    check(contract, "POST", "/admin/drops", created, seen)
    drop = created.json()
    await rig.publish(drop["id"])
    await rig.scheduled_drop()  # a product drop beside it
    detail = await c.get(f"/v1/drops/{drop['id']}")
    check(contract, "GET", "/drops/{dropId}", detail, seen)
    check(contract, "GET", "/drops/by-code/{code}", await c.get(f"/v1/drops/by-code/{drop['code']}"), seen)
    for params in (
        {"status": "upcoming", "kind": "kit"},
        {"status": "upcoming"},
        {"status": "upcoming", "kind": "x"},
    ):
        check(contract, "GET", "/drops", await c.get("/v1/drops", params=params), seen)

    async with tx(rig.engine) as conn:  # 21 more kit drops: a cursor
        for i in range(21):
            await insert_drop(conn, uuid.UUID(kit["id"]), start_in=timedelta(hours=1, minutes=i))
    page = await c.get("/v1/drops", params={"status": "upcoming", "kind": "kit"})
    cursor = page.json()["nextCursor"]
    wrong = await c.get("/v1/drops", params={"status": "upcoming", "kind": "product", "cursor": cursor})
    check(contract, "GET", "/drops", wrong, seen)
    assert wrong.status_code == 422

    async with tx(rig.engine) as conn:
        plain = await insert_product(conn)
    await _won(rig, uuid.UUID(kit["id"]), 0)
    await _won(rig, plain, 1000)
    winners = await c.get("/v1/winners")
    check(contract, "GET", "/winners", winners, seen)
    assert {w["kind"] for w in winners.json()["items"]} == {"KIT", "PRODUCT"}
    assert {w["entryFeeSantim"] for w in winners.json()["items"]} == {0, 1000}

    config = await c.get("/v1/config")
    check(contract, "GET", "/config", config, seen)
    assert config.json()["display"] == {"launchMode": False, "minPlayersToShow": 50}

    assert seen == {
        "POST /admin/products 201",
        "POST /admin/products 422",
        "POST /admin/products 422 VALIDATION",
        "GET /admin/products 200",
        "POST /admin/drops 201",
        "GET /drops/{dropId} 200",
        "GET /drops/by-code/{code} 200",
        "GET /drops 200",
        "GET /drops 422",
        "GET /drops 422 VALIDATION",
        "GET /winners 200",
        "GET /config 200",
    }
