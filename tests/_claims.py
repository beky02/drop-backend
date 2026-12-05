"""B10 test helpers: real awards (a LIVE drop, bids through the API, B07's close), and moving claim times
back.

- `awarded_drop` makes the award the way production does: bidders registered, bids through `POST /bids`, then
  `lifecycle.close_due` once the deadline (2 s ahead, 1 s resets) has passed on the DB clock.
- Time travel is done as the container superuser with `session_replication_role = replica`, so the 0011
  guards (which never let a deadline, an attempt or `finished_at` change) don't stop the test from saying
  "this happened 2 hours / 14 days / 90 days ago". The code under test still decides on the DB clock.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.modules.lifecycle.interface import close_due
from app.shared.db import create_engine
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

SHORT = ((0, 1),)  # 1 s resets: the drop closes at its first deadline (2 s after the start)


@dataclass
class Awarded:
    drop_id: uuid.UUID
    winner: Bidder
    losers: list[Bidder]

    def url(self, suffix: str = "") -> str:
        return f"/v1/awards/{self.drop_id}{suffix}"


async def awarded_drop(
    rig: ApiRig,
    *,
    losers: int = 1,
    entry_fee_santim: int = 0,
    prefix: str = "Win",
    product_id: uuid.UUID | None = None,
    **bidder_kwargs: Any,
) -> Awarded:
    """An AWARDED drop: `losers` bid first, the winner bids last. B33: `product_id` names its product."""
    drop = await live_drop(
        rig.engine,
        phases=SHORT,
        deadline_in=timedelta(seconds=2),
        entry_fee_santim=entry_fee_santim,
        product_id=product_id,
    )
    people = await make_bidders(
        rig.engine,
        rig.jwt_keys,
        rig.settings,
        drop,
        losers + 1,
        entry_fee_santim=entry_fee_santim,
        prefix=prefix,
        **bidder_kwargs,
    )
    for bidder in people:
        resp = await post_bid(rig.client, bidder, drop, 1)
        assert resp.status_code == 201, resp.text
    for _ in range(100):
        outcome = await close_due(rig.engine, drop)
        if outcome.status == "AWARDED":
            break
        await asyncio.sleep(0.1)
    else:  # pragma: no cover - the drop never closed
        raise AssertionError("the drop didn't close")
    return Awarded(drop, people[-1], people[:-1])


async def superuser_sql(admin_url: str, statement: str, params: dict[str, Any] | None = None) -> None:
    """Run one statement as the superuser with the triggers off (the guards forbid what a test fakes)."""
    engine = create_async_engine(admin_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            await conn.execute(text(statement), params or {})
    finally:
        await engine.dispose()


async def deadline_passed(admin_url: str, drop_id: uuid.UUID) -> None:
    """The award's 14 days are over (its deadline 1 s ago)."""
    await superuser_sql(
        admin_url,
        "UPDATE awards SET claim_deadline = clock_timestamp() - interval '1 second' WHERE drop_id = :d",
        {"d": drop_id},
    )


async def attempts_back(admin_url: str, drop_id: uuid.UUID, by: timedelta) -> None:
    """Every logged call of the claim (and its round's start) happened `by` earlier."""
    await superuser_sql(
        admin_url,
        "UPDATE claim_contact_attempts SET attempted_at = attempted_at - CAST(:by AS interval) "
        "WHERE drop_id = :d",
        {"d": drop_id, "by": by},
    )
    await superuser_sql(
        admin_url,
        "UPDATE prize_claims SET round_started_at = round_started_at - CAST(:by AS interval) "
        "WHERE drop_id = :d",
        {"d": drop_id, "by": by},
    )


async def finished_back(admin_url: str, drop_id: uuid.UUID, by: timedelta) -> None:
    """The claim ended (DELIVERED / FORFEITED) `by` earlier."""
    await superuser_sql(
        admin_url,
        "UPDATE prize_claims SET finished_at = finished_at - CAST(:by AS interval), "
        "delivered_at = delivered_at - CAST(:by AS interval) WHERE drop_id = :d",
        {"d": drop_id, "by": by},
    )


