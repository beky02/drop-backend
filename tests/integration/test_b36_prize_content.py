"""B36 (contract 0.13.45) through the real routes and database: the prize content made by
`POST /admin/products` round-trips to `GET /drops/{id}`, by code, the list cards (the kit items' new members)
and the admin catalogue; the 422s name their field before anything is stored; the new pictures obey the host
list; `specs` keep the admin's order (a product made before 0028 keeps jsonb's); the audit row has counts
only;
`joinedLastHour` counts the ACTIVE joins of the hour up to the read's database clock, at the window's edges,
on the shared answer with B31's headers and no joiner's data.

The window's edges are tested on `detail_counts` with a fixed `now` (no clock read decides them); the route
test puts its joins 10 minutes and 2 hours before the database's clock, far from the edge.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any, cast

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.registrations.interface import detail_counts
from app.shared.db import db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import make_bidders, register
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import log_rig

pytestmark = pytest.mark.slow

CDN = "https://cdn.example.et/p"
TV_SPECS = {
    "Brand": "LG",
    "Screen": "55 inch",
    "Smart system": "webOS",
    "Ports": "3 HDMI, 2 USB",
    "In the box": "Remote, stand",
}
FACTS = [
    {"value": '55"', "label": "Screen"},
    {"value": "4K", "label": "HDR picture"},
    {"value": "Smart", "label": "webOS, Wi-Fi"},
    {"value": "3 HDMI", "label": "+ 2 USB"},
]
HIGHLIGHTS = [
    {"title": "4K picture", "line": "Four times the detail of Full HD, with HDR for brighter colours."},
    {"title": "Smart TV", "line": "Apps and streaming built in."},
]
TV: dict[str, Any] = {
    "name": 'LG 55" 4K Smart TV',
    "specs": TV_SPECS,
    "condition": "NEW",
    "category": "TV",
    "costSantim": 7_000_000,
    "referencePriceSantim": 8_500_000,
    "images": [f"{CDN}/tv.webp", f"{CDN}/tv-2.webp"],
    "imageSmall": f"{CDN}/tv-160.webp",
    "imagesSmall": [f"{CDN}/tv-160.webp", f"{CDN}/tv-2-160.webp"],
    "description": "A 55 inch 4K smart TV.\nSealed box, one year warranty.",
    "keyFacts": FACTS,
    "highlights": HIGHLIGHTS,
}
GAME_ZONE = [
    {"qty": 2, "name": '43" Smart TV', "note": "Wall mount included", "valueSantim": 7_600_000},
    {"qty": 2, "name": "PlayStation 5", "note": "Disc edition, 1 TB", "valueSantim": 13_600_000},
    {"qty": 4, "name": "DualSense controller", "valueSantim": 1_800_000, "imageSmall": f"{CDN}/pad.webp"},
]
IDEAS = [
    "Open a game zone with 2 playing stations.",
    "Charge per hour or per match.",
    "Everything arrives together, in one delivery.",
]
KIT: dict[str, Any] = {
    "name": "Game zone kit",
    "condition": "NEW",
    "category": "GAMING",
    "kind": "KIT",
    "items": GAME_ZONE,
    "costSantim": 18_000_000,
    "referencePriceSantim": 23_000_000,
    "images": [f"{CDN}/kit.webp"],
    "description": "Everything to open a game zone.",
    "keyFacts": [
        {"value": "8", "label": "items in one prize"},
        {"value": "ETB 230k", "label": "total value"},
    ],
    "businessIdeas": IDEAS,
}
NULL_ITEM = {"note": None, "valueSantim": None, "imageSmall": None}
CONTENT = ("imagesSmall", "description", "keyFacts", "highlights", "businessIdeas")


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _create(rig: ApiRig, body: dict[str, Any]) -> dict[str, Any]:
    resp = await rig.client.post("/v1/admin/products", json=body, headers=rig.admin_headers())
    assert resp.status_code == 201, resp.text
    return cast(dict[str, Any], resp.json())


async def _drop_of(rig: ApiRig, product: dict[str, Any]) -> dict[str, Any]:
    """A drop made and published through the admin routes; its create answer (a DRAFT's `DropDetail`)."""
    created = await rig.client.post(
        "/v1/admin/drops", json=await rig.drop_body(uuid.UUID(product["id"])), headers=rig.admin_headers()
    )
    assert created.status_code == 201, created.text
    await rig.publish(created.json()["id"])
    return cast(dict[str, Any], created.json())


def _items(body: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items as served: every B36 member sent, null when absent."""
    return [{**NULL_ITEM, **i} for i in body]


# ------------------------------------------------------------------ round trips
async def test_product_content_round_trips(rig: ApiRig) -> None:
    made = await _create(rig, TV)
    assert {k: made[k] for k in CONTENT} == {
        "imagesSmall": TV["imagesSmall"],
        "description": TV["description"],
        "keyFacts": FACTS,
        "highlights": HIGHLIGHTS,
        "businessIdeas": [],
    }
    assert list(made["specs"]) == list(TV_SPECS)  # scope 10: the admin's order, not jsonb's
    draft = await _drop_of(rig, made)
    assert draft["joinedLastHour"] == 0  # the admin's answer: a DRAFT
    detail = (await rig.client.get(f"/v1/drops/{draft['id']}")).json()
    by_code = (await rig.client.get(f"/v1/drops/by-code/{detail['code']}")).json()
    for body in (draft, detail, by_code):
        product = body["product"]
        assert {k: product[k] for k in CONTENT} == {k: made[k] for k in CONTENT}
        assert list(product["specs"]) == list(TV_SPECS) and product["specs"] == TV_SPECS
        assert product["items"] == []
    assert detail["joinedLastHour"] == 0
    (listed,) = (await rig.client.get("/v1/drops", params={"status": "upcoming"})).json()["items"]
    assert not set(CONTENT) & set(listed["product"])  # the cards carry none of it (027: `Product` only)
    catalogue = (await rig.client.get("/v1/admin/products", headers=rig.admin_headers())).json()
    assert catalogue == [{**made, "dropCount": 1}]


async def test_kit_content_round_trips(rig: ApiRig) -> None:
    made = await _create(rig, KIT)
    served = _items(GAME_ZONE)
    assert made["items"] == served
    assert (made["businessIdeas"], made["highlights"], made["imagesSmall"]) == (IDEAS, [], [])
    draft = await _drop_of(rig, made)
    detail = (await rig.client.get(f"/v1/drops/{draft['id']}")).json()
    product = detail["product"]
    assert product["items"] == served
    assert sum(i["valueSantim"] for i in product["items"]) == product["referencePriceSantim"]  # "Total value"
    assert (product["businessIdeas"], product["keyFacts"]) == (IDEAS, KIT["keyFacts"])
    assert product["specs"] == {}
    for params in ({"status": "upcoming"}, {"status": "upcoming", "kind": "kit"}):
        (card,) = (await rig.client.get("/v1/drops", params=params)).json()["items"]
        assert card["product"]["items"] == served  # the list cards' `KitItem`s carry them too


async def test_a_product_made_before_0028_reads_empty_in_jsonb_order(rig: ApiRig) -> None:
    """A product without B36's columns set (as 0027 made it): null / [] everywhere, its items' members null,
    `specs` in jsonb's order (sorted by length, then bytes), as 0.13.44 served it."""
    specs = {"Brand": "LG", "Screen": "55 inch", "Smart system": "webOS", "Ports": "3 HDMI"}
    async with tx(rig.engine) as conn:
        plain = await insert_product(conn, specs=specs)
        kit = await insert_product(
            conn, category="GAMING", kind="KIT", items=[{"qty": 1, "name": "TV"}, {"qty": 2, "name": "Pad"}]
        )
        plain_drop, _ = await insert_drop(conn, plain)
        kit_drop, _ = await insert_drop(conn, kit)
    detail = (await rig.client.get(f"/v1/drops/{plain_drop}")).json()["product"]
    assert {k: detail[k] for k in CONTENT} == {
        "imagesSmall": [],
        "description": None,
        "keyFacts": [],
        "highlights": [],
        "businessIdeas": [],
    }
    assert list(detail["specs"]) == ["Brand", "Ports", "Screen", "Smart system"]  # jsonb's, unchanged
    kit_detail = (await rig.client.get(f"/v1/drops/{kit_drop}")).json()["product"]
    assert kit_detail["items"] == [
        {"qty": 1, "name": "TV", **NULL_ITEM},
        {"qty": 2, "name": "Pad", **NULL_ITEM},
    ]


# ------------------------------------------------------------------ the 422s and the hosts
@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({**KIT, "referencePriceSantim": 22_000_000}, ["body", "items"]),
        ({**KIT, "items": [*GAME_ZONE[:2], {"qty": 4, "name": "Pad"}]}, ["body", "items"]),
        ({**KIT, "highlights": HIGHLIGHTS}, ["body", "highlights"]),
        ({**TV, "businessIdeas": IDEAS}, ["body", "businessIdeas"]),
        ({**TV, "imagesSmall": TV["imagesSmall"][:1]}, ["body", "imagesSmall"]),
        ({**TV, "imagesSmall": TV["imagesSmall"][::-1]}, ["body", "imagesSmall"]),
        ({k: v for k, v in TV.items() if k != "imageSmall"}, ["body", "imagesSmall"]),  # MINOR 3
        ({**TV, "description": "a\nb\nc\nd\ne"}, ["body", "description"]),
        ({**TV, "keyFacts": [*FACTS, FACTS[0]]}, ["body", "keyFacts"]),
        ({**TV, "keyFacts": [{"value": "Call 0911234567", "label": "x"}]}, ["body", "keyFacts", 0, "value"]),
    ],
)
async def test_rules_answer_422_naming_the_field(rig: ApiRig, body: dict[str, Any], loc: list[Any]) -> None:
    resp = await rig.client.post("/v1/admin/products", json=body, headers=rig.admin_headers())
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    assert [e["loc"] for e in resp.json()["errors"]] == [loc]
    async with snapshot(rig.engine) as conn:
        assert (await conn.execute(text("SELECT count(*) FROM products"))).scalar_one() == 0


