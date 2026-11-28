"""B23d (contract 0.13.16) vs `contracts/openapi.yaml` beyond path drift: every `Claim` a phone account's
claim answers carries `nameEditable`, `detailsEditable` and `confirmedAt` as the schema says (required, ms UTC
times), and `NAME_REQUIRED` and `NAME_LOCKED` are listed 422 codes. The request schema against `ClaimIn`:
`tests/contract/test_b23d_request_schema.py` (fast)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.modules.claims.interface import purge_contacts
from tests._api import ApiRig
from tests._claims import (
    OTHER,
    PHONE,
    SLOT,
    as_phone_account,
    awarded_drop,
    claim,
    claims_rig,
    finished_back,
    patch,
)
from tests._db import DbUrls
from tests._keys import KeySet
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow
GET_AWARD, CLAIM, CALLBACK = "/awards/{dropId}", "/awards/{dropId}/claim", "/awards/{dropId}/callback"
ATTEMPTS, PATCH = "/admin/claims/{dropId}/attempts", "/admin/claims/{dropId}"
NAME = "ሰላም ገብሬ"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


def _claim_check(
    contract: dict[str, Any], method: str, path: str, resp: httpx.Response, seen: set[str]
) -> None:
    """`check`, and on a `Claim`: `nameEditable` implies `detailsEditable` (plan D11)."""
    check(contract, method, path, resp, seen)
    if resp.status_code == 200:
        body = resp.json()
        assert not body["nameEditable"] or body["detailsEditable"], body


async def test_b23d_bodies_match_contract(rig: ApiRig, contract: dict[str, Any], clean_db: DbUrls) -> None:
    seen: set[str] = set()
    c = rig.client
    won = await awarded_drop(rig, losers=0)
    await as_phone_account(rig, won)
    kyc = await awarded_drop(rig, losers=0, prefix="Kyc")
    gone = await awarded_drop(rig, losers=0, prefix="Gone")

    _claim_check(contract, "GET", GET_AWARD, await c.get(won.url(), headers=won.winner.headers()), seen)
    required = await claim(rig, won)
    assert required.json()["code"] == "NAME_REQUIRED"
    _claim_check(contract, "POST", CLAIM, required, seen)
    bad = await claim(rig, won, name="Selam 0911")
    assert bad.json()["code"] == "VALIDATION"
    _claim_check(contract, "POST", CLAIM, bad, seen)
    key = uuid.uuid4()
    for _ in range(2):  # 200 and its replay (`with_personal`)
        first = await claim(rig, won, name=NAME, key=key)
        assert first.json()["confirmedAt"] is not None
        _claim_check(contract, "POST", CLAIM, first, seen)
    _claim_check(contract, "POST", CLAIM, await claim(rig, won, OTHER), seen)  # the name kept
    called = await c.post(won.url("/callback"), headers=won.winner.headers())
    _claim_check(contract, "POST", CALLBACK, called, seen)
    attempts = f"/v1/admin/claims/{won.drop_id}/attempts"
    reached = await c.post(attempts, json={"outcome": "REACHED"}, headers=rig.admin_headers())
    _claim_check(contract, "POST", ATTEMPTS, reached, seen)
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    again = await c.patch(
        f"/v1/admin/claims/{won.drop_id}",
        json={"status": "DELIVERY_AGREED", "agreedSlot": SLOT},
        headers=rig.admin_headers(),
    )
    _claim_check(contract, "PATCH", PATCH, again, seen)  # a new slot: the flags are false
    _claim_check(contract, "POST", CLAIM, await claim(rig, won, name=NAME), seen)  # 409
    # after the purge: FORFEITED, the typed name null, confirmedAt kept
    await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
    await finished_back(clean_db.admin, won.drop_id, timedelta(days=91))
    assert await purge_contacts(rig.engine) == 1
    purged = await c.get(won.url(), headers=won.winner.headers())
    assert purged.json()["recipientName"] is None and purged.json()["confirmedAt"] is not None
    _claim_check(contract, "GET", GET_AWARD, purged, seen)
    # a KYC account: its claim (false/true), and a name sent
    _claim_check(contract, "POST", CLAIM, await claim(rig, kyc), seen)
    locked = await claim(rig, kyc, PHONE, name="Someone Else")
    assert locked.json()["code"] == "NAME_LOCKED"
    _claim_check(contract, "POST", CLAIM, locked, seen)
    _claim_check(contract, "GET", GET_AWARD, await c.get(kyc.url(), headers=kyc.winner.headers()), seen)
    # forfeited before anyone claimed it: confirmedAt null
    await patch(rig, gone, {"status": "FORFEITED", "reason": "winner declined the prize"})
    unclaimed = await c.get(gone.url(), headers=gone.winner.headers())
    assert unclaimed.json()["confirmedAt"] is None
    _claim_check(contract, "GET", GET_AWARD, unclaimed, seen)
    assert {
        f"GET {GET_AWARD} 200",
        f"POST {CLAIM} 200",
        f"POST {CLAIM} 409",
        f"POST {CLAIM} 422",
        f"POST {CALLBACK} 200",
        f"POST {ATTEMPTS} 200",
        f"PATCH {PATCH} 200",
    } <= seen