# ---------------------------------------------------------------- the rig and the calls
PHONE = "+251911223344"
OTHER = "+251722334455"
SLOT = {"at": "2026-12-01T10:00:00.000Z", "place": "Bole, near the bank"}
PROOF = {"photoUrl": "https://cdn.example/proof.jpg", "idChecked": True}


@asynccontextmanager
async def claims_rig(
    clean_db: DbUrls, keys: KeySet, redis_url: str, **overrides: Any
) -> AsyncIterator[ApiRig]:
    """The API with paid bidding ON (bids cost ETB), no bid or claim rate limits in the way."""
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=10, max_overflow=0)
    settings: dict[str, Any] = {
        "rate_limit_bid_interval_ms": 1,
        "rate_limit_bid_user_count": 1000,
        "rate_limit_claims_count": 1000,
        "support_phone": "+251 11 000 0000",
        **overrides,
    }
    api, lifespan = await start_api(engine, keys, clean_db, redis_url, **settings)
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


async def claim(
    rig: ApiRig, won: Awarded, phone: str = PHONE, *, name: str | None = None, **kw: Any
) -> httpx.Response:
    """`POST …/claim`; `name` is the typed `recipientName` (B23d), left out when None."""
    body: dict[str, Any] = {"contactPhone": phone}
    if name is not None:
        body["recipientName"] = name
    return await rig.client.post(won.url("/claim"), json=body, headers=won.winner.headers(**kw))


async def as_phone_account(rig: ApiRig, won: Awarded) -> None:
    """The winner as an account made by phone (B16c): no KYC name, no telebirr open id."""
    async with rig.engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET display_name = NULL, telebirr_open_id = NULL WHERE id = :u"),
            {"u": won.winner.user_id},
        )


async def callback(rig: ApiRig, won: Awarded) -> httpx.Response:
    return await rig.client.post(won.url("/callback"), headers=won.winner.headers())


async def photo_consent(
    rig: ApiRig, won: Awarded, show: bool, *, who: Bidder | None = None, key: uuid.UUID | None = None
) -> httpx.Response:
    """B23c: `PUT …/photo-consent {show}`, as the winner unless `who` is given."""
    bidder = who or won.winner
    return await rig.client.put(won.url("/photo-consent"), json={"show": show}, headers=bidder.headers(key))


async def attempt_raw(
    rig: ApiRig, won: Awarded, outcome: str, role: str = "OPS", **body: Any
) -> httpx.Response:
    return await rig.client.post(
        f"/v1/admin/claims/{won.drop_id}/attempts",
        json={"outcome": outcome, **body},
        headers=rig.admin_headers(role),
    )


async def attempt(rig: ApiRig, won: Awarded, outcome: str, role: str = "OPS") -> dict[str, Any]:
    resp = await attempt_raw(rig, won, outcome, role)
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


async def patch_raw(rig: ApiRig, won: Awarded, body: dict[str, Any], role: str = "OPS") -> httpx.Response:
    return await rig.client.patch(
        f"/v1/admin/claims/{won.drop_id}", json=body, headers=rig.admin_headers(role)
    )


async def patch(rig: ApiRig, won: Awarded, body: dict[str, Any]) -> dict[str, Any]:
    resp = await patch_raw(rig, won, body)
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


async def counts(engine: AsyncEngine, *tables: str) -> dict[str, int]:
    names = tables or ("prize_claims", "audit_log", "idempotency_keys", "admin_idempotency_keys",
                       "notifications", "claim_contact_attempts")  # fmt: skip
    out: dict[str, int] = {}
    async with engine.connect() as conn:
        for name in names:
            out[name] = int((await conn.execute(text(f"SELECT count(*) FROM {name}"))).scalar_one())
    return out


async def claim_audit(engine: AsyncEngine, drop_id: uuid.UUID) -> list[Any]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT actor_type, actor_id, action, data FROM audit_log "
                "WHERE entity = 'claim' AND entity_id = :d ORDER BY id"
            ),
            {"d": drop_id},
        )
        return list(rows)
