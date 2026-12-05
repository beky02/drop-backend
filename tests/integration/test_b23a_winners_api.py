"""B23a: `GET /winners` on drops that really ran (bids through the API, closed by B07's closer).
FULFILLED and FORFEITED, catalogue sizes, ties and a broken award are set as the superuser with the guards
off (no flow makes them in a test yet); the code under test only reads. Plan §2."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.public_log import repo, service
from app.shared.db import db_now_ms, snapshot, tx
from tests._api import ApiRig
from tests._bidders import live_drop, post_bid, register
from tests._claims import Awarded, awarded_drop, superuser_sql
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import cancelled_live_drop, log_rig, no_winner_drop, ran_drop

pytestmark = pytest.mark.slow
MASK = re.compile(r"^\+251 [0-9]•• ••• •[0-9]{2}$")
FIELDS = {
    "dropId",
    "code",
    "productName",
    "image",
    "imageSmall",
    "imageMedium",
    "referencePriceSantim",
    "category",
    "winnerHandle",
    "winnerPhoneMask",
    "winnerBidsUsed",
    "winnerSpentSantim",
    "closedAt",
    "deliveryPhotoUrl",
    "deliveryStatus",  # B23c (0.13.30): request 022, the owner's B
    "kind",  # B33 (0.13.41): a kit's win says so
    "registeredCount",  # B33: the drop's players
    "entryFeeSantim",  # B33: the winner's paid entry
}
# The winner's spend in the ledger: the entry fee's debit and each of their bids' debits (as B19b's test)
_SPENT_IN_LEDGER = (
    "SELECT CAST(-coalesce(sum(amount_santim), 0) AS bigint) FROM ledger_entries WHERE user_id = :u AND ("
    "(type = 'ENTRY_FEE_DEBIT' AND ref_id = :d) OR "
    "(type = 'BID_DEBIT' AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d AND user_id = :u)))"
)
_ENTRY_IN_LEDGER = (
    "SELECT CAST(-coalesce(sum(amount_santim), 0) AS bigint) FROM ledger_entries WHERE user_id = :u "
    "AND type = 'ENTRY_FEE_DEBIT' AND ref_id = :d"
)
_ORDER = (
    "SELECT d.id FROM drops d WHERE d.status IN ('AWARDED', 'FULFILLED', 'FORFEITED') "
    "ORDER BY d.closed_at DESC, d.id DESC"
)


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _winners(rig: ApiRig, headers: dict[str, str] | None = None, **params: str) -> dict[str, Any]:
    resp = await rig.client.get("/v1/winners", params=params, headers=headers or {})
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    assert set(body) == {"items", "nextCursor"}
    for item in body["items"]:
        assert set(item) == FIELDS
    return body


def _ids(body: dict[str, Any]) -> list[str]:
    return [item["dropId"] for item in body["items"]]


async def _scalar(rig: ApiRig, sql: str, **params: object) -> Any:
    async with rig.engine.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def _many(rig: ApiRig, n: int, **kwargs: Any) -> list[Awarded]:
    return list(await asyncio.gather(*(awarded_drop(rig, prefix=f"W{i}", **kwargs) for i in range(n))))


async def _set_status(clean_db: DbUrls, drop: uuid.UUID, status: str) -> None:
    await superuser_sql(
        clean_db.admin, "UPDATE drops SET status = :s WHERE id = :d", {"s": status, "d": drop}
    )


async def _set_product(clean_db: DbUrls, drop: uuid.UUID, **cols: object) -> None:
    sets = ", ".join(f"{name} = :{name}" for name in cols)  # names from this file only
    await superuser_sql(
        clean_db.admin,
        f"UPDATE products SET {sets} WHERE id = (SELECT product_id FROM drops WHERE id = :d)",
        {**cols, "d": drop},
    )


async def _assert_figures(rig: ApiRig, item: dict[str, Any], winner: uuid.UUID) -> None:
    """The item's money figures are JSON integers (money review MINOR 1: `1300.0` would pass `==`), equal to
    the drop's result and to the winner's ledger debits for the drop."""
    for key in ("winnerBidsUsed", "winnerSpentSantim", "entryFeeSantim", "registeredCount"):  # B33
        assert type(item[key]) is int, (key, item[key])
    assert item["referencePriceSantim"] is None or type(item["referencePriceSantim"]) is int
    result = (await rig.client.get(f"/v1/drops/{item['dropId']}/result")).json()
    assert (item["winnerBidsUsed"], item["winnerSpentSantim"]) == (
        result["winnerBidsUsed"],
        result["winnerSpentSantim"],
    )
    spent = await _scalar(rig, _SPENT_IN_LEDGER, u=winner, d=uuid.UUID(item["dropId"]))
    assert type(spent) is int and item["winnerSpentSantim"] == spent
    # B33 (money review NIT 4): the receipt's split, entry and bids, each the ledger's for this drop
    entry = await _scalar(rig, _ENTRY_IN_LEDGER, u=winner, d=uuid.UUID(item["dropId"]))
    assert (
        item["entryFeeSantim"] == entry
        and item["winnerSpentSantim"] - item["entryFeeSantim"] == spent - entry
    )


async def _opt(rig: ApiRig, user: uuid.UUID, show: bool) -> None:
    async with tx(rig.engine) as conn:
        await conn.execute(
            text("UPDATE users SET show_masked_phone = :s WHERE id = :u"), {"s": show, "u": user}
        )


# ------------------------------------------------------------------ who is listed, in what order (1, 2)
async def test_lists_won_drops_only(rig: ApiRig, clean_db: DbUrls) -> None:
    awarded, fulfilled, forfeited = await _many(rig, 3)
    await _set_status(clean_db, fulfilled.drop_id, "FULFILLED")
    await _set_status(clean_db, forfeited.drop_id, "FORFEITED")
    await no_winner_drop(rig)
    await cancelled_live_drop(rig, bids=2)
    await live_drop(rig.engine)
    body = await _winners(rig)
    listed = set(_ids(body))
    assert listed == {str(a.drop_id) for a in (awarded, fulfilled, forfeited)}
    assert _ids(body) == [str(i) for i in await _all(rig, _ORDER)]
    assert body["nextCursor"] is None
    winners = {str(a.drop_id): a.winner for a in (awarded, fulfilled, forfeited)}
    for item in body["items"]:
        assert item["deliveryPhotoUrl"] is None  # forfeited ones never have one; none yet (B23c)
        await _assert_figures(rig, item, winners[item["dropId"]].user_id)  # money review NIT 2


async def _all(rig: ApiRig, sql: str, **params: object) -> list[Any]:
    async with rig.engine.connect() as conn:
        return list((await conn.execute(text(sql), params)).scalars())


async def test_newest_first_and_pages(rig: ApiRig, clean_db: DbUrls) -> None:
    drops = await _many(rig, 5)
    a, b = drops[0].drop_id, drops[1].drop_id
    await superuser_sql(  # a tie on closed_at: the order falls back to the id, descending
        clean_db.admin,
        "UPDATE drops SET closed_at = (SELECT closed_at FROM drops WHERE id = :a) WHERE id = :b",
        {"a": a, "b": b},
    )
    expected = [str(i) for i in await _all(rig, _ORDER)]
    assert len(expected) == 5

    whole = await _winners(rig)
    assert _ids(whole) == expected and whole["nextCursor"] is None
    closed = [item["closedAt"] for item in whole["items"]]
    assert closed == sorted(closed, reverse=True)

    seen: list[str] = []
    after = None
    pages = 0
    while True:  # pages of 2 through the service, each cursor also good over HTTP
        async with snapshot(rig.engine) as conn:
            page = await service.winners(conn, after=after, limit=2)
        seen += _ids(page)
        pages += 1
        if page["nextCursor"] is None:
            break
        over_http = await _winners(rig, cursor=page["nextCursor"])
        assert _ids(over_http) == expected[len(seen) :]
        after = service.decode_winners_cursor(page["nextCursor"])
    assert seen == expected and pages == 3


async def test_broken_awards_are_left_out(rig: ApiRig, clean_db: DbUrls) -> None:
    """Plan D5, money review NITs 5 and 6: a broken award (only with the guards off; the invariants report
    each) is left out of the public list, never a 500, a mixed row or the nulls the schema forbids: a winner
    without a registration, a winning bid of another user, a won drop without `closed_at`."""
    good, no_reg, wrong_winner, no_close = await _many(rig, 4)
    await superuser_sql(
        clean_db.admin,
        "DELETE FROM registrations WHERE drop_id = :d AND user_id = :u",
        {"d": no_reg.drop_id, "u": no_reg.winner.user_id},
    )
    await superuser_sql(  # the loser has a registration: without the bid's check, their spend would show
        clean_db.admin,
        "UPDATE awards SET winner_user_id = :u WHERE drop_id = :d",
        {"u": wrong_winner.losers[0].user_id, "d": wrong_winner.drop_id},
    )
    await superuser_sql(
        clean_db.admin, "UPDATE drops SET closed_at = NULL WHERE id = :d", {"d": no_close.drop_id}
    )
    assert _ids(await _winners(rig)) == [str(good.drop_id)]


async def test_a_winner_registered_elsewhere_is_listed_once(rig: ApiRig) -> None:
    """Money review NIT 3: the winner's registration in another drop (another spend) is never joined in."""
    won = await awarded_drop(rig)
    other = await live_drop(rig.engine, entry_fee_santim=700)
    async with tx(rig.engine) as conn:
        await register(conn, other, won.winner.user_id, 700, await db_now_ms(conn))
    resp = await post_bid(rig.client, won.winner, other, 1)
    assert resp.status_code == 201, resp.text
    (item,) = (await _winners(rig))["items"]
    assert item["dropId"] == str(won.drop_id)
    await _assert_figures(rig, item, won.winner.user_id)
    elsewhere = await _scalar(rig, _SPENT_IN_LEDGER, u=won.winner.user_id, d=other)
    assert elsewhere > 700 and item["winnerSpentSantim"] != elsewhere


