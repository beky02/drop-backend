"""B22d part 1 (plan §5 criteria 2–7): Me's `phoneMaskedOwn`, `verification`, `handleChangeableAt` and
`pendingClaim`, each `GET /me` checked against the contract (0.13.26).

Accounts come the real ways (sign-up and a code, the telebirr mock's login, `make_bidders`' telebirr-made
rows); awards come from `tests/_claims.py::awarded_drop` (listed in `tests/meta/timed_in_verify.py`), claims
through the API, forfeits through the 14-day job. Times the test fakes (a rename 10 or 31 days ago, a deadline
passed) are written by the superuser with the triggers off. No test waits on a clock of its own (B13a):
`handleChangeableAt` is compared with database clock reads taken before and after (an order, not a bound).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.phone import own_phone_mask
from app.modules.claims.interface import forfeit_expired
from tests._api import E164, ApiRig
from tests._bidders import Bidder
from tests._claims import (
    PROOF,
    SLOT,
    Awarded,
    as_phone_account,
    attempt,
    awarded_drop,
    claim,
    claims_rig,
    deadline_passed,
    patch,
    superuser_sql,
)
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests._signup import NEW, signup, signup_body, signup_token
from tests.contract.test_b04_responses_match_contract import check

pytestmark = pytest.mark.slow

CONTACT = "+251933445566"  # the claim's own contact number, not the account's
TYPED = "Tsehay Recipient"
PENDING_KEYS = {"dropId", "code", "productName", "status", "claimDeadline"}


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


# ---------------------------------------------------------------- helpers
def _bearer(who: Bidder | dict[str, Any]) -> dict[str, str]:
    token = who.token if isinstance(who, Bidder) else who["accessToken"]
    return {"Authorization": f"Bearer {token}"}


async def _me_resp(rig: ApiRig, who: Bidder | dict[str, Any], contract: dict[str, Any]) -> httpx.Response:
    resp = await rig.client.get("/v1/me", headers=_bearer(who))
    check(contract, "GET", "/me", resp)
    assert resp.status_code == 200, resp.text
    return resp


async def _me(rig: ApiRig, who: Bidder | dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = (await _me_resp(rig, who, contract)).json()
    return body


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def _msisdn(rig: ApiRig, user_id: uuid.UUID | str) -> str:
    async with rig.engine.connect() as conn:
        found: str = (
            await conn.execute(text("SELECT msisdn FROM users WHERE id = :u"), {"u": user_id})
        ).scalar_one()
    return found


async def _award(rig: ApiRig, drop_id: uuid.UUID) -> Any:
    async with rig.engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT d.code, p.name, a.claim_deadline FROM awards a JOIN drops d ON d.id = a.drop_id "
                    "JOIN products p ON p.id = d.product_id WHERE a.drop_id = :d"
                ),
                {"d": drop_id},
            )
        ).one()


async def _expected(rig: ApiRig, drop_id: uuid.UUID, status: str) -> dict[str, Any]:
    award = await _award(rig, drop_id)
    return {"dropId": str(drop_id), "code": award.code, "productName": award.name, "status": status}


def _pending(me: dict[str, Any]) -> dict[str, Any] | None:
    """`pendingClaim` without its deadline (compared on its own), or None."""
    found: dict[str, Any] | None = me["pendingClaim"]
    return None if found is None else {k: v for k, v in found.items() if k != "claimDeadline"}


async def _same_winner(clean_db: DbUrls, won: Awarded, winner: Bidder) -> None:
    """The award of `won` belongs to `winner` (test data: one account's second win, without another rig)."""
    await superuser_sql(
        clean_db.admin,
        "UPDATE awards SET winner_user_id = :w WHERE drop_id = :d",
        {"w": winner.user_id, "d": won.drop_id},
    )


# ---------------------------------------------------------------- verification (criterion 3)
async def test_verification_by_how_the_account_was_made(rig: ApiRig, contract: dict[str, Any]) -> None:
    made = await signup(rig, signup_body(await signup_token(rig)))
    assert made.status_code == 201, made.text
    assert (await _me(rig, made.json(), contract))["verification"] == "SMS"
    signed_in = await rig.phone_session(NEW)  # the same account, signed in by code
    assert (await _me(rig, signed_in, contract))["verification"] == "SMS"
    telebirr = await rig.login()  # made by the telebirr login (the mock: phase 2)
    assert (await _me(rig, telebirr, contract))["verification"] == "TELEBIRR_KYC"


# ---------------------------------------------------------------- the own mask (criterion 2)
async def test_own_mask_only_in_the_owners_me(rig: ApiRig, contract: dict[str, Any]) -> None:
    mine = await rig.login()
    other = await rig.login("251922334455")
    me = await _me(rig, mine, contract)
    assert me["phoneMaskedOwn"] == own_phone_mask(E164) == "+251 9•• ••• 642"
    assert me["phoneMasked"] == "+251 9•• ••• •42"  # the 2-digit one is unchanged
    theirs = await _me_resp(rig, other, contract)
    assert theirs.json()["phoneMaskedOwn"] == "+251 9•• ••• 455"
    assert me["phoneMaskedOwn"] not in theirs.text and "••• 642" not in theirs.text


async def test_own_mask_in_no_public_read(rig: ApiRig, contract: dict[str, Any]) -> None:
    """The winner shows their 2-digit mask (opted in) everywhere others look; their own 3-digit one is nowhere
    else but their own `/me`."""
    won = await awarded_drop(rig, losers=1, show_masked_phone=True)
    winner, viewer = won.winner, won.losers[0]
    own = own_phone_mask(await _msisdn(rig, winner.user_id))
    assert (await _me(rig, winner, contract))["phoneMaskedOwn"] == own
    own_tail = "•• ••• " + own[-3:]  # the own mask's form: a 2-digit mask reads "•• ••• •NN"
    drop = won.drop_id
    reads = [
        (f"/v1/drops/{drop}", viewer),
        (f"/v1/drops/{drop}/bids", viewer),
        (f"/v1/drops/{drop}/result", viewer),
        (f"/v1/drops/{drop}/me", viewer),
        ("/v1/winners", None),
        ("/v1/me/drops?tab=finished", viewer),
        ("/v1/me", viewer),
        (f"/v1/public/drops/{drop}/log.csv", None),
    ]
    seen_mask = False
    for path, who in reads:
        resp = await rig.client.get(path, headers={} if who is None else _bearer(who))
        assert resp.status_code == 200, (path, resp.text)
        assert own not in resp.text and own_tail not in resp.text, path
        seen_mask |= "•" + own[-2:] in resp.text  # the opted-in 2-digit mask, as `public_phone_mask` shows it
    assert seen_mask  # the public reads did show the winner's 2-digit mask: the check above looked at them


# ---------------------------------------------------------------- handleChangeableAt (criterion 4)
async def test_handle_changeable_at_follows_the_rename(
    rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]
) -> None:
    session = await rig.consented_session()
    before = await rig.db_now()
    never = _at((await _me(rig, session, contract))["handleChangeableAt"])
    assert before <= never <= await rig.db_now()  # never renamed: allowed now (the answer's own time)

    renamed = await rig.client.patch(
        "/v1/me/handle", json={"handle": "Kebede_77"}, headers=rig.write_headers(session)
    )
    assert renamed.status_code == 200, renamed.text
    after = (await _me(rig, session, contract))["handleChangeableAt"]
    assert after == renamed.json()["handleChangeableAt"]  # the rename's own answer: the rename + 30 days

    user = await rig.user_id(session)
    for ago, allowed in ((10, False), (31, True)):
        await superuser_sql(
            clean_db.admin,
            "UPDATE users SET handle_changed_at = date_trunc('milliseconds', clock_timestamp()) "
            "- CAST(:ago AS interval) WHERE id = :u",
            {"ago": timedelta(days=ago), "u": user},
        )
        async with rig.engine.connect() as conn:
            changed = (
                await conn.execute(text("SELECT handle_changed_at FROM users WHERE id = :u"), {"u": user})
            ).scalar_one()
        before = await rig.db_now()
        at = _at((await _me(rig, session, contract))["handleChangeableAt"])
        if allowed:  # the 30 days are over: now
            assert before <= at <= await rig.db_now()
        else:
            assert at == changed + timedelta(days=30)


