"""B19b: `DropResult`'s V2 fields and the bid log newest first, on drops that really ran (bids through the
API, closed by B07's closer, cancelled by two admins, postponed by the funding gate). Plan §2."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.hashchain import iso_ms
from app.core.limits import addis_date
from app.core.reports import addis_day_bounds
from app.modules.public_log.interface import PUBLISH_DELAY, publish_daily_roots
from app.shared.db import tx
from tests._api import ApiRig
from tests._bidders import live_drop, make_bidders, post_bid
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import cancelled_live_drop, log_rig, no_winner_drop, postponed_drop, ran_drop

pytestmark = pytest.mark.slow
MASK = re.compile(r"^\+251 [0-9]•• ••• •[0-9]{2}$")
WINNER_NONE = {"winningBid": None, "winnerBidsUsed": None, "winnerSpentSantim": None, "winnerPhoneMask": None}
SEQ_MAX = 2**63 - 1
# The winner's spend in the ledger: the entry fee's debit and each of their bids' debits (negative amounts)
_SPENT_IN_LEDGER = (
    "SELECT -coalesce(sum(amount_santim), 0) FROM ledger_entries WHERE user_id = :u AND ("
    "(type = 'ENTRY_FEE_DEBIT' AND ref_id = :d) OR "
    "(type = 'BID_DEBIT' AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d AND user_id = :u)))"
)
# Money review NIT 1: those debits, how many, and whether any ledger row reverses one
_DEBITS = (
    "WITH debit AS (SELECT id, type FROM ledger_entries WHERE user_id = :u AND ("
    "(type = 'ENTRY_FEE_DEBIT' AND ref_id = :d) OR "
    "(type = 'BID_DEBIT' AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d AND user_id = :u)))) "
    "SELECT count(*) FILTER (WHERE type = 'BID_DEBIT') AS bid_debits, "
    "(SELECT count(*) FROM ledger_entries r WHERE r.reverses_entry_id IN (SELECT id FROM debit)) AS reversed "
    "FROM debit"
)
_CANCELLED_AT = (
    "SELECT min(at) FROM audit_log WHERE entity = 'drop' AND entity_id = :d AND action = 'drop.cancelled'"
)


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _result(rig: ApiRig, drop: uuid.UUID, token: str | None = None) -> dict[str, Any]:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    resp = await rig.client.get(f"/v1/drops/{drop}/result", headers=headers)
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _bids(
    rig: ApiRig, drop: uuid.UUID, token: str | None = None, **params: Any
) -> list[dict[str, Any]]:
    """The page; `token` a player's for a LIVE drop (B21b: its bid log is its players')."""
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    resp = await rig.client.get(f"/v1/drops/{drop}/bids", params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    items: list[dict[str, Any]] = resp.json()["items"]
    return items


async def _scalar(rig: ApiRig, sql: str, **params: object) -> Any:
    async with rig.engine.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def _assert_spend(rig: ApiRig, body: dict[str, Any], winner_id: uuid.UUID, entry_fee: int) -> None:
    """`winnerSpentSantim` is exactly the entry fee + the ladder's first `winnerBidsUsed` fees, = the winner's
    ledger debits for the drop, one BID_DEBIT a bid, none of them reversed (money review NIT 1)."""
    drop = uuid.UUID(body["dropId"])
    ladder = await _scalar(rig, "SELECT fee_ladder_santim FROM drops WHERE id = :d", d=drop)
    used = body["winnerBidsUsed"]
    assert body["winnerSpentSantim"] == entry_fee + sum(int(f) for f in ladder[:used])
    assert body["winnerSpentSantim"] == await _scalar(rig, _SPENT_IN_LEDGER, u=winner_id, d=drop)
    async with rig.engine.connect() as conn:
        debits = (await conn.execute(text(_DEBITS), {"u": winner_id, "d": drop})).one()
    assert (debits.bid_debits, debits.reversed) == (used, 0)


def _winner_fields(body: dict[str, Any]) -> dict[str, Any]:
    return {k: body[k] for k in WINNER_NONE}


# ------------------------------------------------------------------ the result (criteria 4–9)
async def test_awarded_result_fields(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=3, bids=7, entry_fee_santim=1000, show_masked_phone=True)
    winner, loser = ran.bidders[(7 - 1) % 3], ran.bidders[1]  # round robin: bids 1, 4, 7 are bidder 0's
    body = await _result(rig, ran.drop_id)
    assert body["status"] == "AWARDED"

    detail = (await rig.client.get(f"/v1/drops/{ran.drop_id}")).json()
    assert (
        body["code"]
        == detail["code"]
        == await _scalar(rig, "SELECT code FROM drops WHERE id = :d", d=ran.drop_id)
    )
    assert body["endedAt"] == body["closedAt"] is not None

    accepted = await _scalar(
        rig, "SELECT accepted_at FROM bids WHERE drop_id = :d AND seq = 7", d=ran.drop_id
    )
    assert body["winningBid"] == {"seq": 7, "handle": winner.handle, "acceptedAt": iso_ms(accepted)}
    assert (
        body["winningBid"]["seq"] == body["totalBids"]
        and body["winningBid"]["handle"] == body["winnerHandle"]
    )
    (newest,) = await _bids(rig, ran.drop_id, order="desc", limit=1)
    assert {k: newest[k] for k in ("seq", "handle", "acceptedAt")} == body["winningBid"]

    assert body["bidderCount"] == 3
    assert body["winnerBidsUsed"] == 3
    await _assert_spend(rig, body, winner.user_id, entry_fee=1000)
    assert body["winnerPhoneMask"] is not None and MASK.match(body["winnerPhoneMask"])
    assert body["winnerPhoneMask"] == newest["phoneMask"]  # the same reading as the bid log's

    as_winner = await _result(rig, ran.drop_id, winner.token)
    assert as_winner["mine"] == {"won": True, "bidsUsed": 3, "spentSantim": body["winnerSpentSantim"]}
    as_loser = await _result(rig, ran.drop_id, loser.token)
    assert as_loser["mine"] is not None and as_loser["mine"]["won"] is False
    for seen in (as_winner, as_loser):  # the public fields don't depend on who reads
        assert {k: v for k, v in seen.items() if k != "mine"} == {
            k: v for k, v in body.items() if k != "mine"
        }


async def test_winner_spend_equals_ledger_without_entry_fee(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=5)  # free entry: bid fees only; bids 1, 3, 5 are bidder 0's
    winner = ran.bidders[0]
    body = await _result(rig, ran.drop_id)
    assert body["winnerBidsUsed"] == 3 and body["bidderCount"] == 2
    await _assert_spend(rig, body, winner.user_id, entry_fee=0)


async def test_winner_mask_follows_current_choice(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=3)  # nobody opted in
    winner = ran.bidders[0]
    assert (await _result(rig, ran.drop_id))["winnerPhoneMask"] is None
    msisdn = str(await _scalar(rig, "SELECT msisdn FROM users WHERE id = :u", u=winner.user_id))

    async def opt(show: bool) -> None:
        async with tx(rig.engine) as conn:
            await conn.execute(
                text("UPDATE users SET show_masked_phone = :s WHERE id = :u"),
                {"s": show, "u": winner.user_id},
            )

    await opt(True)
    resp = await rig.client.get(f"/v1/drops/{ran.drop_id}/result")
    mask = resp.json()["winnerPhoneMask"]
    assert mask is not None and MASK.match(mask) and mask.endswith(msisdn[-2:])
    assert msisdn not in resp.text and msisdn[4:] not in resp.text  # never the full number
    await opt(False)
    assert (await _result(rig, ran.drop_id))["winnerPhoneMask"] is None  # an opt-out hides it at once


async def test_winning_bid_keeps_the_hashed_handle(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=3)
    winner = ran.bidders[0]
    async with tx(rig.engine) as conn:
        await conn.execute(
            text("UPDATE users SET handle = :h WHERE id = :u"),
            {"h": f"Rn_{winner.handle[-6:]}", "u": winner.user_id},
        )
    body = await _result(rig, ran.drop_id)
    assert body["winningBid"]["handle"] == body["winnerHandle"] == winner.handle  # as hashed with the bid


async def test_no_winner_result_fields(rig: ApiRig) -> None:
    drop = await no_winner_drop(rig)
    body = await _result(rig, drop)
    assert body["status"] == "NO_WINNER"
    assert body["endedAt"] == body["closedAt"] is not None
    assert body["bidderCount"] == 0 and _winner_fields(body) == WINNER_NONE
    assert re.fullmatch(r"DR-[0-9A-HJKMNP-TV-Z]{5}", body["code"])


async def test_ended_at_is_the_daily_roots(rig: ApiRig) -> None:
    """Request 017: a closed drop's and a cancelled-after-start drop's `endedAt` are the daily root's
    `drops[].endedAt`, and that Addis day's root holds `finalHash`."""
    closed = await ran_drop(rig, bidders=2, bids=2)
    cancelled = await cancelled_live_drop(rig, bids=4)  # three bidders; bid 4 is bidder 0's again
    shut = await _result(rig, closed.drop_id)
    cxl = await _result(rig, cancelled.drop_id)

    assert cxl["status"] == "CANCELLED" and cxl["closedAt"] is None
    cancel_at = await _scalar(rig, _CANCELLED_AT, d=cancelled.drop_id)
    assert cxl["endedAt"] == iso_ms(cancel_at)
    assert cxl["bidderCount"] == 3 and _winner_fields(cxl) == WINNER_NONE

    ended = {shut["dropId"]: shut, cxl["dropId"]: cxl}
    days = {addis_date(datetime.fromisoformat(b["endedAt"])) for b in ended.values()}
    await publish_daily_roots(
        rig.engine, now=addis_day_bounds(max(days))[1] + PUBLISH_DELAY + timedelta(seconds=1)
    )
    rooted: dict[str, dict[str, Any]] = {}
    for day in days:
        resp = await rig.client.get(f"/v1/public/hash/daily/{day.isoformat()}")
        assert resp.status_code == 200, resp.text
        rooted |= {d["dropId"]: d for d in resp.json()["drops"]}
    for drop_id, body in ended.items():
        assert rooted[drop_id]["endedAt"] == body["endedAt"]
        assert rooted[drop_id]["finalHash"] == body["finalHash"] is not None


