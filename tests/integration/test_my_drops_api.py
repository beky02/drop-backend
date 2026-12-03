"""B22b: `GET /me/drops` (plan §5 criteria 1–11): the two tabs and their order, the pages and the cursor, each
row as `MyDropRow` (request 021's `product.image`), `mine`, `leaderHandle`, `outcome`, the caller's rows only,
and a session without consent.

Drops reach their states the way production moves them where that is cheap (the engine's close, an admin's
pause and cancel, the funding gate, bids and claims through the API); only the paging data is written by the
superuser with the triggers off. No test waits on a clock of its own (B13a): times are hours apart, and the
awards come from `tests/_claims.py::awarded_drop` (listed in `tests/meta/timed_in_verify.py`).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.modules.claims.interface import forfeit_expired
from app.modules.lifecycle.interface import (
    CommandContext,
    apply_command,
    close_due,
    lock,
    write_command_audit,
)
from app.modules.users.my_drops import After, encode_cursor
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._bidders import Bidder, live_drop, make_bidders, post_bid, register
from tests._claims import (
    as_phone_account,
    awarded_drop,
    claim,
    claims_rig,
    deadline_passed,
    superuser_sql,
)
from tests._db import DbUrls
from tests._drops import IMAGE, insert_drop, insert_product, legacy_gate_postpone
from tests._keys import KeySet
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow

URL = "/v1/me/drops"
LADDER = DEFAULT_LADDER_SANTIM
FEE = 1000  # an entry fee (ETB 10)
SMALL = "https://cdn.drop.example/p/galaxy-a17-160.webp"
AT = datetime(2026, 12, 1, 17, 0, 12, 345000, tzinfo=UTC)
CONTACT = "+251933445566"  # the claim's own number, not the account's


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


# ---------------------------------------------------------------- helpers
async def _people(rig: ApiRig, n: int, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, n, **kwargs)


async def _join(rig: ApiRig, drop: uuid.UUID, *who: Bidder, fee: int = 0) -> None:
    """Registered (and the entry fee paid) as the join does it."""
    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        for bidder in who:
            await register(conn, drop, bidder.user_id, fee, now)


async def _scheduled(
    rig: ApiRig, *who: Bidder, start_in: timedelta, fee: int = 0, min_registrations: int = 2, **product: Any
) -> uuid.UUID:
    async with tx(rig.engine) as conn:
        made = await insert_product(conn, **product)
        drop, _ = await insert_drop(
            conn, made, start_in=start_in, entry_fee_santim=fee, min_registrations=min_registrations
        )
    await _join(rig, drop, *who, fee=fee)
    return drop


async def _live(
    rig: ApiRig, *who: Bidder, started_ago: timedelta, deadline_in: timedelta, fee: int = 0
) -> uuid.UUID:
    drop = await live_drop(rig.engine, entry_fee_santim=fee, started_ago=started_ago, deadline_in=deadline_in)
    await _join(rig, drop, *who, fee=fee)
    return drop


async def _command(rig: ApiRig, drop: uuid.UUID, command: str) -> None:
    """An approved admin pause or cancel, as the approval route applies it (refunds and audit row
    included)."""
    async with tx(rig.engine) as conn:
        locked = await lock(conn, drop)
        ctx = CommandContext(uuid7(), uuid7(), uuid7(), "supplier failed", "test")
        result = await apply_command(conn, command, locked, await db_now_ms(conn), ctx)
        await write_command_audit(conn, drop, ctx, result)


async def _no_winner(rig: ApiRig, *who: Bidder, ended_ago: timedelta) -> uuid.UUID:
    """A drop the clock ended `ended_ago` with no bid (the engine's close)."""
    drop = await _live(rig, *who, started_ago=ended_ago + timedelta(hours=1), deadline_in=-ended_ago)
    assert (await close_due(rig.engine, drop)).status == "NO_WINNER"
    return drop


async def _postponed(rig: ApiRig, *who: Bidder, fee: int = FEE) -> uuid.UUID:
    """An old drop the funding gate postponed (too few players 10 minutes before the start: POSTPONED, entries
    refunded). The gate is gone (B25a); `legacy_gate_postpone` writes what it wrote."""
    drop = await _scheduled(rig, *who, start_in=timedelta(minutes=10), fee=fee, min_registrations=5)
    async with tx(rig.engine) as conn:
        await legacy_gate_postpone(conn, drop)
    return drop


async def _get(rig: ApiRig, who: Bidder | None, contract: dict[str, Any], **query: Any) -> httpx.Response:
    headers = {} if who is None else {"Authorization": f"Bearer {who.token}"}
    resp = await rig.client.get(URL, params=query, headers=headers)
    check(contract, "GET", "/me/drops", resp, set())
    return resp


async def _page(rig: ApiRig, who: Bidder, contract: dict[str, Any], tab: str, **query: Any) -> dict[str, Any]:
    resp = await _get(rig, who, contract, tab=tab, **query)
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _ids(body: dict[str, Any]) -> list[str]:
    return [row["dropId"] for row in body["items"]]


def _by_id(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["dropId"]: row for row in body["items"]}


# ---------------------------------------------------------------- the tabs and their order (criteria 1, 2)
async def test_active_lists_running_first_then_soonest_start(rig: ApiRig, contract: dict[str, Any]) -> None:
    me, other = await _people(rig, 2)
    late = await _scheduled(rig, me, start_in=timedelta(hours=3))
    soon = await _scheduled(rig, me, start_in=timedelta(hours=1))
    live = await _live(rig, me, started_ago=timedelta(minutes=10), deadline_in=timedelta(minutes=5))
    paused = await _live(rig, me, started_ago=timedelta(minutes=20), deadline_in=timedelta(minutes=5))
    await _command(rig, paused, "pause")
    overdue = await _live(rig, me, started_ago=timedelta(minutes=30), deadline_in=timedelta(minutes=-1))
    ended = await _no_winner(rig, me, ended_ago=timedelta(hours=1))
    await _scheduled(rig, other, start_in=timedelta(minutes=30))  # someone else's

    body = await _page(rig, me, contract, "active")
    assert _ids(body) == [str(d) for d in (overdue, paused, live, soon, late)]
    assert body["nextCursor"] is None
    rows = _by_id(body)
    assert [rows[str(d)]["status"] for d in (overdue, paused, live, soon)] == [
        "LIVE",
        "PAUSED",
        "LIVE",
        "SCHEDULED",
    ]
    assert all(row["outcome"] is None for row in body["items"])
    assert str(ended) in _ids(await _page(rig, me, contract, "finished"))


async def test_a_live_drop_past_its_deadline_stays_active(rig: ApiRig, contract: dict[str, Any]) -> None:
    [me] = await _people(rig, 1)
    drop = await _live(rig, me, started_ago=timedelta(minutes=30), deadline_in=timedelta(minutes=-1))
    [row] = (await _page(rig, me, contract, "active"))["items"]
    assert row["dropId"] == str(drop) and row["status"] == "LIVE" and row["outcome"] is None
    assert (await _page(rig, me, contract, "finished"))["items"] == []


async def test_finished_lists_newest_end_first(rig: ApiRig, contract: dict[str, Any]) -> None:
    me, other = await _people(rig, 2)
    oldest = await _no_winner(rig, me, ended_ago=timedelta(hours=2))
    older = await _no_winner(rig, me, ended_ago=timedelta(hours=1))
    postponed = await _postponed(rig, me)  # ended at its funding check, now
    cancelled = await _scheduled(rig, me, start_in=timedelta(hours=1))
    await _command(rig, cancelled, "cancel")  # ended at its cancel, after the check
    await _scheduled(rig, me, start_in=timedelta(hours=1))  # still active
    await _no_winner(rig, other, ended_ago=timedelta(minutes=30))  # someone else's

    body = await _page(rig, me, contract, "finished")
    assert _ids(body) == [str(d) for d in (cancelled, postponed, older, oldest)]
    assert [row["status"] for row in body["items"]] == ["CANCELLED", "POSTPONED", "NO_WINNER", "NO_WINNER"]
    assert body["nextCursor"] is None


# ---------------------------------------------------------------- pages and the cursor (criteria 3, 4)
async def test_pages_of_20_in_both_tabs(rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]) -> None:
    [me] = await _people(rig, 1)
    upcoming = [await _scheduled(rig, me, start_in=timedelta(hours=i + 1)) for i in range(25)]
    past = [await _scheduled(rig, me, start_in=timedelta(hours=-(i + 1))) for i in range(21)]
    await superuser_sql(  # data: 21 drops that ended at their start, newest first in `past`
        clean_db.admin,
        "UPDATE drops SET status = 'NO_WINNER', started_at = start_at, deadline_at = start_at, "
        "closed_at = start_at WHERE id = ANY(:ids)",
        {"ids": past},
    )

    first = await _page(rig, me, contract, "active")
    assert _ids(first) == [str(d) for d in upcoming[:20]] and first["nextCursor"] is not None
    second = await _page(rig, me, contract, "active", cursor=first["nextCursor"])
    assert _ids(second) == [str(d) for d in upcoming[20:]] and second["nextCursor"] is None

    done = await _page(rig, me, contract, "finished")
    assert _ids(done) == [str(d) for d in past[:20]] and done["nextCursor"] is not None
    rest = await _page(rig, me, contract, "finished", cursor=done["nextCursor"])
    assert _ids(rest) == [str(past[20])] and rest["nextCursor"] is None

    for tab, cursor in (("finished", first["nextCursor"]), ("active", done["nextCursor"])):
        wrong = await _get(rig, me, contract, tab=tab, cursor=cursor)  # a cursor from the other tab
        assert wrong.status_code == 422 and wrong.json()["code"] == "VALIDATION", wrong.text


