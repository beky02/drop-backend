"""Migration 0004 guards (B06 plan §2.2), exercised as the app role.

- `bid_attempts`: the stored answer (request hash, status, body) is all or nothing; an accepted attempt
  answered 201 and a rejected one didn't; the table is still append-only.
- `bids_free_token_flag`: a FREE_TOKEN bid needs `FREE_TOKENS_ENABLED` (ADR-009 amendment), checked by the
  database, whatever the app read. Since B18a (migration 0013) that flag can never be ON, so every FREE_TOKEN
  bid is refused, as the app role and as the migrator.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.shared.db import FLAG_OFF_SQLSTATE, db_now_ms, sqlstate_of, tx
from app.shared.ids import uuid7
from tests._db import insert_user
from tests._drops import insert_drop, insert_product

pytestmark = pytest.mark.slow

HASH = hashlib.sha256(b"x").digest()


async def _attempt(conn: AsyncConnection, user: str, **cols: object) -> None:
    values = {
        "id": uuid7(),
        "d": uuid7(),
        "u": user,
        "k": str(uuid.uuid4()),
        "outcome": "REJECTED",
        "reason": "TOO_LATE",
        "h": HASH,
        "s": 409,
        "b": json.dumps({"code": "TOO_LATE"}),
    } | cols
    await conn.execute(
        text(
            "INSERT INTO bid_attempts (id, drop_id, user_id, idempotency_key, outcome, reason, received_at, "
            "decided_at, request_hash, status_code, response_json) VALUES (:id, :d, :u, :k, :outcome, "
            ":reason, clock_timestamp(), clock_timestamp(), :h, :s, CAST(:b AS jsonb))"
        ),
        values,
    )


async def test_rejected_attempt_with_its_answer_is_accepted(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        user = await insert_user(conn)
        await _attempt(conn, user)
        count = (await conn.execute(text("SELECT count(*) FROM bid_attempts"))).scalar_one()
    assert count == 1


@pytest.mark.parametrize(
    "missing", [{"h": None}, {"s": None}, {"b": None}, {"h": None, "s": None}, {"s": None, "b": None}]
)
async def test_stored_answer_is_all_or_nothing(app_engine: AsyncEngine, missing: dict[str, object]) -> None:
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            user = await insert_user(conn)
            await _attempt(conn, user, **missing)
    assert sqlstate_of(err.value) == "23514"  # check_violation: bid_attempts_stored_answer


async def test_attempt_without_an_answer_is_still_allowed(app_engine: AsyncEngine) -> None:
    """Rows written before 0004 have no stored answer; the CHECK only asks for all three or none."""
    async with tx(app_engine) as conn:
        user = await insert_user(conn)
        await _attempt(conn, user, h=None, s=None, b=None)


@pytest.mark.parametrize("status", [201, 200, 422])
async def test_rejected_attempt_must_not_say_201(app_engine: AsyncEngine, status: int) -> None:
    if status != 201:  # only 201 is reserved for ACCEPTED; other statuses are the app's business
        async with tx(app_engine) as conn:
            user = await insert_user(conn)
            await _attempt(conn, user, s=status)
        return
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            user = await insert_user(conn)
            await _attempt(conn, user, s=201)
    assert sqlstate_of(err.value) == "23514"


async def test_bid_attempts_still_append_only(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        user = await insert_user(conn)
        await _attempt(conn, user)
    for sql in ("UPDATE bid_attempts SET status_code = 409", "DELETE FROM bid_attempts"):
        with pytest.raises(DBAPIError) as err:
            async with tx(app_engine) as conn:
                await conn.execute(text(sql))
        assert sqlstate_of(err.value) in ("42501", "P0001")  # no privilege / forbid_mutation


async def _token_bid(conn: AsyncConnection) -> None:
    """A FREE_TOKEN bid row straight into `bids` (no ledger entry: tokens move no money)."""
    product = await insert_product(conn)
    drop, _ = await insert_drop(conn, product, status="SCHEDULED", entry_fee_santim=0)
    user = await insert_user(conn)
    now = await db_now_ms(conn)
    token = uuid7()
    await conn.execute(
        text("INSERT INTO free_tokens (id, user_id, granted_at, expires_at) VALUES (:id, :u, :now, :exp)"),
        {"id": token, "u": user, "now": now, "exp": now + timedelta(days=30)},
    )
    await conn.execute(
        text(
            "INSERT INTO bids (id, drop_id, seq, user_id, handle, bid_number, fee_santim, paid_with, "
            "free_token_id, accepted_at, deadline_after, prev_hash, hash) VALUES (:id, :d, 1, :u, 'Tok_1', "
            "1, 200, 'FREE_TOKEN', :t, :now, :dl, :h, :h)"
        ),
        {
            "id": uuid7(),
            "d": drop,
            "u": user,
            "t": token,
            "now": now,
            "dl": now + timedelta(minutes=5),
            "h": HASH,
        },
    )


async def test_free_token_bid_refused_while_flag_off(app_engine: AsyncEngine) -> None:
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await _token_bid(conn)
    assert sqlstate_of(err.value) == FLAG_OFF_SQLSTATE


async def test_free_token_bid_always_refused(migrator_engine: AsyncEngine) -> None:
    """B18a criterion 2: the flag can't be turned on (0013), so not even the migrator inserts a token bid."""
    with pytest.raises(IntegrityError, match="feature_flags_free_tokens_locked"):
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text("UPDATE feature_flags SET enabled = true WHERE key = 'FREE_TOKENS_ENABLED'")
            )
    with pytest.raises(DBAPIError) as err:
        async with migrator_engine.begin() as conn:
            await _token_bid(conn)
    assert sqlstate_of(err.value) == FLAG_OFF_SQLSTATE