@pytest.fixture
async def allowlisted(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    rig, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, product_image_hosts="cdn.example.et"
    )
    try:
        yield rig
    finally:
        await stop_api(rig, lifespan)


async def test_new_images_obey_the_host_list(allowlisted: ApiRig) -> None:
    rig = allowlisted
    body = {
        **KIT,
        "items": [*GAME_ZONE[:2], {**GAME_ZONE[2], "imageSmall": "https://elsewhere.example/pad.webp"}],
        "imageSmall": "https://elsewhere.example/kit-160.webp",
        "imagesSmall": ["https://elsewhere.example/kit-160.webp"],
    }
    resp = await rig.client.post("/v1/admin/products", json=body, headers=rig.admin_headers())
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert [(e["loc"], e["type"]) for e in resp.json()["errors"]] == [
        (["body", "imageSmall"], "product.image_host"),
        (["body", "imagesSmall", 0], "product.image_host"),
        (["body", "items", 2, "imageSmall"], "product.image_host"),
    ]
    assert (
        await rig.client.post("/v1/admin/products", json=KIT, headers=rig.admin_headers())
    ).status_code == 201


# ------------------------------------------------------------------ the audit row and a retry
async def test_audit_counts_only_and_a_retry_replays(rig: ApiRig) -> None:
    key = uuid.uuid4()
    first = await rig.client.post("/v1/admin/products", json=KIT, headers=rig.admin_headers("OPS", key))
    again = await rig.client.post("/v1/admin/products", json=KIT, headers=rig.admin_headers("OPS", key))
    assert (first.status_code, again.status_code, again.json()) == (201, 201, first.json())
    async with snapshot(rig.engine) as conn:
        (data,) = (await conn.execute(text("SELECT data FROM audit_log"))).scalars().all()
    data = json.loads(data) if isinstance(data, str) else data
    assert {
        k: data[k] for k in ("keyFactCount", "highlightCount", "businessIdeaCount", "valuedItemCount")
    } == {
        "keyFactCount": 2,
        "highlightCount": 0,
        "businessIdeaCount": 3,
        "valuedItemCount": 3,
    }
    assert data["smallImageCount"] == 0
    flat = json.dumps(data)
    for text_seen in ("game zone", "Disc edition", "Charge per hour", "total value", "PlayStation"):
        assert text_seen.lower() not in flat.lower()  # no text, ever