async def test_ties_page_by_drop_id(rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]) -> None:
    """25 drops with one start time (Active, after a LIVE one: page 2's cursor is rank 1 with a rank-0 row
    before it) and 25 with one end time (Finished): the id breaks the tie, and the two pages split each set
    exactly, nothing missed or repeated (security NIT-5, contract MINOR 3)."""
    [me] = await _people(rig, 1)
    live = await _live(rig, me, started_ago=timedelta(minutes=1), deadline_in=timedelta(minutes=5))
    upcoming = [await _scheduled(rig, me, start_in=timedelta(hours=1)) for _ in range(25)]
    ended = [await _scheduled(rig, me, start_in=timedelta(hours=-1)) for _ in range(25)]
    await superuser_sql(  # data: one start (and end) time for each set
        clean_db.admin,
        "UPDATE drops SET start_at = (SELECT min(start_at) FROM drops WHERE id = ANY(:a)) WHERE id = ANY(:a)",
        {"a": upcoming},
    )
    await superuser_sql(
        clean_db.admin,
        "UPDATE drops SET status = 'NO_WINNER', "
        "start_at = (SELECT min(start_at) FROM drops WHERE id = ANY(:e)), "
        "started_at = (SELECT min(start_at) FROM drops WHERE id = ANY(:e)), "
        "deadline_at = (SELECT min(start_at) FROM drops WHERE id = ANY(:e)), "
        "closed_at = (SELECT min(start_at) FROM drops WHERE id = ANY(:e)) WHERE id = ANY(:e)",
        {"e": ended},
    )
    cases: list[tuple[str, list[uuid.UUID], bool, list[str]]] = [
        ("active", upcoming, False, [str(live)]),
        ("finished", ended, True, []),
    ]
    for tab, drops, newest_first, before in cases:
        first = await _page(rig, me, contract, tab)
        second = await _page(rig, me, contract, tab, cursor=first["nextCursor"])
        assert second["nextCursor"] is None
        want = before + sorted((str(d) for d in drops), key=uuid.UUID, reverse=newest_first)
        assert _ids(first) + _ids(second) == want and len(_ids(first)) == 20


