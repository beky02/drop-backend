"""B18a, paid bids only (request 018, O36), against the database: `FREE_TOKENS_ENABLED` can't be switched on
(criterion 3, D1 = A), and a user who still holds token rows sees `freeTokens: 0` on `GET /me`, `GET /wallet`
and every WS `you`, while the compliance CSV's `free_tokens` rows stay, always 0 (criterion 4, D3 = B)."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.outbox import user_topic
from tests._api import ApiRig
from tests._bidders import grant_tokens, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests._public_log import log_rig
from tools.dev_flags import FLAG_KEYS, LOCKED_OFF

pytestmark = pytest.mark.slow

FLAG = "SELECT enabled FROM feature_flags WHERE key = 'FREE_TOKENS_ENABLED'"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


# ------------------------------------------------------------------ criterion 3: the flag is locked OFF
@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE feature_flags SET enabled = true WHERE key = 'FREE_TOKENS_ENABLED'",
        "INSERT INTO feature_flags (key, enabled) VALUES ('FREE_TOKENS_ENABLED', true) "
        "ON CONFLICT (key) DO UPDATE SET enabled = EXCLUDED.enabled",
    ],
)
async def test_flag_cannot_be_turned_on(migrator_engine: AsyncEngine, sql: str) -> None:
    """Migration 0013: not even the migrator turns it on (only a new migration could)."""
    with pytest.raises(IntegrityError, match="feature_flags_free_tokens_locked"):
        async with migrator_engine.begin() as conn:
            await conn.execute(text(sql))
    async with migrator_engine.connect() as conn:
        assert (await conn.execute(text(FLAG))).scalar_one() is False


async def test_dev_flags_refuses_the_key(clean_db: DbUrls) -> None:
    with pytest.raises(ValueError, match="locked OFF for good"):
        await set_test_flags(clean_db, **{LOCKED_OFF: True})


async def test_flags_on_switches_the_other_three(clean_db: DbUrls, migrator_engine: AsyncEngine) -> None:
    """`make flags-on` (every key in `FLAG_KEYS`) works, and leaves the locked one OFF."""
    assert set(FLAG_KEYS) == {"TOPUP_ENABLED", "PAID_BIDDING_ENABLED", "PRIZE_FULFILLMENT_ENABLED"}
    await set_test_flags(clean_db, **dict.fromkeys(FLAG_KEYS, True))
    async with migrator_engine.connect() as conn:
        rows: dict[str, bool] = {
            str(k): bool(e) for k, e in await conn.execute(text("SELECT key, enabled FROM feature_flags"))
        }
    assert rows == {**dict.fromkeys(FLAG_KEYS, True), LOCKED_OFF: False}


# ------------------------------------------------------------------ criterion 4: the fixed zeros
async def test_me_wallet_and_you_say_zero(rig: ApiRig) -> None:
    """A user holding unused token rows (data from before B18a): `freeTokens` is 0 everywhere."""
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await grant_tokens(rig.engine, a.user_id, 3)
    auth = {"Authorization": f"Bearer {a.token}"}
    me = await rig.client.get("/v1/me", headers=auth)
    wallet = await rig.client.get("/v1/wallet", headers=auth)
    assert (me.status_code, wallet.status_code) == (200, 200)
    assert me.json()["freeTokens"] == wallet.json()["freeTokens"] == 0
    assert (await post_bid(rig.client, a, drop, 1, use_free_token=True)).status_code == 201
    assert (await post_bid(rig.client, b, drop, 1)).status_code == 201  # a is outbid: their `you` follows
    async with rig.engine.connect() as conn:
        payloads = [
            r[0] if isinstance(r[0], dict) else json.loads(r[0])
            for r in await conn.execute(
                text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": user_topic(a.user_id)}
            )
        ]
    assert [(p["type"], p["isLeader"], p["freeTokens"]) for p in payloads] == [
        ("you", True, 0),  # the bidder's, committed with the bid
        ("you", False, 0),  # the outbid user's, after the next bid
    ]


async def test_compliance_csv_token_rows_stay_zero(rig: ApiRig) -> None:
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    await grant_tokens(rig.engine, a.user_id, 2)  # granted this month, before B18a's rules
    async with rig.engine.connect() as conn:
        month = (
            await conn.execute(
                text("SELECT to_char(clock_timestamp() AT TIME ZONE 'Africa/Addis_Ababa', 'YYYY-MM')")
            )
        ).scalar_one()
    resp = await rig.client.get(
        "/v1/admin/reports/compliance", params={"month": month}, headers=rig.admin_headers("COMPLIANCE")
    )
    assert resp.status_code == 200, resp.text
    rows: list[Any] = list(csv.reader(io.StringIO(resp.text, newline="")))
    tokens = {r[1]: r[2] for r in rows if r and r[0] == "free_tokens"}
    assert tokens == {"granted": "0", "used": "0", "expired": "0"}