async def test_replays_keep_the_specs_order(rig: ApiRig) -> None:
    """Contract-keeper MINOR 2: a key's stored answer is jsonb, which keeps no key order; a replay of
    `POST /admin/products` and of `POST /admin/drops` serves `specs` as the first answer did."""
    key, drop_key = uuid.uuid4(), uuid.uuid4()
    first = await rig.client.post("/v1/admin/products", json=TV, headers=rig.admin_headers("OPS", key))
    again = await rig.client.post("/v1/admin/products", json=TV, headers=rig.admin_headers("OPS", key))
    assert (first.status_code, again.status_code) == (201, 201)
    assert list(again.json()["specs"]) == list(first.json()["specs"]) == list(TV_SPECS)
    assert again.json() == first.json()
    body = await rig.drop_body(uuid.UUID(first.json()["id"]))
    made = await rig.client.post("/v1/admin/drops", json=body, headers=rig.admin_headers("OPS", drop_key))
    replayed = await rig.client.post("/v1/admin/drops", json=body, headers=rig.admin_headers("OPS", drop_key))
    assert (made.status_code, replayed.status_code) == (201, 201)
    assert (
        list(replayed.json()["product"]["specs"]) == list(made.json()["product"]["specs"]) == list(TV_SPECS)
    )
    assert replayed.json() == made.json() and replayed.json()["joinedLastHour"] == 0