@pytest.mark.parametrize(
    "query",
    [
        {},  # no tab
        {"tab": "all"},
        {"tab": "Active"},
        {"tab": "active", "cursor": "not a cursor"},
        {"tab": "active", "cursor": "A" * 201},  # over the contract's maxLength
        {"tab": "active", "cursor": encode_cursor("finished", After(0, AT, uuid.UUID(int=1)))},  # other tab
    ],
)
async def test_bad_tab_and_cursor_are_422(
    rig: ApiRig, contract: dict[str, Any], query: dict[str, Any]
) -> None:
    [me] = await _people(rig, 1)
    resp = await _get(rig, me, contract, **query)
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION", resp.text


# ---------------------------------------------------------------- a row (criteria 5–8)
async def test_the_image_and_its_small_size(rig: ApiRig, contract: dict[str, Any]) -> None:
    [me] = await _people(rig, 1)
    sized = await _scheduled(rig, me, start_in=timedelta(hours=1), image_small=SMALL, category="TV")
    plain = await _scheduled(rig, me, start_in=timedelta(hours=2), name="Fridge", cost_santim=1_000_000)
    rows = _by_id(await _page(rig, me, contract, "active"))
    assert rows[str(sized)]["product"] == {
        "name": "Galaxy A17",
        "image": IMAGE,
        "imageSmall": SMALL,
        "category": "TV",
        "referencePriceSantim": 3_300_000 + 660_000,
    }
    assert rows[str(plain)]["product"] == {  # request 021: no thumbnail → the main photo
        "name": "Fridge",
        "image": IMAGE,
        "imageSmall": None,
        "category": "PHONE",
        "referencePriceSantim": 1_200_000,
    }