# ------------------------------------------------------------------ what an item says (4, 5, 6, 8)
async def test_item_fields_match_result_product_and_ledger(rig: ApiRig, clean_db: DbUrls) -> None:
    ran = await ran_drop(rig, bidders=3, bids=7, entry_fee_santim=1000, show_masked_phone=True)
    winner = ran.bidders[(7 - 1) % 3]  # round robin: bids 1, 4, 7 are bidder 0's
    small, medium = "https://cdn.drop.example/p/w-160.webp", "https://cdn.drop.example/p/w-720.webp"
    await _set_product(clean_db, ran.drop_id, image_small=small, image_medium=medium, category="TV")

    (item,) = (await _winners(rig))["items"]
    result = (await rig.client.get(f"/v1/drops/{ran.drop_id}/result")).json()
    detail = (await rig.client.get(f"/v1/drops/{ran.drop_id}")).json()
    product = detail["product"]

    assert item["dropId"] == result["dropId"] == str(ran.drop_id)
    for key in ("code", "winnerHandle", "winnerBidsUsed", "winnerSpentSantim", "winnerPhoneMask", "closedAt"):
        assert item[key] == result[key], key
    assert item["winnerHandle"] == result["winningBid"]["handle"] == winner.handle
    assert item["productName"] == product["name"]
    assert item["image"] == product["image"]
    assert (
        (item["imageSmall"], item["imageMedium"])
        == (small, medium)
        == (product["imageSmall"], product["imageMedium"])
    )
    assert item["referencePriceSantim"] == product["referencePriceSantim"]
    assert item["category"] == product["category"] == "TV"
    # B33: the receipt's player count and entry fee are the drop's; the kind is its product's
    assert (
        (item["registeredCount"], item["entryFeeSantim"], item["kind"])
        == (
            detail["registeredCount"],
            detail["entryFeeSantim"],
            product["kind"],
        )
        == (3, 1000, "PRODUCT")
    )

    assert item["winnerBidsUsed"] == 3
    ladder = await _scalar(rig, "SELECT fee_ladder_santim FROM drops WHERE id = :d", d=ran.drop_id)
    assert item["winnerSpentSantim"] == 1000 + sum(int(f) for f in ladder[:3])
    await _assert_figures(rig, item, winner.user_id)
    assert item["winnerPhoneMask"] is not None and MASK.match(item["winnerPhoneMask"])
    assert item["deliveryPhotoUrl"] is None


