"""B10 criteria 1 and 2 (the winner's side): `GET /awards/{dropId}`, `POST …/claim`, `POST …/callback`.

Awards are real (bids through the API, B07's close). Times that must have passed (the deadline) are moved back
as the superuser; the code still decides on the DB clock.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.core.hashchain import iso_ms
from app.modules.lifecycle.interface import close_due
from tests._api import ApiRig
from tests._bidders import live_drop, make_bidders
from tests._claims import (
    OTHER,
    PHONE,
    PROOF,
    SLOT,
    Awarded,
    attempt,
    awarded_drop,
    callback,
    claim,
    claim_audit,
    claims_rig,
    counts,
    deadline_passed,
    patch,
    superuser_sql,
)
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


@pytest.fixture
async def won(rig: ApiRig) -> Awarded:
    return await awarded_drop(rig, losers=1)


# ---------------------------------------------------------------- criterion 1: only the winner
async def test_winner_200(rig: ApiRig, won: Awarded) -> None:
    resp = await rig.client.get(won.url(), headers=won.winner.headers())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "UNCLAIMED"
    assert body["recipientName"].startswith("Bidder ")  # the KYC name (make_bidders: "Bidder <i>")
    assert body["contactPhone"].startswith("+2519")  # E1's prefill: the owner's own number (plan D6)
    assert body["attempts"] == 0 and body["lastAttemptAt"] is None and body["agreedSlot"] is None
    assert body["supportNumber"] == "+251 11 000 0000"
    assert (await claim(rig, won)).status_code == 200
    resp = await callback(rig, won)
    assert resp.status_code == 200 and resp.json()["status"] == "DETAILS_CONFIRMED"  # a call is due: no-op


@pytest.mark.parametrize("route", ["get", "claim", "callback"])
@pytest.mark.parametrize("caller", ["loser", "stranger", "other_winner"])
async def test_non_winner_403(rig: ApiRig, won: Awarded, route: str, caller: str) -> None:
    if caller == "loser":
        who = won.losers[0]
    elif caller == "stranger":
        who = (await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, prefix="Stranger"))[0]
    else:
        who = (await awarded_drop(rig, losers=0, prefix="Other")).winner
    before = await counts(rig.engine)
    if route == "get":
        resp = await rig.client.get(won.url(), headers=who.headers())
    elif route == "claim":
        resp = await rig.client.post(won.url("/claim"), json={"contactPhone": PHONE}, headers=who.headers())
    else:
        resp = await rig.client.post(won.url("/callback"), headers=who.headers())
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "FORBIDDEN"
    assert await counts(rig.engine) == before  # nothing written: no claim, no audit, no key


@pytest.mark.parametrize("kind", ["live", "no_winner", "unknown_id"])
async def test_no_award_403(rig: ApiRig, won: Awarded, kind: str) -> None:
    if kind == "live":
        drop = await live_drop(rig.engine)
    elif kind == "no_winner":
        drop = await live_drop(rig.engine, deadline_in=timedelta(milliseconds=200))
        await asyncio.sleep(0.3)
        assert (await close_due(rig.engine, drop)).status == "NO_WINNER"
    else:
        drop = uuid.uuid4()
    for method, suffix in (("GET", ""), ("POST", "/claim"), ("POST", "/callback")):
        resp = await rig.client.request(
            method,
            f"/v1/awards/{drop}{suffix}",
            json={"contactPhone": PHONE} if suffix == "/claim" else None,
            headers=won.winner.headers(),
        )
        assert resp.status_code == 403, (kind, suffix, resp.text)  # the same answer: nothing to probe (D5)


async def test_suspended_winner_403(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await superuser_sql(
        clean_db.admin, "UPDATE users SET status = 'SUSPENDED' WHERE id = :u", {"u": won.winner.user_id}
    )
    assert (await rig.client.get(won.url(), headers=won.winner.headers())).status_code == 403


async def test_admin_token_on_user_route_401(rig: ApiRig, won: Awarded) -> None:
    assert (await rig.client.get(won.url(), headers=rig.admin_headers("OPS"))).status_code == 401


# ---------------------------------------------------------------- the claim (E1 → E2)
async def test_claim_copies_the_kyc_name(rig: ApiRig, won: Awarded) -> None:
    resp = await rig.client.post(
        won.url("/claim"),
        json={"contactPhone": PHONE, "recipientName": "Someone Else"},
        headers=won.winner.headers(),
    )
    assert resp.status_code == 422 and resp.json()["code"] == "NAME_LOCKED"  # TDD §0: locked to KYC (B23d)
    assert (await counts(rig.engine, "prize_claims"))["prize_claims"] == 0
    resp = await claim(rig, won)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "DETAILS_CONFIRMED" and body["contactPhone"] == PHONE
    async with rig.engine.connect() as conn:
        row = (
            await conn.execute(text("SELECT * FROM prize_claims WHERE drop_id = :d"), {"d": won.drop_id})
        ).one()
        award = (
            await conn.execute(
                text("SELECT fulfilment_status FROM awards WHERE drop_id = :d"), {"d": won.drop_id}
            )
        ).scalar_one()
        name = (
            await conn.execute(
                text("SELECT display_name FROM users WHERE id = :u"), {"u": won.winner.user_id}
            )
        ).scalar_one()
    assert row.recipient_name == name == body["recipientName"]
    assert award == "CLAIMED"
    audit = await claim_audit(rig.engine, won.drop_id)
    assert [(a.actor_type, a.action) for a in audit] == [("USER", "claim.details_confirmed")]
    confirmed = {"from": "UNCLAIMED", "to": "DETAILS_CONFIRMED", "ownNumber": False, "nameTyped": False}
    assert audit[0].data == confirmed
    assert body["nameEditable"] is False and body["detailsEditable"] is True
    assert row.name_typed is False and body["confirmedAt"] == iso_ms(row.confirmed_at)
    assert row.confirmed_at == row.round_started_at  # the insert's DB clock (B13a: no wall clock here)


@pytest.mark.parametrize(
    "phone",
    [
        "0911223344",
        "+251811223344",
        "+25191122334",
        "+2519112233445",
        "+1 555 0100",
        "",
        251911223344,
        "+2519\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668",  # Arabic-Indic digits (security M2)
        "+2519\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18",  # full-width digits
    ],
)
async def test_contact_phone_validated(rig: ApiRig, won: Awarded, phone: object) -> None:
    resp = await rig.client.post(
        won.url("/claim"), json={"contactPhone": phone}, headers=won.winner.headers()
    )
    assert resp.status_code == 422, resp.text
    assert PHONE not in resp.text


async def test_change_phone_until_delivery_agreed(rig: ApiRig, won: Awarded) -> None:
    assert (await claim(rig, won)).status_code == 200
    resp = await claim(rig, won, OTHER)
    assert resp.status_code == 200 and resp.json()["contactPhone"] == OTHER
    assert (await claim(rig, won, OTHER)).status_code == 200  # same again: nothing to audit
    actions = [a.action for a in await claim_audit(rig.engine, won.drop_id)]
    assert actions == ["claim.details_confirmed", "claim.contact_changed"]
    await attempt(rig, won, "REACHED")
    await patch(
        rig,
        won,
        {"status": "DELIVERY_AGREED", "agreedSlot": SLOT},
    )
    resp = await claim(rig, won, PHONE)
    assert resp.status_code == 409 and resp.json()["code"] == "INVALID_STATE"


async def test_new_phone_when_unreachable_requests_a_callback(rig: ApiRig, won: Awarded) -> None:
    await claim(rig, won)
    await attempt(rig, won, "WRONG_NUMBER")
    resp = await claim(rig, won, OTHER)
    assert resp.status_code == 200 and resp.json()["status"] == "CALLBACK_REQUESTED"


async def test_same_key_replays_and_other_body_422(rig: ApiRig, won: Awarded) -> None:
    key = uuid.uuid4()
    first = await claim(rig, won, key=key)
    again = await claim(rig, won, key=key)
    assert (first.status_code, again.status_code) == (200, 200)
    assert first.json() == again.json()
    other = await claim(rig, won, OTHER, key=key)
    assert other.status_code == 422


# ---------------------------------------------------------------- callback (G7)
async def test_callback_from_unreachable_and_calling(rig: ApiRig, won: Awarded) -> None:
    await claim(rig, won)
    await attempt(rig, won, "WRONG_NUMBER")
    resp = await callback(rig, won)
    assert resp.status_code == 200 and resp.json()["status"] == "CALLBACK_REQUESTED"
    await attempt(rig, won, "BUSY")  # → CALLING
    resp = await callback(rig, won)
    assert resp.status_code == 200 and resp.json()["status"] == "CALLBACK_REQUESTED"
    again = await callback(rig, won)
    assert again.status_code == 200 and again.json()["status"] == "CALLBACK_REQUESTED"  # no-op
    actions = [a.action for a in await claim_audit(rig.engine, won.drop_id) if a.actor_type == "USER"]
    assert actions == ["claim.details_confirmed", "claim.callback_requested", "claim.callback_requested"]


async def test_callback_when_details_confirmed_is_a_no_op(rig: ApiRig, won: Awarded) -> None:
    await claim(rig, won)
    resp = await callback(rig, won)
    assert resp.status_code == 200 and resp.json()["status"] == "DETAILS_CONFIRMED"


@pytest.mark.parametrize(
    "state", ["unclaimed", "delivery_agreed", "delivered", "forfeited", "after_deadline"]
)
async def test_illegal_user_transitions_409(rig: ApiRig, won: Awarded, clean_db: DbUrls, state: str) -> None:
    if state != "unclaimed":
        await claim(rig, won)
    if state in ("delivery_agreed", "delivered"):
        await attempt(rig, won, "REACHED")
        await patch(
            rig,
            won,
            {"status": "DELIVERY_AGREED", "agreedSlot": SLOT},
        )
    if state == "delivered":
        await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
        await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
        await patch(
            rig,
            won,
            {"status": "DELIVERED", "proof": PROOF},
        )
    if state == "forfeited":
        await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
    if state == "after_deadline":
        await attempt(rig, won, "WRONG_NUMBER")  # UNREACHABLE: callback would be allowed before the deadline
        await deadline_passed(clean_db.admin, won.drop_id)
    before = await counts(rig.engine)
    again = await callback(rig, won)
    assert again.status_code == 409, (state, again.text)
    assert again.json()["code"] == "INVALID_STATE"
    if state != "unclaimed":
        changed = await claim(rig, won, OTHER)
        assert changed.status_code == 409, (state, changed.text)
    assert await counts(rig.engine) == before


async def test_claim_after_the_deadline_409_even_before_the_job(
    rig: ApiRig, won: Awarded, clean_db: DbUrls
) -> None:
    await deadline_passed(clean_db.admin, won.drop_id)
    resp = await claim(rig, won)
    assert resp.status_code == 409
    assert "deadline" in resp.json()["detail"]
