"""B23c (plan §7): the winner's photo consent (`PUT /awards/{dropId}/photo-consent`), the call desk's
`publicPhotoUrl` (with DELIVERED, on DROP's media host, never the proof's) and `GET /winners`'
`deliveryStatus` (request 022, the owner's B) on drops that really ran (bids through the API, closed by B07's
closer), with the photo still unpublished (B23f).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests._api import ApiRig
from tests._claims import (
    PROOF,
    SLOT,
    Awarded,
    attempt,
    awarded_drop,
    claim,
    claim_audit,
    claims_rig,
    counts,
    deadline_passed,
    patch,
    patch_raw,
    photo_consent,
)
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

pytestmark = pytest.mark.slow

MEDIA = "media.drop.test"
PUBLIC = f"https://{MEDIA}/public/0190c5a0-delivery.jpg"
OLD_RULES = "2000-01-01"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url, media_host=MEDIA) as api:
        yield api


@pytest.fixture
async def won(rig: ApiRig) -> Awarded:
    return await awarded_drop(rig, losers=1)


async def _award(rig: ApiRig, won: Awarded) -> tuple[bool, str | None]:
    async with rig.engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT show_delivery_photo, public_photo_url FROM awards WHERE drop_id = :d"),
                {"d": won.drop_id},
            )
        ).one()
    return bool(row.show_delivery_photo), row.public_photo_url


async def _out_for_delivery(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    assert (await claim(rig, won)).status_code == 200
    await attempt(rig, won, "REACHED")
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})


async def _old_rules(rig: ApiRig, won: Awarded) -> None:
    """The rules changed since the winner accepted them (their consent is for an older version)."""
    async with rig.engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET consent_version = :v WHERE id = :u"),
            {"v": OLD_RULES, "u": won.winner.user_id},
        )


async def _winner_item(rig: ApiRig, won: Awarded) -> dict[str, Any]:
    resp = await rig.client.get("/v1/winners")
    assert resp.status_code == 200, resp.text
    (item,) = [i for i in resp.json()["items"] if i["dropId"] == str(won.drop_id)]
    return dict(item)


# ---------------------------------------------------------------- the consent (criteria 1–6)
async def test_show_and_withdraw(rig: ApiRig, won: Awarded) -> None:
    """Criterion 1: 200 `Claim` with `showDeliveryPhoto`, as `GET /awards/{dropId}` and the award say."""
    before = (await rig.client.get(won.url(), headers=won.winner.headers())).json()
    assert before["showDeliveryPhoto"] is False and await _award(rig, won) == (False, None)
    shown = await photo_consent(rig, won, True)
    assert shown.status_code == 200, shown.text
    assert shown.json() == {**before, "showDeliveryPhoto": True}
    assert (await rig.client.get(won.url(), headers=won.winner.headers())).json()["showDeliveryPhoto"] is True
    assert await _award(rig, won) == (True, None)
    hidden = await photo_consent(rig, won, False)
    assert hidden.status_code == 200 and hidden.json()["showDeliveryPhoto"] is False
    assert (
        hidden.json()["contactPhone"] == before["contactPhone"]
    )  # the owner's own claim, personal fields too
    assert await _award(rig, won) == (False, None)


async def test_only_the_winner(rig: ApiRig, won: Awarded) -> None:
    """Criterion 2: anyone else 403 FORBIDDEN, also for a drop without an award, before any lock or key: no
    key stored, no audit row, nothing changed."""
    before = await counts(rig.engine)
    loser = await photo_consent(rig, won, True, who=won.losers[0])
    assert (loser.status_code, loser.json()["code"]) == (403, "FORBIDDEN")
    nowhere = await rig.client.put(
        f"/v1/awards/{uuid.uuid4()}/photo-consent", json={"show": True}, headers=won.winner.headers()
    )
    assert (nowhere.status_code, nowhere.json()["code"]) == (403, "FORBIDDEN")
    assert await counts(rig.engine) == before and await _award(rig, won) == (False, None)


async def test_show_needs_consent_withdraw_doesnt(rig: ApiRig, won: Awarded) -> None:
    """Criterion 3 (contract 0.13.0): `show: true` needs the current rules; `show: false`, a withdrawal, never
    does."""
    assert (await photo_consent(rig, won, True)).status_code == 200
    await _old_rules(rig, won)
    again = await photo_consent(rig, won, True)
    assert (again.status_code, again.json()["code"]) == (403, "CONSENT_REQUIRED")
    withdrawn = await photo_consent(rig, won, False)
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["showDeliveryPhoto"] is False and await _award(rig, won) == (False, None)


async def test_any_time(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    """Criterion 4: while UNCLAIMED (no claim row), past the claim deadline, and for a forfeited win."""
    assert (await photo_consent(rig, won, True)).json()["status"] == "UNCLAIMED"
    await deadline_passed(clean_db.admin, won.drop_id)
    late = await photo_consent(rig, won, False)
    assert late.status_code == 200 and late.json()["detailsEditable"] is False
    await patch(rig, won, {"status": "FORFEITED", "reason": "no answer in 14 days"})
    forfeited = await photo_consent(rig, won, True)
    assert forfeited.status_code == 200, forfeited.text
    assert forfeited.json()["status"] == "FORFEITED" and forfeited.json()["showDeliveryPhoto"] is True
    item = await _winner_item(rig, won)  # a forfeited win: listed, never a photo or a delivery
    assert (item["deliveryPhotoUrl"], item["deliveryStatus"]) == (None, None)


async def test_audit_only_on_change(rig: ApiRig, won: Awarded) -> None:
    """Criterion 5: the value it already has writes nothing (200); each change one `claim.photo_consent`
    `{show}` by the USER; no inbox row (`Claim.status` doesn't change)."""
    notices = (await counts(rig.engine, "notifications"))["notifications"]
    same = await photo_consent(rig, won, False)
    assert same.status_code == 200 and same.json()["showDeliveryPhoto"] is False
    for show in (True, True, False):
        assert (await photo_consent(rig, won, show)).status_code == 200
    rows = [(a.actor_type, a.actor_id, a.action, a.data) for a in await claim_audit(rig.engine, won.drop_id)]
    who = won.winner.user_id
    assert rows == [
        ("USER", who, "claim.photo_consent", {"show": True}),
        ("USER", who, "claim.photo_consent", {"show": False}),
    ]
    assert (await counts(rig.engine, "notifications"))["notifications"] == notices


async def test_replay_and_key_rules(rig: ApiRig, won: Awarded) -> None:
    """Criterion 6: a retry with the key returns the stored answer and changes nothing (one audit row), even
    after a later change, with `showDeliveryPhoto` as it is now (security review M4); the key with another
    body is 422; the stored copy holds no personal field."""
    key = uuid.uuid4()
    first = await photo_consent(rig, won, True, key=key)
    assert first.status_code == 200
    assert (await photo_consent(rig, won, False)).status_code == 200  # another key withdraws it
    again = await photo_consent(rig, won, True, key=key)
    assert again.status_code == 200 and again.json() == {**first.json(), "showDeliveryPhoto": False}
    assert await _award(rig, won) == (False, None)  # the replay changed nothing
    other = await photo_consent(rig, won, False, key=key)
    assert (other.status_code, other.json()["code"]) == (422, "VALIDATION")
    assert len(await claim_audit(rig.engine, won.drop_id)) == 2
    async with rig.engine.connect() as conn:
        stored = (
            await conn.execute(
                text("SELECT response_json FROM idempotency_keys WHERE user_id = :u AND key = :k"),
                {"u": won.winner.user_id, "k": str(key)},
            )
        ).scalar_one()
    body = stored if isinstance(stored, dict) else json.loads(stored)
    assert (
        body["contactPhone"] is None and body["recipientName"] is None and body["showDeliveryPhoto"] is True
    )


# ---------------------------------------------------------------- the call desk's photo (criteria 8–10)
@pytest.mark.parametrize(
    ("extra", "status"),
    [
        ({"publicPhotoUrl": "https://cdn.example.com/p.jpg"}, "DELIVERED"),  # off DROP's media host
        ({"publicPhotoUrl": f"https://{MEDIA}/p.jpg?v=1"}, "DELIVERED"),
        ({"publicPhotoUrl": f"https://staff@{MEDIA}/p.jpg"}, "DELIVERED"),
        ({"publicPhotoUrl": PUBLIC}, "OUT_FOR_DELIVERY"),  # only with DELIVERED
        ({"publicPhotoUrl": None}, "DELIVERED"),
        (
            {"proofUrl": PUBLIC, "publicPhotoUrl": PUBLIC},
            "DELIVERED",
        ),  # the ID check's photo, never published
    ],
)
async def test_public_photo_rules(
    rig: ApiRig, won: Awarded, clean_db: DbUrls, extra: dict[str, Any], status: str
) -> None:
    """Criterion 8: 422 VALIDATION, nothing stored or changed."""
    await _out_for_delivery(rig, won, clean_db)
    proof = {**PROOF, "photoUrl": extra.pop("proofUrl", PROOF["photoUrl"])}
    body: dict[str, Any] = {"status": status, **extra}
    if status == "DELIVERED":
        body["proof"] = proof
    before = await counts(rig.engine)
    resp = await patch_raw(rig, won, body)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    assert await counts(rig.engine) == before and await _award(rig, won) == (False, None)


async def test_public_photo_stored_once(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    """Criterion 9: with DELIVERED it is stored on the FULFILLED award; the audit row says `publicPhoto:
    true`, never the URL; the stored key copy and the answer don't carry it (`Claim` has no such field)."""
    await _out_for_delivery(rig, won, clean_db)
    done = await patch(rig, won, {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": PUBLIC})
    assert done["status"] == "DELIVERED" and PUBLIC not in json.dumps(done)
    assert await _award(rig, won) == (False, PUBLIC)
    last = (await claim_audit(rig.engine, won.drop_id))[-1]
    assert (last.action, last.data["to"], last.data["publicPhoto"]) == ("claim.updated", "DELIVERED", True)
    async with rig.engine.connect() as conn:
        audit = (await conn.execute(text("SELECT data::text FROM audit_log"))).scalars().all()
        keys = (await conn.execute(text("SELECT response_json::text FROM admin_idempotency_keys"))).scalars()
        assert not any(PUBLIC in row for row in [*audit, *keys])
        with pytest.raises(DBAPIError) as caught:  # 0022's guard: set once
            await conn.execute(
                text("UPDATE awards SET public_photo_url = :u WHERE drop_id = :d"),
                {"u": f"https://{MEDIA}/another.jpg", "d": won.drop_id},
            )
    assert getattr(caught.value.orig, "sqlstate", None) == "23514"


async def test_public_photo_is_never_another_claims_proof(
    rig: ApiRig, won: Awarded, clean_db: DbUrls
) -> None:
    """Security review M1: a public photo naming any claim's recorded ID-check photo, however spelled, is 422
    VALIDATION with nothing written (the delivery isn't recorded either)."""
    earlier = await awarded_drop(rig, losers=0, prefix="Earlier")
    await _out_for_delivery(rig, earlier, clean_db)
    their_proof = {**PROOF, "photoUrl": f"https://{MEDIA}/proof/0190c5a0-id.jpg"}
    await patch(rig, earlier, {"status": "DELIVERED", "proof": their_proof})
    await _out_for_delivery(rig, won, clean_db)
    before = await counts(rig.engine)
    leak = {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": f"https://{MEDIA}/proof/0190C5A0-ID.JPG"}
    resp = await patch_raw(rig, won, leak)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    assert resp.json()["errors"][0]["loc"] == ["body", "publicPhotoUrl"]
    assert await counts(rig.engine) == before and await _award(rig, won) == (False, None)
    status = (await rig.client.get(won.url(), headers=won.winner.headers())).json()["status"]
    assert status == "OUT_FOR_DELIVERY"


async def test_winners_still_without_photo(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    """Criteria 10 and 15: a delivered win with a public photo and the winner's consent shows DELIVERED and
    still no photo (B23f publishes it); before the delivery `deliveryStatus` is null."""
    assert (await photo_consent(rig, won, True)).status_code == 200
    item = await _winner_item(rig, won)
    assert (item["deliveryPhotoUrl"], item["deliveryStatus"]) == (None, None)
    await _out_for_delivery(rig, won, clean_db)
    assert (await _winner_item(rig, won))["deliveryStatus"] is None  # OUT_FOR_DELIVERY: no "booked" (022)
    await patch(rig, won, {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": PUBLIC})
    resp = await rig.client.get("/v1/winners")
    (item,) = [i for i in resp.json()["items"] if i["dropId"] == str(won.drop_id)]
    assert (item["deliveryPhotoUrl"], item["deliveryStatus"]) == (None, "DELIVERED")
    assert PUBLIC not in resp.text and str(PROOF["photoUrl"]) not in resp.text