async def test_missing_sizes_are_null(rig: ApiRig) -> None:
    """Plan D7: a product without sizes sends null for both (the 0.13.0 shape), where `Product` leaves them
    out."""
    won = await awarded_drop(rig)
    (item,) = (await _winners(rig))["items"]
    assert item["dropId"] == str(won.drop_id)
    assert item["imageSmall"] is None and item["imageMedium"] is None
    product = (await rig.client.get(f"/v1/drops/{won.drop_id}")).json()["product"]
    assert "imageSmall" not in product and "imageMedium" not in product


async def test_mask_follows_current_opt_in(rig: ApiRig) -> None:
    won = await awarded_drop(rig)  # nobody opted in
    assert (await _winners(rig))["items"][0]["winnerPhoneMask"] is None
    msisdn = str(await _scalar(rig, "SELECT msisdn FROM users WHERE id = :u", u=won.winner.user_id))

    await _opt(rig, won.winner.user_id, True)
    resp = await rig.client.get("/v1/winners")
    mask = resp.json()["items"][0]["winnerPhoneMask"]
    assert mask is not None and MASK.match(mask) and mask.endswith(msisdn[-2:])
    assert msisdn not in resp.text and msisdn[4:] not in resp.text  # never the full number
    await _opt(rig, won.winner.user_id, False)
    assert (await _winners(rig))["items"][0]["winnerPhoneMask"] is None  # an opt-out hides it at once


