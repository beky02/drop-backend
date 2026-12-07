"""B33 (contract 0.13.41): the V3 Home's small additions through the real routes and database.

- Criterion 1: `GET /winners` rows carry `registeredCount` and `entryFeeSantim`; entry + the winner's bid
  fees (the ledger's own debits) = `winnerSpentSantim`; an anonymous page is still shared (B31).
- Criterion 2: a kit made through `POST /admin/products` shows `kind` and `items` on the detail, by-code and
  the `kind=kit` list, and `kind` on its winner row; `kind=product` leaves it out, no `kind` keeps it; old
  products read as PRODUCT with `[]`; a cursor is tied to its `kind`.
- Criterion 4: `DropSummary.maxSpendSantim` = `core.fees.max_spend`; on a drop with its own entry fee and
  ladder it is what a player who joins (through the API) and bids until NO_BIDS_LEFT has spent.

Drops that end are the helpers' (`awarded_drop`, `ran_drop`: their deadlines are listed in
`tests/meta/timed_in_verify.py`), as in the other public-log suites: this file adds no clock read or deadline.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.core.fees import DEFAULT_LADDER_SANTIM, max_spend, validate_ladder_santim
from app.core.limits import addis_day_key
from app.core.money import Santim
from app.shared.db import db_now_ms, snapshot, tx
from app.shared.shared_reads import SharedReadCache
from tests._api import ApiRig
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._claims import awarded_drop
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import log_rig, ran_drop

pytestmark = pytest.mark.slow

IMG = "https://cdn.example.et/p/kit.webp"
GAME_ZONE = [
    {"qty": 2, "name": "55-inch TV"},
    {"qty": 2, "name": "PS5 console"},
    {"qty": 4, "name": "Controller"},
]
# B36 (0.13.45): every `KitItem` is served with its note, value and picture, null when absent
SERVED_ZONE = [{**i, "note": None, "valueSantim": None, "imageSmall": None} for i in GAME_ZONE]
CODE = re.compile(r"^DR-[0-9A-HJKMNP-TV-Z]{5}$")


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _people(rig: ApiRig, drop: uuid.UUID | None, n: int, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, n, **kwargs)


async def _bid(rig: ApiRig, who: Bidder, drop: uuid.UUID, n: int) -> None:
    resp = await post_bid(rig.client, who, drop, n)
    assert resp.status_code == 201, resp.text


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
_ENTRY_DEBITS = (
    "SELECT coalesce(sum(amount_santim), 0) FROM ledger_entries WHERE user_id = :u "
    "AND type = 'ENTRY_FEE_DEBIT' AND ref_id = :d"
)
_BID_DEBITS = (
    "SELECT coalesce(sum(amount_santim), 0) FROM ledger_entries WHERE user_id = :u AND type = 'BID_DEBIT' "
    "AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d AND user_id = :u)"
)


async def test_winner_receipt_adds_up(rig: ApiRig) -> None:
    """ETB 7 entry, 3 players, 7 bids round robin (the winner's are bids 1, 4 and 7): `entryFeeSantim` + the
    ledger's BID_DEBITs = `winnerSpentSantim`."""
    ran = await ran_drop(rig, bidders=3, bids=7, entry_fee_santim=700)
    winner = ran.bidders[(7 - 1) % 3]
    row = await _winner_row(rig, ran.drop_id)
    async with snapshot(rig.engine) as conn:  # this drop's debits only (money review NIT 3)
        params = {"u": winner.user_id, "d": ran.drop_id}
        entry_fee = -int((await conn.execute(text(_ENTRY_DEBITS), params)).scalar_one())
        bid_fees = -int((await conn.execute(text(_BID_DEBITS), params)).scalar_one())
    assert row["winnerHandle"] == winner.handle
    assert (row["entryFeeSantim"], entry_fee) == (700, 700)  # the ledger's own entry debit
    assert (row["winnerBidsUsed"], bid_fees) == (3, 200 + 300 + 500)
    assert row["entryFeeSantim"] + bid_fees == row["winnerSpentSantim"] == 1700
    assert (row["registeredCount"], row["kind"]) == (3, "PRODUCT")


async def test_winner_registered_count_is_the_drops(rig: ApiRig) -> None:
    """`registeredCount` counts as `DropSummary.registeredCount`: ACTIVE registrations only (a refunded one
    isn't a player), batched over the page."""
    first = await awarded_drop(rig, losers=2, prefix="First")
    second = await awarded_drop(rig, losers=1, prefix="Second")
    async with tx(rig.engine) as conn:  # an unpaid row turned REFUNDED (the 0003 guard lets a free one go)
        await conn.execute(
            text("UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u"),
            {"d": first.drop_id, "u": first.losers[0].user_id},
        )
    rows = {r["dropId"]: r for r in (await rig.client.get("/v1/winners")).json()["items"]}
    assert {d: r["registeredCount"] for d, r in rows.items()} == {
        str(first.drop_id): 2,
        str(second.drop_id): 2,
    }
    for drop in (first.drop_id, second.drop_id):  # each drop's own row against its own detail (money NIT 5)
        detail = (await rig.client.get(f"/v1/drops/{drop}")).json()
        assert rows[str(drop)]["registeredCount"] == detail["registeredCount"]
        assert rows[str(drop)]["entryFeeSantim"] == detail["entryFeeSantim"]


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
    won = await awarded_drop(rig, entry_fee_santim=500)
    first = await rig.client.get("/v1/winners")
    again = await rig.client.get("/v1/winners")
    for resp, replay in ((first, False), (again, True)):
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "public, max-age=0, s-maxage=10"
        assert ("age" in resp.headers) is replay
    (row,) = again.json()["items"]
    assert (row["registeredCount"], row["entryFeeSantim"], row["winnerPhoneMask"]) == (2, 500, None)
    private = await rig.client.get("/v1/winners", headers={"Authorization": f"Bearer {won.winner.token}"})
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
        assert (product["kind"], product["items"], product["category"]) == ("KIT", SERVED_ZONE, "GAMING")
        assert product["referencePriceSantim"] == 12_000_000
    listed = (await rig.client.get("/v1/drops", params={"status": "upcoming", "kind": "kit"})).json()
    (item,) = listed["items"]
    assert item["id"] == drop["id"] and listed["nextCursor"] is None
    assert (item["product"]["kind"], item["product"]["items"]) == ("KIT", SERVED_ZONE)


async def test_kit_winner_row_says_kit(rig: ApiRig) -> None:
    kit = await _kit_product(rig)
    won = await awarded_drop(rig, product_id=uuid.UUID(kit["id"]))
    row = await _winner_row(rig, won.drop_id)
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
        custom, _ = await insert_drop(conn, product, entry_fee_santim=700, ladder=(200, 300, 500))
    expected = {
        str(default): int(max_spend(Santim(1000), DEFAULT_LADDER_SANTIM)),
        str(custom): 700 + 200 + 300 + 500,
    }
    assert expected[str(default)] == 16_800  # GET /config defaultDrop's
    listed = (await rig.client.get("/v1/drops", params={"status": "upcoming"})).json()["items"]
    assert {i["id"]: i["maxSpendSantim"] for i in listed} == expected
    for drop, figure in expected.items():
        assert (await rig.client.get(f"/v1/drops/{drop}")).json()["maxSpendSantim"] == figure


async def test_max_spend_is_the_enforced_cap(rig: ApiRig) -> None:
    """Criterion 4: a drop with its own terms (entry ETB 7, ladder ETB 2 / 3 / 5: terms admin create takes,
    money review NIT 1). A player joins through the API and bids until the server answers NO_BIDS_LEFT: what
    they spent is the card's figure, and what the limits counted (NIT 2)."""
    ladder = (200, 300, 500)
    assert validate_ladder_santim([Santim(f) for f in ladder], Santim(700)) == "OK"
    drop = await live_drop(rig.engine, entry_fee_santim=700, ladder=ladder)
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
    assert mine["spentSantim"] == card["maxSpendSantim"] == detail["maxSpendSantim"] == 1700
    assert card["maxSpendSantim"] == int(max_spend(Santim(700), [Santim(f) for f in ladder]))
    balance = (await rig.client.get("/v1/wallet", headers=player.headers())).json()["balanceSantim"]
    assert 5_000 - balance == card["maxSpendSantim"]  # what left the wallet
    async with snapshot(rig.engine) as conn:  # what the limits counted today (Addis day)
        counted = (
            await conn.execute(
                text("SELECT spent_santim FROM spend_counters WHERE user_id = :u AND period = :p"),
                {"u": player.user_id, "p": addis_day_key(await db_now_ms(conn))},
            )
        ).scalar_one()
    assert int(counted) == card["maxSpendSantim"]