async def test_cancelled_before_start_ended_at_null(rig: ApiRig) -> None:
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn))
    await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, entry_fee_santim=1000)
    done = await rig.two_admins(drop, "cancel", reason="the supplier could not deliver")
    assert done["status"] == "CANCELLED"
    assert await _scalar(rig, _CANCELLED_AT, d=drop) is not None  # audited, yet it never started
    body = await _result(rig, drop)
    assert body["endedAt"] is None and body["finalHash"] is None and body["closedAt"] is None
    assert body["bidderCount"] == 0 and body["totalBids"] == 0 and _winner_fields(body) == WINNER_NONE


async def test_postponed_ended_at_null(rig: ApiRig) -> None:
    drop, _ = await postponed_drop(rig)
    body = await _result(rig, drop)
    assert body["status"] == "POSTPONED"
    assert body["endedAt"] is None and body["bidderCount"] == 0 and _winner_fields(body) == WINNER_NONE


# ------------------------------------------------------------------ the bid log newest first (criteria 1–3)
async def test_desc_newest_first_and_paged(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=7, show_masked_phone=True, finish=False)
    me = ran.bidders[0].token  # B21b: a LIVE drop's log is its players'
    oldest_first = await _bids(rig, ran.drop_id, me)
    assert oldest_first == await _bids(rig, ran.drop_id, me, order="asc")
    newest_first = list(reversed(oldest_first))
    assert await _bids(rig, ran.drop_id, me, order="desc") == newest_first  # same items, phoneMask included

    pages: list[dict[str, Any]] = []
    params: dict[str, Any] = {"order": "desc", "limit": 3}
    while True:
        page = await _bids(rig, ran.drop_id, me, **params)
        pages.extend(page)
        if len(page) < 3:
            break
        params["beforeSeq"] = page[-1]["seq"]
    assert pages == newest_first
    assert [len(p) for p in (pages[:3], pages[3:6], pages[6:])] == [3, 3, 1]

    # a LIVE drop: a new bid is the newest page's first; paging on from before it has no gap
    first_page = await _bids(rig, ran.drop_id, me, order="desc", limit=3)
    assert (await post_bid(rig.client, ran.bidders[1], ran.drop_id, 4)).status_code == 201  # bidder 1's 4th
    assert [b["seq"] for b in await _bids(rig, ran.drop_id, me, order="desc", limit=2)] == [8, 7]
    rest = await _bids(rig, ran.drop_id, me, order="desc", beforeSeq=first_page[-1]["seq"])
    assert [b["seq"] for b in rest] == [4, 3, 2, 1]