async def test_no_delivery_photo_yet(rig: ApiRig, clean_db: DbUrls) -> None:
    """The ID-check photo (`awards.proof`) is never published; the publishable one is B23f's (B23c stores it:
    `test_b23c_photo_consent.py`)."""
    won = await awarded_drop(rig)
    proof = "https://media.drop.example/proof/id-check.jpg"
    await superuser_sql(
        clean_db.admin,
        "UPDATE awards SET proof = jsonb_build_object('photoUrl', CAST(:p AS text)) WHERE drop_id = :d",
        {"p": proof, "d": won.drop_id},
    )
    await _set_status(clean_db, won.drop_id, "FULFILLED")
    resp = await rig.client.get("/v1/winners")
    assert resp.json()["items"][0]["deliveryPhotoUrl"] is None
    assert proof not in resp.text and "proof" not in resp.text


# ------------------------------------------------------------------ q (7)
async def test_q_name_and_code(rig: ApiRig, clean_db: DbUrls) -> None:
    galaxy, tv, fridge = await _many(rig, 3)
    await _set_product(clean_db, galaxy.drop_id, name="Galaxy A17")
    await _set_product(clean_db, tv.drop_id, name="Smart TV 100% OLED")
    await _set_product(clean_db, fridge.drop_id, name="Fridge_X")
    code = str(await _scalar(rig, "SELECT code FROM drops WHERE id = :d", d=tv.drop_id))

    async def found(q: str) -> list[str]:
        body = await _winners(rig, q=q)
        assert body["nextCursor"] is None
        return _ids(body)

    assert await found("galaxy") == [str(galaxy.drop_id)]
    assert await found("  GALAXY a1  ") == [str(galaxy.drop_id)]
    assert await found("100%") == [str(tv.drop_id)]
    assert await found("%") == [str(tv.drop_id)]  # literal: only the name with a %
    assert await found("_") == [str(fridge.drop_id)]  # literal: only the name with an _
    assert await found("\\") == []
    assert await found(code) == [str(tv.drop_id)]
    assert await found(code.lower()) == [str(tv.drop_id)]
    assert await found(code[3:]) == [str(tv.drop_id)]  # without the DR- prefix
    assert await found(code[3:6]) == []  # part of a code is not a code
    assert await found("no such thing") == []