async def test_mine_while_running(rig: ApiRig, contract: dict[str, Any]) -> None:
    me, rival = await _people(rig, 2)
    live = await _live(
        rig, me, rival, started_ago=timedelta(minutes=1), deadline_in=timedelta(minutes=5), fee=FEE
    )
    upcoming = await _scheduled(rig, me, start_in=timedelta(hours=1), fee=FEE)
    for who in (me, rival):
        resp = await post_bid(rig.client, who, live, 1)
        assert resp.status_code == 201, resp.text

    mine = _by_id(await _page(rig, me, contract, "active"))
    assert mine[str(live)]["mine"] == {
        "bidsUsed": 1,
        "maxBids": len(LADDER),
        "spentSantim": FEE + LADDER[0],
        "maxSpendSantim": FEE + sum(LADDER),
        "isLeader": False,
        "nextFeeSantim": LADDER[1],
    }
    assert mine[str(live)]["leaderHandle"] == rival.handle
    assert mine[str(live)]["startAt"] and mine[str(live)]["deadlineAt"] is not None
    assert mine[str(upcoming)]["mine"] == {
        "bidsUsed": 0,
        "maxBids": len(LADDER),
        "spentSantim": FEE,
        "maxSpendSantim": FEE + sum(LADDER),
        "isLeader": False,
        "nextFeeSantim": LADDER[0],
    }
    assert mine[str(upcoming)]["leaderHandle"] is None and mine[str(upcoming)]["deadlineAt"] is None
    theirs = _by_id(await _page(rig, rival, contract, "active"))
    assert list(theirs) == [str(live)]
    assert theirs[str(live)]["mine"]["isLeader"] is True and theirs[str(live)]["leaderHandle"] == rival.handle


async def _ledger_refund(rig: ApiRig, who: Bidder, drop: uuid.UUID) -> int:
    """What the ledger gave `who` back for `drop`: its entry fee refund and its bids' cancel refunds."""
    async with rig.engine.connect() as conn:
        refunded = (
            await conn.execute(
                text(
                    "SELECT coalesce(sum(amount_santim), 0) FROM ledger_entries WHERE user_id = :u AND ("
                    "(type = 'ENTRY_FEE_REFUND' AND ref_id = :d) OR (type = 'DROP_CANCEL_REFUND' "
                    "AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d AND user_id = :u)))"
                ),
                {"u": who.user_id, "d": drop},
            )
        ).scalar_one()
    return int(refunded)


