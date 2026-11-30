"""B23b (contract 0.13.31) vs `contracts/openapi.yaml` beyond path drift: `GET /drops/{dropId}/me` with your
receipts (a member with bids, the leader and not), with none (a member before a bid, a spectator, a refunded
registration), each against `MyDropState` (`bids` required, `MyBidReceipt` exact, ms UTC times, integer
santim)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any, Final

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow
ME: Final = "/drops/{dropId}/me"


@pytest.fixture
async def rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    api, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, rate_limit_bid_interval_ms=1
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)


async def _me(rig: ApiRig, who: Bidder, drop: uuid.UUID) -> httpx.Response:
    return await rig.client.get(f"/v1/drops/{drop}/me", headers={"Authorization": f"Bearer {who.token}"})


async def test_b23b_bodies_match_contract(rig: ApiRig, contract: dict[str, Any]) -> None:
    seen: set[str] = set()
    drop = await live_drop(rig.engine, entry_fee_santim=500)
    a, b, idle = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 3, entry_fee_santim=500)
    (spectator,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    for n in (1, 2):
        for who in (a, b):
            assert (await post_bid(rig.client, who, drop, n, use_free_token=None)).status_code == 201
    for who, count in ((a, 2), (b, 2), (idle, 0), (spectator, 0)):
        resp = await _me(rig, who, drop)
        check(contract, "GET", ME, resp, seen)
        assert len(resp.json()["bids"]) == count
    await rig.two_admins(drop, "cancel")
    refunded = await _me(rig, a, drop)
    check(contract, "GET", ME, refunded, seen)
    assert refunded.json()["bids"] == []
    assert f"GET {ME} 200" in seen