async def test_q_never_matches_a_phone(rig: ApiRig, clean_db: DbUrls) -> None:
    """O23: no search by phone (nor by anything else about the winner), even for one who opted in."""
    won = await awarded_drop(rig, show_masked_phone=True)
    await _set_product(clean_db, won.drop_id, name="Blender")  # no digits a phone could share
    msisdn = str(await _scalar(rig, "SELECT msisdn FROM users WHERE id = :u", u=won.winner.user_id))
    (item,) = (await _winners(rig))["items"]
    assert item["winnerPhoneMask"] is not None
    for q in (
        msisdn,
        msisdn[1:],
        "0" + msisdn[4:],
        msisdn[4:],
        msisdn[-4:],
        msisdn[-2:],
        item["winnerPhoneMask"],
        won.winner.handle,
        str(won.winner.user_id),
    ):
        assert _ids(await _winners(rig, q=q)) == [], q
    assert _ids(await _winners(rig, q="blend")) == [str(won.drop_id)]


# ------------------------------------------------------------------ the request (3, 9, 10)
async def test_authorization_ignored(rig: ApiRig) -> None:
    won = await awarded_drop(rig)
    plain = await _winners(rig)
    assert _ids(plain) == [str(won.drop_id)]
    assert await _winners(rig, {"Authorization": "Bearer not-a-token"}) == plain
    assert await _winners(rig, {"Authorization": f"Bearer {won.winner.token}"}) == plain


@pytest.mark.parametrize(
    "params",
    [
        {"cursor": "garbage"},
        {"cursor": "A" * 201},
        {"q": ""},
        {"q": "   "},
        {"q": "a\x00b"},
        {"q": "a\x1fb"},
        {"q": "x" * 61},
    ],
)
async def test_bad_params_422(rig: ApiRig, params: dict[str, str]) -> None:
    resp = await rig.client.get("/v1/winners", params=params)
    body = resp.json()
    assert (resp.status_code, body["code"]) == (422, "VALIDATION"), resp.text
    assert [e["loc"] for e in body["errors"]] == [["query", next(iter(params))]]


async def test_winners_are_capped(rig: ApiRig) -> None:
    """A per-process cap of its own, the public log's size (security review MINOR 2): over it, 503 at once,
    holding no connection; a full winners cap never 503s the bid log, nor a full log cap the winners.

    The bid log read is a SCHEDULED drop's, public at any time. A LIVE drop's is for its players since B21b
    (401 without a token): this test read one anonymously and broke on main at `d9f4161` (B21d, from the
    owner's `make verify`)."""
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn))
    app = getattr(rig.client, "_transport").app  # noqa: B009 - the in-process app behind the test client
    assert (await rig.client.get("/v1/winners")).status_code == 200  # the first read makes the cap
    cap, log_cap = app.state.winners_in_flight, app.state.public_log_in_flight
    assert cap is not log_cap
    for full, other in ((cap, f"/v1/drops/{drop}/bids"), (log_cap, "/v1/winners")):
        async with AsyncExitStack() as held:
            for _ in range(rig.settings.public_log_max_in_flight):
                await held.enter_async_context(full.slot())
            busy = await rig.client.get("/v1/winners" if full is cap else f"/v1/drops/{drop}/bids")
            assert (busy.status_code, busy.json()["code"], busy.headers["retry-after"]) == (
                503,
                "INTERNAL",
                "1",
            )
            assert (await rig.client.get(other)).status_code == 200
    assert (await rig.client.get("/v1/winners")).status_code == 200
    assert cap.in_flight == 0 and log_cap.in_flight == 0


async def test_a_slow_read_is_503(rig: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Security review MINOR 2: past the read's statement time limit, 503 + `Retry-After: 1` (nothing was
    changed), never a 500; the pooled connection keeps its own setting afterwards."""
    await awarded_drop(rig)
    monkeypatch.setattr(service, "WINNERS_STATEMENT_TIMEOUT_MS", 1)
    real = repo.winners

    async def slow(conn: Any, **kwargs: Any) -> Any:
        await conn.execute(text("SELECT pg_sleep(0.2)"))
        return await real(conn, **kwargs)

    monkeypatch.setattr(repo, "winners", slow)
    busy = await rig.client.get("/v1/winners")
    assert (busy.status_code, busy.json()["code"], busy.headers["retry-after"]) == (503, "INTERNAL", "1")
    monkeypatch.undo()
    async with rig.engine.connect() as conn:
        assert (await conn.execute(text("SHOW statement_timeout"))).scalar_one() == "0"
    assert len((await _winners(rig))["items"]) == 1