async def test_a_cancelled_drop_shows_its_refund(rig: ApiRig, contract: dict[str, Any]) -> None:
    """Plan D4: a refunded row keeps its figures, and `refundedSantim` is what the ledger gave back, per user
    and drop, as `DropResult.refundedSantim` says (ledger-money MINOR 1): paid and free entries, a cancel with
    bids and the old funding gate's postpone."""
    me, rival = await _people(rig, 2)
    cancelled = {}
    for fee in (FEE, 0):
        drop = await _live(
            rig, me, rival, started_ago=timedelta(minutes=1), deadline_in=timedelta(minutes=5), fee=fee
        )
        for who, number in ((me, 1), (rival, 1), (me, 2)):
            resp = await post_bid(rig.client, who, drop, number)
            assert resp.status_code == 201, resp.text
        await _command(rig, drop, "cancel")
        cancelled[fee] = drop
    postponed = {fee: await _postponed(rig, me, rival, fee=fee) for fee in (FEE, 0)}
    expected = {
        (me.user_id, cancelled[FEE]): FEE + LADDER[0] + LADDER[1],
        (rival.user_id, cancelled[FEE]): FEE + LADDER[0],
        (me.user_id, cancelled[0]): LADDER[0] + LADDER[1],
        (rival.user_id, cancelled[0]): LADDER[0],
        (me.user_id, postponed[FEE]): FEE,
        (rival.user_id, postponed[FEE]): FEE,
        (me.user_id, postponed[0]): 0,
        (rival.user_id, postponed[0]): 0,
    }

    for who in (me, rival):
        rows = _by_id(await _page(rig, who, contract, "finished"))
        assert len(rows) == 4
        for drop in (*cancelled.values(), *postponed.values()):
            refund = expected[(who.user_id, drop)]
            row = rows[str(drop)]
            assert row["outcome"] == {"won": False, "refundedSantim": refund, "claimStatus": None}
            assert row["mine"]["spentSantim"] == refund  # everything paid came back: the gross figure kept
            assert row["mine"]["nextFeeSantim"] is None and row["leaderHandle"] is None
            assert await _ledger_refund(rig, who, drop) == refund
            result = await rig.client.get(f"/v1/drops/{drop}/result", headers=who.headers())
            assert result.status_code == 200 and result.json()["refundedSantim"] == refund, result.text

    row = _by_id(await _page(rig, me, contract, "finished"))[str(cancelled[FEE])]
    assert row["status"] == "CANCELLED"
    assert row["mine"] == {  # the figures as they were (plan D4)
        "bidsUsed": 2,
        "maxBids": len(LADDER),
        "spentSantim": FEE + LADDER[0] + LADDER[1],
        "maxSpendSantim": FEE + sum(LADDER),
        "isLeader": False,  # nobody leads a cancelled drop, the last bidder neither
        "nextFeeSantim": None,
    }
    assert (
        _by_id(await _page(rig, rival, contract, "finished"))[str(cancelled[FEE])]["mine"]["isLeader"]
        is False
    )


async def test_mine_on_a_drop_nobody_won(rig: ApiRig, contract: dict[str, Any]) -> None:
    [me] = await _people(rig, 1)
    drop = await _no_winner(rig, me, ended_ago=timedelta(hours=1))
    [row] = (await _page(rig, me, contract, "finished"))["items"]
    assert row["dropId"] == str(drop) and row["status"] == "NO_WINNER"
    assert row["mine"]["nextFeeSantim"] is None and row["mine"]["bidsUsed"] == 0
    assert row["leaderHandle"] is None
    assert row["outcome"] == {"won": False, "refundedSantim": 0, "claimStatus": None}