# ---------------------------------------------------------------- pendingClaim (criteria 5–6)
async def test_pending_claim_follows_the_claim(rig: ApiRig, contract: dict[str, Any]) -> None:
    won = await awarded_drop(rig, losers=1)
    me = await _me(rig, won.winner, contract)
    assert _pending(me) == await _expected(rig, won.drop_id, "UNCLAIMED")
    assert _at(me["pendingClaim"]["claimDeadline"]) == (await _award(rig, won.drop_id)).claim_deadline

    await as_phone_account(rig, won)  # a typed name, so the claim row holds personal data of its own
    resp = await claim(rig, won, CONTACT, name=TYPED)
    assert resp.status_code == 200, resp.text
    assert _pending(await _me(rig, won.winner, contract)) == await _expected(
        rig, won.drop_id, "DETAILS_CONFIRMED"
    )

    await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
    assert (await _me(rig, won.winner, contract))["pendingClaim"] is None  # the claim row ended


async def test_pending_claim_is_the_oldest_open_one(
    rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]
) -> None:
    first = await awarded_drop(rig, losers=0, prefix="First")
    second = await awarded_drop(rig, losers=0, prefix="Second")  # closed after `first`
    await _same_winner(clean_db, second, first.winner)
    winner = first.winner
    assert _pending(await _me(rig, winner, contract)) == await _expected(rig, first.drop_id, "UNCLAIMED")

    await deadline_passed(clean_db.admin, first.drop_id)  # unclaimed for 14 days: still shown until the job
    assert _pending(await _me(rig, winner, contract)) == await _expected(rig, first.drop_id, "UNCLAIMED")
    assert await forfeit_expired(rig.engine) == 1  # the award ended without a claim row
    assert _pending(await _me(rig, winner, contract)) == await _expected(rig, second.drop_id, "UNCLAIMED")

    await deadline_passed(clean_db.admin, second.drop_id)
    assert await forfeit_expired(rig.engine) == 1
    assert (await _me(rig, winner, contract))["pendingClaim"] is None


