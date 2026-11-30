"""B23c (contract 0.13.30) vs `contracts/openapi.yaml` beyond path drift: the photo consent's answers (200,
its replay, 403 FORBIDDEN and CONSENT_REQUIRED, 422), the call desk's DELIVERED with `publicPhotoUrl` (200,
422), and `GET /winners` with `deliveryStatus` DELIVERED, each against its schema (`Claim.showDeliveryPhoto`
and `Winner.deliveryStatus` required)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text

from tests._api import ApiRig
from tests._claims import (
    PROOF,
    SLOT,
    attempt,
    awarded_drop,
    claim,
    claims_rig,
    patch,
    patch_raw,
    photo_consent,
)
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow
CONSENT, PATCH, GET_AWARD = "/awards/{dropId}/photo-consent", "/admin/claims/{dropId}", "/awards/{dropId}"
MEDIA = "media.drop.test"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url, media_host=MEDIA) as api:
        yield api


async def test_b23c_bodies_match_contract(rig: ApiRig, contract: dict[str, Any], clean_db: DbUrls) -> None:
    seen: set[str] = set()
    c = rig.client
    won = await awarded_drop(rig, losers=1)
    key = uuid.uuid4()
    for _ in range(2):  # 200 and its replay
        shown = await photo_consent(rig, won, True, key=key)
        assert shown.json()["showDeliveryPhoto"] is True
        check(contract, "PUT", CONSENT, shown, seen)
    check(contract, "PUT", CONSENT, await photo_consent(rig, won, True, who=won.losers[0]), seen)  # 403
    bad = await c.put(won.url("/photo-consent"), json={"show": 1}, headers=won.winner.headers())
    check(contract, "PUT", CONSENT, bad, seen)  # 422
    async with rig.engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET consent_version = '2000-01-01' WHERE id = :u"), {"u": won.winner.user_id}
        )
    refused = await photo_consent(rig, won, True)
    assert refused.json()["code"] == "CONSENT_REQUIRED"
    check(contract, "PUT", CONSENT, refused, seen)
    check(contract, "PUT", CONSENT, await photo_consent(rig, won, False), seen)  # withdrawn without it
    check(contract, "GET", GET_AWARD, await c.get(won.url(), headers=won.winner.headers()), seen)

    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    delivered = await awarded_drop(rig, losers=0, prefix="Deliv")
    assert (await claim(rig, delivered)).status_code == 200
    await attempt(rig, delivered, "REACHED")
    await patch(rig, delivered, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await patch(rig, delivered, {"status": "OUT_FOR_DELIVERY"})
    body: dict[str, Any] = {
        "status": "DELIVERED",
        "proof": PROOF,
        "publicPhotoUrl": "https://elsewhere.test/p.jpg",
    }
    check(contract, "PATCH", PATCH, await patch_raw(rig, delivered, body), seen)  # 422: off the media host
    body["publicPhotoUrl"] = f"https://{MEDIA}/public/p.jpg"
    check(contract, "PATCH", PATCH, await patch_raw(rig, delivered, body), seen)
    winners = await c.get("/v1/winners")
    check(contract, "GET", "/winners", winners, seen)
    statuses = {i["dropId"]: i["deliveryStatus"] for i in winners.json()["items"]}
    assert statuses == {str(delivered.drop_id): "DELIVERED", str(won.drop_id): None}
    assert {
        f"PUT {CONSENT} 200",
        f"PUT {CONSENT} 403",
        f"PUT {CONSENT} 422",
        f"PATCH {PATCH} 200",
        f"PATCH {PATCH} 422",
        "GET /winners 200",
    } <= seen