# ------------------------------------------------------------------ joinedLastHour
async def test_joined_last_hour_window_edges(rig: ApiRig) -> None:
    """`(now - 60 min, now]`, ACTIVE only, this drop only: a fixed `now` a day back (rows sit around it)."""
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), entry_fee_santim=0)
        other, _ = await insert_drop(conn, await insert_product(conn), entry_fee_santim=0)
        now = await db_now_ms(conn) - timedelta(days=1)
    people = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 7)
    ms = timedelta(milliseconds=1)
    at = {
        "the edge, out": now - timedelta(minutes=60),
        "just in": now - timedelta(minutes=60) + ms,
        "middle": now - timedelta(minutes=30),
        "now": now,
        "after now": now + ms,
        "refunded": now - timedelta(minutes=10),
    }
    async with tx(rig.engine) as conn:
        for person, when in zip(people, at.values(), strict=False):
            await register(conn, drop, person.user_id, 0, when)
        await register(conn, other, people[6].user_id, 0, now)  # another drop's
        await conn.execute(
            text("UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u"),
            {"d": drop, "u": people[5].user_id},
        )
    async with snapshot(rig.engine) as conn:  # (registeredCount, joinedLastHour): 5 ACTIVE (one refunded)
        assert await detail_counts(conn, drop, now) == (5, 3)  # just in, middle, now
        assert await detail_counts(conn, other, now) == (1, 1)
        # now and after now; middle sits on that window's lower edge, so it is out
        assert await detail_counts(conn, drop, now + timedelta(minutes=30)) == (5, 2)
        assert await detail_counts(conn, drop, now - timedelta(hours=2)) == (5, 0)


async def test_joined_last_hour_on_the_shared_answer(rig: ApiRig) -> None:
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), entry_fee_santim=0)
        clock = await db_now_ms(conn)
    people = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 3, show_masked_phone=True)
    async with tx(rig.engine) as conn:
        await register(conn, drop, people[0].user_id, 0, clock - timedelta(minutes=10))
        await register(conn, drop, people[1].user_id, 0, clock - timedelta(minutes=10))
        await register(conn, drop, people[2].user_id, 0, clock - timedelta(hours=2))
    resp = await rig.client.get(f"/v1/drops/{drop}")
    assert resp.headers["cache-control"] == "public, max-age=0, s-maxage=5"  # B31: shared, token-less
    body = resp.json()
    assert (body["joinedLastHour"], body["registeredCount"]) == (2, 3)
    flat = json.dumps(body)
    for person in people:  # a bare count: no joiner's handle or phone, even one who shows a masked phone
        assert person.handle not in flat and str(person.user_id) not in flat
    assert "phoneMask" not in flat and "joiners" not in flat