async def test_pending_claim_waits_on_you_first(
    rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]
) -> None:
    """Contract-keeper MINOR 3: a newer prize waiting on the winner (UNCLAIMED) comes before an older one
    waiting on DROP; among those waiting on DROP, the oldest; a DELIVERED claim has ended."""
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    older = await awarded_drop(rig, losers=0, prefix="Older")
    second = await awarded_drop(rig, losers=0, prefix="Newer")
    await _same_winner(clean_db, second, older.winner)
    newer = Awarded(second.drop_id, older.winner, [])
    await as_phone_account(rig, older)  # a typed name for both claims
    assert (await claim(rig, older, CONTACT, name=TYPED)).status_code == 200  # the older waits on DROP now
    winner = older.winner
    assert _pending(await _me(rig, winner, contract)) == await _expected(rig, newer.drop_id, "UNCLAIMED")
    assert (await claim(rig, newer, CONTACT, name=TYPED)).status_code == 200  # both wait on DROP: the oldest
    assert _pending(await _me(rig, winner, contract)) == await _expected(
        rig, older.drop_id, "DETAILS_CONFIRMED"
    )

    assert (await attempt(rig, older, "REACHED"))["status"] == "CALLING"
    await patch(rig, older, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await patch(rig, older, {"status": "OUT_FOR_DELIVERY"})
    assert (await patch(rig, older, {"status": "DELIVERED", "proof": PROOF}))["status"] == "DELIVERED"
    assert _pending(await _me(rig, winner, contract)) == await _expected(
        rig, newer.drop_id, "DETAILS_CONFIRMED"
    )


async def test_pending_claim_null_for_a_loser_and_without_awards(
    rig: ApiRig, contract: dict[str, Any]
) -> None:
    assert (await _me(rig, await rig.consented_session(), contract))["pendingClaim"] is None
    won = await awarded_drop(rig, losers=1)
    assert (await _me(rig, won.losers[0], contract))["pendingClaim"] is None
    assert (await _me(rig, won.winner, contract))["pendingClaim"] is not None


async def test_pending_claim_has_no_personal_fields(rig: ApiRig, contract: dict[str, Any]) -> None:
    won = await awarded_drop(rig, losers=0)
    await as_phone_account(rig, won)
    assert (await claim(rig, won, CONTACT, name=TYPED)).status_code == 200
    resp = await _me_resp(rig, won.winner, contract)
    pending = resp.json()["pendingClaim"]
    assert set(pending) == PENDING_KEYS and pending["status"] == "DETAILS_CONFIRMED"
    for secret in (CONTACT, CONTACT[-8:], "Tsehay", "Recipient"):
        assert secret not in resp.text, secret
