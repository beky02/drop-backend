"""B11: `GET /drops/{dropId}/result` (D1–D4, the B07 hand-off) on drops that really ended: AWARDED (winner and
loser), NO_WINNER (the genesis is the final hash), CANCELLED (the public reason, the caller's refunds = their
ledger rows), POSTPONED; 409 before the drop is over (plan D4)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text

from app.shared.db import tx
from tests._api import ApiRig
from tests._bidders import live_drop
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import (
    cancelled_live_drop,
    head_hash,
    log_rig,
    no_winner_drop,
    postponed_drop,
    ran_drop,
)

pytestmark = pytest.mark.slow
FIELDS = {
    "dropId",
    "code",  # B19b's seven (0.13.9)
    "endedAt",
    "winningBid",
    "bidderCount",
    "winnerBidsUsed",
    "winnerSpentSantim",
    "winnerPhoneMask",
    "status",
    "winnerHandle",
    "closedAt",
    "totalBids",
    "finalHash",
    "cancelReason",
    "refundedSantim",
    "mine",
}

_REFUNDED = (
    "SELECT coalesce(sum(amount_santim), 0) FROM ledger_entries WHERE user_id = :u AND ("
    "(type = 'ENTRY_FEE_REFUND' AND ref_id = :d) OR "
    "(type = 'DROP_CANCEL_REFUND' AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d)))"
)


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _result(rig: ApiRig, drop: uuid.UUID, token: str | None = None) -> dict[str, object]:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    resp = await rig.client.get(f"/v1/drops/{drop}/result", headers=headers)
    assert resp.status_code == 200, resp.text
    body: dict[str, object] = resp.json()
    assert set(body) == FIELDS
    return body


async def _scalar(rig: ApiRig, sql: str, **params: object) -> int:
    async with rig.engine.connect() as conn:
        return int((await conn.execute(text(sql), params)).scalar_one())


async def test_awarded_mine_won(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=3, bids=7, entry_fee_santim=1000)
    winner = ran.bidders[(7 - 1) % 3]  # round robin: the last bid's bidder, who bid 3 times (i = 0, 3, 6)
    body = await _result(rig, ran.drop_id, winner.token)
    assert body["status"] == "AWARDED"
    assert body["winnerHandle"] == winner.handle
    assert body["totalBids"] == 7
    assert body["finalHash"] == await head_hash(rig, ran.drop_id)
    assert body["cancelReason"] is None and body["refundedSantim"] is None
    spent = await _scalar(
        rig, "SELECT entry_fee_santim + spent_santim FROM registrations WHERE drop_id = :d AND user_id = :u",
        d=ran.drop_id, u=winner.user_id,
    )  # fmt: skip
    assert body["mine"] == {"won": True, "bidsUsed": 3, "spentSantim": spent}
    closed = await _scalar(
        rig, "SELECT count(*) FROM drops WHERE id = :d AND closed_at IS NOT NULL", d=ran.drop_id
    )
    assert closed == 1 and isinstance(body["closedAt"], str) and body["closedAt"].endswith("Z")


async def test_loser_mine(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=3, bids=8)  # the 8th bid is bidder 1's: they win
    loser = ran.bidders[0]  # bid 3 times; paid bids only (B18a, O36): the ladder's first three fees
    body = await _result(rig, ran.drop_id, loser.token)
    spent = await _scalar(
        rig, "SELECT entry_fee_santim + spent_santim FROM registrations WHERE drop_id = :d AND user_id = :u",
        d=ran.drop_id, u=loser.user_id,
    )  # fmt: skip
    assert spent > 0
    assert body["mine"] == {"won": False, "bidsUsed": 3, "spentSantim": spent}
    anonymous = await _result(rig, ran.drop_id)
    assert anonymous["mine"] is None and anonymous["refundedSantim"] is None
    assert {k: v for k, v in anonymous.items() if k != "mine"} == {
        k: v for k, v in body.items() if k != "mine"
    }


async def test_not_registered_has_no_mine(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=2)
    other = await ran_drop(rig, bidders=1, bids=1, prefix="Oth")
    body = await _result(rig, ran.drop_id, other.bidders[0].token)
    assert body["mine"] is None


async def test_no_winner_final_hash_is_genesis(rig: ApiRig) -> None:
    drop = await no_winner_drop(rig)
    body = await _result(rig, drop)
    genesis = await head_hash(rig, drop)
    assert body["status"] == "NO_WINNER" and body["winnerHandle"] is None and body["totalBids"] == 0
    assert body["finalHash"] == genesis is not None
    assert body["closedAt"] is not None


async def test_cancelled_reason_and_refunds_equal_ledger(rig: ApiRig) -> None:
    ran = await cancelled_live_drop(rig, bids=5, entry_fee_santim=1000)
    for bidder in ran.bidders:
        body = await _result(rig, ran.drop_id, bidder.token)
        assert body["status"] == "CANCELLED"
        assert body["cancelReason"] == "the supplier could not deliver"
        assert body["closedAt"] is None and body["winnerHandle"] is None
        assert body["finalHash"] == await head_hash(rig, ran.drop_id)
        expected = await _scalar(rig, _REFUNDED, u=bidder.user_id, d=ran.drop_id)
        assert body["refundedSantim"] == expected >= 1000
        assert isinstance(body["mine"], dict) and body["mine"]["won"] is False
        # a cancel gives back everything spent (money review L5), found here through what each refund reverses
        reversed_ = await _scalar(
            rig,
            "SELECT coalesce(sum(r.amount_santim), 0) FROM ledger_entries r JOIN ledger_entries d "
            "ON d.id = r.reverses_entry_id WHERE r.user_id = :u AND ("
            "(d.type = 'ENTRY_FEE_DEBIT' AND d.ref_id = :d) OR "
            "(d.type = 'BID_DEBIT' AND d.ref_id IN (SELECT id FROM bids WHERE drop_id = :d)))",
            u=bidder.user_id, d=ran.drop_id,
        )  # fmt: skip
        assert body["refundedSantim"] == body["mine"]["spentSantim"] == reversed_
    assert (await _result(rig, ran.drop_id))["refundedSantim"] is None  # anonymous


async def test_postponed_refund(rig: ApiRig) -> None:
    drop, who = await postponed_drop(rig, entry_fee_santim=1000)
    body = await _result(rig, drop, who.token)
    assert body["status"] == "POSTPONED"
    assert body["finalHash"] is None and body["totalBids"] == 0 and body["closedAt"] is None
    assert body["refundedSantim"] == 1000 == await _scalar(rig, _REFUNDED, u=who.user_id, d=drop)
    assert body["mine"] == {"won": False, "bidsUsed": 0, "spentSantim": 1000}


@pytest.mark.parametrize("status", ["SCHEDULED", "LIVE", "PAUSED"])
async def test_not_final_409(rig: ApiRig, status: str) -> None:
    if status == "SCHEDULED":
        async with tx(rig.engine) as conn:
            drop, _ = await insert_drop(conn, await insert_product(conn))
    else:
        drop = await live_drop(rig.engine)
        if status == "PAUSED":
            await rig.two_admins(drop, "pause")
    resp = await rig.client.get(f"/v1/drops/{drop}/result")
    assert (resp.status_code, resp.json()["code"]) == (409, "INVALID_STATE")


async def test_bad_token_401(rig: ApiRig) -> None:
    drop = await no_winner_drop(rig)
    resp = await rig.client.get(f"/v1/drops/{drop}/result", headers={"Authorization": "Bearer junk"})
    assert (resp.status_code, resp.json()["code"]) == (401, "UNAUTHENTICATED")


async def test_suspended_403(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=2)
    async with tx(rig.engine) as conn:
        await conn.execute(
            text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": ran.bidders[0].user_id}
        )
    resp = await rig.client.get(
        f"/v1/drops/{ran.drop_id}/result", headers={"Authorization": f"Bearer {ran.bidders[0].token}"}
    )
    assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")


async def test_not_a_uuid_422(rig: ApiRig) -> None:
    resp = await rig.client.get("/v1/drops/not-a-uuid/result")
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