async def test_outcome_of_a_won_drop_follows_the_claim(
    rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]
) -> None:
    won = await awarded_drop(rig, losers=1)
    winner, [loser] = won.winner, won.losers

    def row(body: dict[str, Any]) -> dict[str, Any]:
        return _by_id(body)[str(won.drop_id)]

    mine = row(await _page(rig, winner, contract, "finished"))
    assert mine["status"] == "AWARDED" and mine["leaderHandle"] == winner.handle
    assert mine["mine"]["isLeader"] is True and mine["mine"]["nextFeeSantim"] is None
    assert mine["outcome"] == {"won": True, "refundedSantim": 0, "claimStatus": "UNCLAIMED"}
    theirs = row(await _page(rig, loser, contract, "finished"))
    assert theirs["leaderHandle"] == winner.handle and theirs["mine"]["isLeader"] is False
    assert theirs["outcome"] == {"won": False, "refundedSantim": 0, "claimStatus": None}

    await as_phone_account(rig, won)  # a typed name, so the claim row holds a name of its own
    resp = await claim(rig, won, CONTACT, name="Tsehay Recipient")
    assert resp.status_code == 200, resp.text
    for who, status in ((winner, "DETAILS_CONFIRMED"), (loser, None)):
        page = await _get(rig, who, contract, tab="finished")
        assert row(page.json())["outcome"]["claimStatus"] == status
        for secret in (CONTACT, CONTACT[-8:], "Tsehay", "+251", "•"):  # security MINOR-2: no claim contact
            assert secret not in page.text, secret

    lapsed = await awarded_drop(rig, losers=0, prefix="Lapsed")
    await deadline_passed(clean_db.admin, lapsed.drop_id)
    assert await forfeit_expired(rig.engine) == 1
    gone = _by_id(await _page(rig, lapsed.winner, contract, "finished"))[str(lapsed.drop_id)]
    assert gone["status"] == "FORFEITED" and gone["leaderHandle"] == lapsed.winner.handle
    assert gone["outcome"] == {"won": True, "refundedSantim": 0, "claimStatus": "FORFEITED"}


# ---------------------------------------------------------------- whose rows (criteria 9–11)
async def test_only_the_callers_rows(rig: ApiRig, contract: dict[str, Any]) -> None:
    me, other = await _people(rig, 2)
    shared = await _scheduled(rig, me, other, start_in=timedelta(hours=1))
    await _scheduled(rig, other, start_in=timedelta(hours=2))
    await _no_winner(rig, other, ended_ago=timedelta(hours=1))
    assert _ids(await _page(rig, me, contract, "active")) == [str(shared)]
    assert (await _page(rig, me, contract, "finished"))["items"] == []
    assert len((await _page(rig, other, contract, "active"))["items"]) == 2


async def test_no_personal_fields_in_rows(rig: ApiRig, contract: dict[str, Any]) -> None:
    me, rival = await _people(rig, 2, show_masked_phone=True)  # even opted in: a row shows a handle only
    drop = await _live(rig, me, rival, started_ago=timedelta(minutes=1), deadline_in=timedelta(minutes=5))
    resp = await post_bid(rig.client, rival, drop, 1)
    assert resp.status_code == 201, resp.text
    page = await _get(rig, me, contract, tab="active")
    assert page.json()["items"][0]["leaderHandle"] == rival.handle
    async with rig.engine.connect() as conn:
        people = (
            await conn.execute(
                text("SELECT msisdn, display_name FROM users WHERE id = ANY(:ids)"),
                {"ids": [me.user_id, rival.user_id]},
            )
        ).all()
    for msisdn, name in people:
        assert msisdn[-8:] not in page.text and name not in page.text
    assert "+251" not in page.text and "•" not in page.text


async def test_a_left_drop_is_not_listed(rig: ApiRig, contract: dict[str, Any]) -> None:
    [me] = await _people(rig, 1)
    kept = await _scheduled(rig, me, start_in=timedelta(hours=1))
    left = await _scheduled(rig, me, start_in=timedelta(hours=2))
    resp = await rig.client.delete(f"/v1/drops/{left}/registrations", headers=me.headers())
    assert resp.status_code == 204, resp.text
    assert _ids(await _page(rig, me, contract, "active")) == [str(kept)]


async def test_needs_a_session_not_consent(rig: ApiRig, contract: dict[str, Any]) -> None:
    [me] = await _people(rig, 1)
    drop = await _scheduled(rig, me, start_in=timedelta(hours=1))
    assert (await _get(rig, None, contract, tab="active")).status_code == 401
    async with tx(rig.engine) as conn:  # the rules changed since this user accepted them
        await conn.execute(
            text("UPDATE users SET consent_version = '2000-01-01' WHERE id = :u"), {"u": me.user_id}
        )
    assert _ids(await _page(rig, me, contract, "active")) == [str(drop)]
