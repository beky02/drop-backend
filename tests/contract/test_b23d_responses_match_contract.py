"""B23d (contract 0.13.16) vs `contracts/openapi.yaml` beyond path drift: every `Claim` a phone account's
claim answers carries `nameEditable`, `detailsEditable` and `confirmedAt` as the schema says (required, ms UTC
times), `NAME_REQUIRED` and `NAME_LOCKED` are listed 422 codes, and the request schema takes and refuses
`recipientName` as the code does (its length; the letters rule is `GET /config` `claimName`)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from jsonschema import ValidationError

from tests._api import ApiRig
from tests._claims import (
    OTHER,
    PHONE,
    SLOT,
    as_phone_account,
    awarded_drop,
    claim,
    claims_rig,
    patch,
)
from tests._db import DbUrls
from tests._keys import KeySet
from tests.contract.test_b05_responses_match_contract import _request_schema, _validator, check

pytestmark = pytest.mark.slow
GET_AWARD, CLAIM, CALLBACK = "/awards/{dropId}", "/awards/{dropId}/claim", "/awards/{dropId}/callback"
ATTEMPTS, PATCH = "/admin/claims/{dropId}/attempts", "/admin/claims/{dropId}"
NAME = "ሰላም ገብሬ"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def test_b23d_bodies_match_contract(rig: ApiRig, contract: dict[str, Any]) -> None:
    seen: set[str] = set()
    c = rig.client
    won = await awarded_drop(rig, losers=0)
    await as_phone_account(rig, won)
    kyc = await awarded_drop(rig, losers=0, prefix="Kyc")

    check(contract, "GET", GET_AWARD, await c.get(won.url(), headers=won.winner.headers()), seen)  # UNCLAIMED
    required = await claim(rig, won)
    assert required.json()["code"] == "NAME_REQUIRED"
    check(contract, "POST", CLAIM, required, seen)
    first = await claim(rig, won, name=NAME)
    assert first.json()["confirmedAt"] is not None
    check(contract, "POST", CLAIM, first, seen)
    check(contract, "POST", CLAIM, await claim(rig, won, OTHER), seen)  # the name kept
    check(contract, "POST", CALLBACK, await c.post(won.url("/callback"), headers=won.winner.headers()), seen)
    attempts = f"/v1/admin/claims/{won.drop_id}/attempts"
    reached = await c.post(attempts, json={"outcome": "REACHED"}, headers=rig.admin_headers())
    check(contract, "POST", ATTEMPTS, reached, seen)
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    check(
        contract,
        "PATCH",
        PATCH,
        await c.patch(
            f"/v1/admin/claims/{won.drop_id}",
            json={"status": "DELIVERY_AGREED", "agreedSlot": SLOT},
            headers=rig.admin_headers(),
        ),
        seen,
    )  # a new slot: the flags are false
    check(contract, "POST", CLAIM, await claim(rig, won, name=NAME), seen)  # 409
    locked = await claim(rig, kyc, PHONE, name="Someone Else")
    assert locked.json()["code"] == "NAME_LOCKED"
    check(contract, "POST", CLAIM, locked, seen)
    check(contract, "GET", GET_AWARD, await c.get(kyc.url(), headers=kyc.winner.headers()), seen)
    assert {
        f"GET {GET_AWARD} 200",
        f"POST {CLAIM} 200",
        f"POST {CLAIM} 409",
        f"POST {CLAIM} 422",
        f"POST {CALLBACK} 200",
        f"POST {ATTEMPTS} 200",
        f"PATCH {PATCH} 200",
    } <= seen


@pytest.mark.parametrize(
    ("body", "ok"),
    [
        ({"contactPhone": PHONE}, True),
        ({"contactPhone": PHONE, "recipientName": NAME}, True),
        ({"contactPhone": PHONE, "recipientName": "Ab"}, False),
        ({"contactPhone": PHONE, "recipientName": "a" * 61}, False),
        ({"contactPhone": PHONE, "recipientName": None}, False),
        ({"recipientName": NAME}, False),
    ],
)
def test_claim_request_schema(contract: dict[str, Any], body: dict[str, Any], ok: bool) -> None:
    validator = _validator(contract, _request_schema(contract, "POST", CLAIM))
    if ok:
        validator.validate(body)
    else:
        with pytest.raises(ValidationError):
            validator.validate(body)