async def test_desc_before_seq_bounds(rig: ApiRig) -> None:
    """`beforeSeq` is exclusive: 1 is an empty page, past the newest is the newest page."""
    ran = await ran_drop(rig, bidders=2, bids=5, finish=False)
    me = ran.bidders[0].token
    every = [5, 4, 3, 2, 1]
    for before, expected in ((1, []), (2, [1]), (5, every[1:]), (6, every), (99, every), (SEQ_MAX, every)):
        got = [b["seq"] for b in await _bids(rig, ran.drop_id, me, order="desc", beforeSeq=before)]
        assert got == expected, before
    assert [b["seq"] for b in await _bids(rig, ran.drop_id, me, order="desc", beforeSeq=5, limit=2)] == [4, 3]


async def test_desc_on_a_drop_without_bids(rig: ApiRig) -> None:
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn))
    assert await _bids(rig, drop, order="desc") == []
    assert await _bids(rig, drop, order="desc", beforeSeq=1) == []


@pytest.mark.parametrize(
    ("query", "param"),
    [
        ("order=desc&afterSeq=0", "afterSeq"),  # even 0 (plan D2)
        ("order=desc&afterSeq=3", "afterSeq"),
        ("order=desc&afterSeq=3&beforeSeq=5", "afterSeq"),
        ("beforeSeq=3", "beforeSeq"),
        ("order=asc&beforeSeq=3", "beforeSeq"),
        ("afterSeq=1&beforeSeq=3", "beforeSeq"),
        ("order=up", "order"),
        ("order=DESC", "order"),
        ("order=desc&beforeSeq=0", "beforeSeq"),
        ("order=desc&beforeSeq=-1", "beforeSeq"),
        ("order=desc&beforeSeq=9223372036854775808", "beforeSeq"),
        ("order=desc&beforeSeq=abc", "beforeSeq"),
    ],
)
async def test_order_mixing_422(rig: ApiRig, query: str, param: str) -> None:
    drop = await live_drop(rig.engine)
    resp = await rig.client.get(f"/v1/drops/{drop}/bids?{query}")
    body = resp.json()
    assert (resp.status_code, body["code"]) == (422, "VALIDATION"), resp.text
    assert ["query", param] in [e["loc"] for e in body["errors"]], body


async def test_order_422_echoes_nothing(rig: ApiRig) -> None:
    """Security review NIT 3: no rejected value comes back in a 422."""
    drop = await live_drop(rig.engine)
    for query, sentinel in (
        ("order=zzSENTINEL", "zzSENTINEL"),
        ("order=desc&beforeSeq=987654321987654321987", "987654321987654321987"),
        ("order=desc&afterSeq=424242", "424242"),
        ("beforeSeq=737373", "737373"),
    ):
        resp = await rig.client.get(f"/v1/drops/{drop}/bids?{query}")
        assert resp.status_code == 422 and sentinel not in resp.text, resp.text
