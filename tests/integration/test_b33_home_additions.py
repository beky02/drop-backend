"""B33 (contract 0.13.41): the V3 Home's small additions through the real routes and database.

- Criterion 1: `GET /winners` rows carry `registeredCount` and `entryFeeSantim`; entry + the winner's bid
  fees (the ledger's own debits) = `winnerSpentSantim`; an anonymous page is still shared (B31).
- Criterion 2: a kit made through `POST /admin/products` shows `kind` and `items` on the detail, by-code and
  the `kind=kit` list, and `kind` on its winner row; `kind=product` leaves it out, no `kind` keeps it; old
  products read as PRODUCT with `[]`; a cursor is tied to its `kind`.
- Criterion 4: `DropSummary.maxSpendSantim` = `core.fees.max_spend`; on a drop with its own entry fee and
  ladder it is what a player who joins (through the API) and bids until NO_BIDS_LEFT has spent.

Drops that end close on the helpers' short deadlines (1 s resets), as in the other public-log suites.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.core.fees import DEFAULT_LADDER_SANTIM, max_spend
from app.core.money import Santim
from app.modules.lifecycle.interface import close_due
from app.shared.db import db_now_ms, snapshot, tx
from app.shared.shared_reads import SharedReadCache
from tests._api import ApiRig
from tests._bidders import Bidder, make_bidders, post_bid, start_drop
from tests._claims import SHORT
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import log_rig

pytestmark = pytest.mark.slow

IMG = "https://cdn.example.et/p/kit.webp"
GAME_ZONE = [
    {"qty": 2, "name": "55-inch TV"},
    {"qty": 2, "name": "PS5 console"},
    {"qty": 4, "name": "Controller"},
]
CODE = re.compile(r"^DR-[0-9A-HJKMNP-TV-Z]{5}$")


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _people(rig: ApiRig, drop: uuid.UUID | None, n: int, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, n, **kwargs)


async def _live(
    rig: ApiRig,
    product: uuid.UUID,
    *,
    entry: int = 0,
    ladder: tuple[int, ...] = DEFAULT_LADDER_SANTIM,
    short: bool = True,
) -> uuid.UUID:
    """A LIVE drop of `product` (as `tests._bidders.live_drop`, with the product given): 1 s resets and its
    first deadline 2 s ahead when `short`, else the default phases and 5 minutes."""
    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        kwargs: dict[str, Any] = {"phases": SHORT} if short else {}
        drop, _ = await insert_drop(
            conn,
            product,
            status="SCHEDULED",
            entry_fee_santim=entry,
            ladder=ladder,
            start_at=now - timedelta(minutes=1),
            **kwargs,
        )
        deadline = timedelta(seconds=2) if short else timedelta(minutes=5)
        await start_drop(conn, drop, deadline_in=deadline, started_ago=timedelta(minutes=1))
    return drop


async def _bid(rig: ApiRig, who: Bidder, drop: uuid.UUID, n: int) -> None:
    resp = await post_bid(rig.client, who, drop, n)
    assert resp.status_code == 201, resp.text


async def _close(rig: ApiRig, drop: uuid.UUID) -> None:
    for _ in range(100):
        if (await close_due(rig.engine, drop)).status == "AWARDED":
            return
        await asyncio.sleep(0.1)
    raise AssertionError("the drop didn't close")  # pragma: no cover


async def _winner_row(rig: ApiRig, drop: uuid.UUID) -> dict[str, Any]:
    resp = await rig.client.get("/v1/winners")
    assert resp.status_code == 200, resp.text
    (row,) = [i for i in resp.json()["items"] if i["dropId"] == str(drop)]
    return cast(dict[str, Any], row)


async def _kit_product(rig: ApiRig) -> dict[str, Any]:
    body = {
        "name": "Game zone kit",
        "condition": "NEW",
        "category": "GAMING",
        "kind": "KIT",
        "items": GAME_ZONE,
        "costSantim": 9_000_000,
        "referencePriceSantim": 12_000_000,
        "images": [IMG],
    }
    resp = await rig.client.post("/v1/admin/products", json=body, headers=rig.admin_headers())
    assert resp.status_code == 201, resp.text
    return cast(dict[str, Any], resp.json())


# ------------------------------------------------------------------ criterion 1: the winner receipt
async def test_winner_receipt_adds_up(rig: ApiRig) -> None:
    """ETB 7 entry + the winner's 3 bids: `entryFeeSantim` + the ledger's BID_DEBITs = `winnerSpentSantim`."""
    async with tx(rig.engine) as conn:
        product = await insert_product(conn)
    drop = await _live(rig, product, entry=700)
    winner, loser, idle = await _people(rig, drop, 3, entry_fee_santim=700)
    for n, who in ((1, winner), (1, loser), (2, winner), (2, loser), (3, winner)):
        await _bid(rig, who, drop, n)
    await _close(rig, drop)
    row = await _winner_row(rig, drop)
    async with snapshot(rig.engine) as conn:
        bid_fees = -int(
            (
                await conn.execute(
                    text(
                        "SELECT coalesce(sum(amount_santim), 0) FROM ledger_entries "
                        "WHERE user_id = :u AND type = 'BID_DEBIT'"
                    ),
                    {"u": winner.user_id},
                )
            ).scalar_one()
        )
    assert (row["entryFeeSantim"], row["winnerBidsUsed"], bid_fees) == (700, 3, 200 + 300 + 500)
    assert row["entryFeeSantim"] + bid_fees == row["winnerSpentSantim"] == 1700
    assert row["registeredCount"] == 3  # the idle player counts: a player is a registration
    assert row["kind"] == "PRODUCT"
    del idle


async def test_winner_registered_count_is_the_drops(rig: ApiRig) -> None:
    """`registeredCount` counts as `DropSummary.registeredCount`: ACTIVE registrations only (a refunded one
    isn't a player), batched over the page."""
    async with tx(rig.engine) as conn:
        product = await insert_product(conn)
    ended: list[uuid.UUID] = []
    for players, prefix in ((3, "First"), (2, "Second")):  # each made just before its bids (2 s deadlines)
        drop = await _live(rig, product)
        people = await _people(rig, drop, players, prefix=prefix)
        await _bid(rig, people[0], drop, 1)
        await _bid(rig, people[1], drop, 1)
        await _close(rig, drop)
        ended.append(drop)
        if prefix == "First":
            c = people[2]
    first, second = ended
    async with tx(rig.engine) as conn:  # an unpaid row turned REFUNDED (the 0003 guard lets a free one go)
        await conn.execute(
            text("UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u"),
            {"d": first, "u": c.user_id},
        )
    rows = (await rig.client.get("/v1/winners")).json()["items"]
    counts = {r["dropId"]: r["registeredCount"] for r in rows}
    assert counts == {str(first): 2, str(second): 2}
    for drop in (first, second):
        detail = (await rig.client.get(f"/v1/drops/{drop}")).json()
        assert detail["registeredCount"] == counts[str(drop)]
        assert all(r["entryFeeSantim"] == detail["entryFeeSantim"] == 0 for r in rows)


class _Clock:
    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t


def _clock_of(app: FastAPI, clock: _Clock) -> None:
    (cache,) = [m for m in app.user_middleware if cast(object, m.cls) is SharedReadCache]
    cache.kwargs["now"] = clock


@pytest.fixture
async def shared(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    """The API with this process's shared-read cache on, its clock the test's (never moved here)."""
    clock = _Clock()
    async with log_rig(
        clean_db,
        telebirr_keys,
        redis_url,
        public_read_cache_bytes=1 << 20,
        app_hook=lambda app: _clock_of(app, clock),
    ) as api:
        yield api


async def test_winners_page_is_still_shared(shared: ApiRig) -> None:
    """Criterion 1, B31: the new members are public, so an anonymous page is shared (and replayed) as before;
    with a token it isn't."""
    rig = shared
    async with tx(rig.engine) as conn:
        product = await insert_product(conn)
    drop = await _live(rig, product, entry=500)
    a, b = await _people(rig, drop, 2, entry_fee_santim=500)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    await _close(rig, drop)
    first = await rig.client.get("/v1/winners")
    again = await rig.client.get("/v1/winners")
    for resp, replay in ((first, False), (again, True)):
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "public, max-age=0, s-maxage=10"
        assert ("age" in resp.headers) is replay
    (row,) = again.json()["items"]
    assert (row["registeredCount"], row["entryFeeSantim"], row["winnerPhoneMask"]) == (2, 500, None)
    private = await rig.client.get("/v1/winners", headers={"Authorization": f"Bearer {a.token}"})
    assert private.headers["cache-control"] == "no-store" and private.json() == again.json()


# ------------------------------------------------------------------ criterion 2: kits
async def _published_kit_drop(rig: ApiRig, kit: dict[str, Any]) -> dict[str, Any]:
    created = await rig.client.post(
        "/v1/admin/drops", json=await rig.drop_body(uuid.UUID(kit["id"])), headers=rig.admin_headers()
    )
    assert created.status_code == 201, created.text
    await rig.publish(created.json()["id"])
    return cast(dict[str, Any], created.json())


async def test_kit_shows_everywhere(rig: ApiRig) -> None:
    kit = await _kit_product(rig)
    drop = await _published_kit_drop(rig, kit)
    detail = (await rig.client.get(f"/v1/drops/{drop['id']}")).json()
    assert CODE.fullmatch(detail["code"])
    by_code = (await rig.client.get(f"/v1/drops/by-code/{detail['code'].lower()}")).json()
    for body in (detail, by_code):
        product = body["product"]
        assert (product["kind"], product["items"], product["category"]) == ("KIT", GAME_ZONE, "GAMING")
        assert product["referencePriceSantim"] == 12_000_000
    listed = (await rig.client.get("/v1/drops", params={"status": "upcoming", "kind": "kit"})).json()
    (item,) = listed["items"]
    assert item["id"] == drop["id"] and listed["nextCursor"] is None
    assert (item["product"]["kind"], item["product"]["items"]) == ("KIT", GAME_ZONE)


async def test_kit_winner_row_says_kit(rig: ApiRig) -> None:
    kit = await _kit_product(rig)
    drop = await _live(rig, uuid.UUID(kit["id"]))
    a, b = await _people(rig, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    await _close(rig, drop)
    row = await _winner_row(rig, drop)
    assert (row["kind"], row["category"], row["productName"]) == ("KIT", "GAMING", "Game zone kit")
    assert "items" not in row  # `kind` only: the items are on the drop


async def test_kind_filter(rig: ApiRig) -> None:
    kit = await _kit_product(rig)
    kit_drop = await _published_kit_drop(rig, kit)
    phone = await rig.scheduled_drop()

    async def ids(**params: str) -> set[str]:
        resp = await rig.client.get("/v1/drops", params={"status": "upcoming", **params})
        assert resp.status_code == 200, resp.text
        return {i["id"] for i in resp.json()["items"]}

    assert await ids(kind="kit") == {kit_drop["id"]}
    assert await ids(kind="product") == {str(phone)}
    assert await ids() == {kit_drop["id"], str(phone)}  # All drops keeps its kits
    for bad in ("KIT", "bundle", ""):
        resp = await rig.client.get("/v1/drops", params={"status": "upcoming", "kind": bad})
        assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), bad


async def test_old_products_read_as_products(rig: ApiRig) -> None:
    """A product written without `kind` / `items` (every product before 0025) reads PRODUCT with `[]`."""
    drop = await rig.scheduled_drop()
    detail = (await rig.client.get(f"/v1/drops/{drop}")).json()
    assert (detail["product"]["kind"], detail["product"]["items"]) == ("PRODUCT", [])
    (item,) = (await rig.client.get("/v1/drops", params={"status": "upcoming"})).json()["items"]
    assert (item["product"]["kind"], item["product"]["items"]) == ("PRODUCT", [])


async def test_cursor_is_tied_to_its_kind(rig: ApiRig) -> None:
    async with tx(rig.engine) as conn:
        kit = await insert_product(conn, name="Barber kit", category="BARBER", kind="KIT", items=GAME_ZONE)
        phone = await insert_product(conn)
        for i in range(21):
            await insert_drop(conn, kit, start_in=timedelta(hours=1, minutes=i))
        await insert_drop(conn, phone, start_in=timedelta(hours=3))

    async def page(**params: str) -> httpx.Response:
        return await rig.client.get("/v1/drops", params={"status": "upcoming", **params})

    first = (await page(kind="kit")).json()
    assert len(first["items"]) == 20 and first["nextCursor"] is not None
    cursor = first["nextCursor"]
    for params in ({"kind": "product"}, {}):  # another kind, or none
        resp = await page(cursor=cursor, **params)
        assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), params
        assert resp.json()["errors"][0]["loc"] == ["query", "cursor"]
    second = (await page(kind="kit", cursor=cursor)).json()
    assert len(second["items"]) == 1 and second["nextCursor"] is None
    assert all(i["product"]["kind"] == "KIT" for i in first["items"] + second["items"])
    every = (await page()).json()  # 22 drops: a cursor without `kind`
    assert every["nextCursor"] is not None
    resp = await page(kind="kit", cursor=every["nextCursor"])
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    rest = (await page(cursor=every["nextCursor"])).json()  # pages on with no `kind`, as before B33
    assert len(rest["items"]) == 2 and rest["nextCursor"] is None


# ------------------------------------------------------------------ criterion 4: a drop's max spend
async def test_max_spend_on_lists_and_detail(rig: ApiRig) -> None:
    default = await rig.scheduled_drop()
    async with tx(rig.engine) as conn:
        product = await insert_product(conn)
        custom, _ = await insert_drop(conn, product, entry_fee_santim=700, ladder=(100, 150, 250))
    expected = {
        str(default): int(max_spend(Santim(1000), DEFAULT_LADDER_SANTIM)),
        str(custom): 700 + 100 + 150 + 250,
    }
    assert expected[str(default)] == 16_800  # GET /config defaultDrop's
    listed = (await rig.client.get("/v1/drops", params={"status": "upcoming"})).json()["items"]
    assert {i["id"]: i["maxSpendSantim"] for i in listed} == expected
    for drop, figure in expected.items():
        assert (await rig.client.get(f"/v1/drops/{drop}")).json()["maxSpendSantim"] == figure


async def test_max_spend_is_the_enforced_cap(rig: ApiRig) -> None:
    """Criterion 4: a drop with its own terms (entry ETB 7, ladder ETB 1 / 1.50 / 2.50). A player joins
    through the API and bids until the server answers NO_BIDS_LEFT: what they spent is the card's figure."""
    async with tx(rig.engine) as conn:
        product = await insert_product(conn)
    ladder = (100, 150, 250)
    drop = await _live(rig, product, entry=700, ladder=ladder, short=False)
    (player,) = await _people(rig, None, 1, balance_santim=5_000)
    (rival,) = await _people(rig, drop, 1, entry_fee_santim=700, prefix="Rival")
    joined = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=player.headers())
    assert joined.status_code == 201, joined.text
    for n in (1, 2, 3):
        await _bid(rig, player, drop, n)
        await _bid(rig, rival, drop, n)
    refused = await post_bid(rig.client, player, drop, 4)
    assert (refused.status_code, refused.json()["code"]) == (409, "NO_BIDS_LEFT"), refused.text
    mine = (await rig.client.get(f"/v1/drops/{drop}/me", headers=player.headers())).json()
    listed = (await rig.client.get("/v1/drops", params={"status": "live"})).json()["items"]
    (card,) = [i for i in listed if i["id"] == str(drop)]
    detail = (await rig.client.get(f"/v1/drops/{drop}")).json()
    assert mine["spentSantim"] == card["maxSpendSantim"] == detail["maxSpendSantim"] == 1200
    assert card["maxSpendSantim"] == int(max_spend(Santim(700), [Santim(f) for f in ladder]))
    balance = (await rig.client.get("/v1/wallet", headers=player.headers())).json()["balanceSantim"]
    assert 5_000 - balance == card["maxSpendSantim"]  # what left the wallet
