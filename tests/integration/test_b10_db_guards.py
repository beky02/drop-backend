"""B10: migration 0011's guards, as the app role (and the read-only role). The API never tries these; the
database refuses them anyway (criterion 2's backstop, criterion 4's read rule and the 90-day purge)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.shared.db import FLAG_OFF_SQLSTATE, create_engine
from tests._api import ApiRig
from tests._claims import (
    PROOF,
    SLOT,
    Awarded,
    attempt,
    awarded_drop,
    claim,
    claims_rig,
    finished_back,
    patch,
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
    awarded = await awarded_drop(rig, losers=0)
    assert (await claim(rig, awarded)).status_code == 200
    return awarded


async def _app_sql(rig: ApiRig, statement: str, params: dict[str, Any]) -> None:
    async with rig.engine.begin() as conn:
        await conn.execute(text(statement), params)


async def _refused(rig: ApiRig, statement: str, params: dict[str, Any], sqlstate: str = "23514") -> None:
    with pytest.raises(DBAPIError) as caught:
        await _app_sql(rig, statement, params)
    assert getattr(caught.value.orig, "sqlstate", None) == sqlstate, caught.value


# ---------------------------------------------------------------- prize_claims_guard (criterion 2 backstop)
@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("DETAILS_CONFIRMED", "DELIVERY_AGREED"),
        ("DETAILS_CONFIRMED", "OUT_FOR_DELIVERY"),
        ("DETAILS_CONFIRMED", "DELIVERED"),
        ("DETAILS_CONFIRMED", "CALLBACK_REQUESTED"),
        ("CALLING", "OUT_FOR_DELIVERY"),
        ("CALLING", "DETAILS_CONFIRMED"),
        ("UNREACHABLE", "DELIVERY_AGREED"),
        ("DELIVERY_AGREED", "CALLING"),
        ("DELIVERY_AGREED", "DELIVERED"),
        ("OUT_FOR_DELIVERY", "CALLING"),
    ],
)
async def test_claim_status_guard(
    rig: ApiRig, won: Awarded, clean_db: DbUrls, start: str, target: str
) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)  # the status guard decides, not the flag
    if start == "CALLING":
        await attempt(rig, won, "REACHED")
    if start == "UNREACHABLE":
        await attempt(rig, won, "WRONG_NUMBER")
    if start in ("DELIVERY_AGREED", "OUT_FOR_DELIVERY"):
        await attempt(rig, won, "REACHED")
        await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    if start == "OUT_FOR_DELIVERY":
        async with rig.engine.begin() as conn:
            await conn.execute(
                text("UPDATE prize_claims SET status = 'OUT_FOR_DELIVERY' WHERE drop_id = :d"),
                {"d": won.drop_id},
            )
    await _refused(
        rig,
        "UPDATE prize_claims SET status = :s, delivered_at = clock_timestamp(), proof = '{}'::jsonb, "
        "finished_at = CASE WHEN :s IN ('DELIVERED','FORFEITED') THEN clock_timestamp() END "
        "WHERE drop_id = :d",
        {"s": target, "d": won.drop_id},
    )


@pytest.mark.parametrize(
    ("column", "value"),
    [("recipient_name", "'Someone Else'"), ("round_started_at", "round_started_at - interval '1 hour'")],
)
async def test_claim_columns_that_never_change(rig: ApiRig, won: Awarded, column: str, value: str) -> None:
    await _refused(rig, f"UPDATE prize_claims SET {column} = {value} WHERE drop_id = :d", {"d": won.drop_id})


async def test_a_claim_starts_details_confirmed(rig: ApiRig) -> None:
    other = await awarded_drop(rig, losers=0, prefix="Raw")
    await _refused(
        rig,
        "INSERT INTO prize_claims (drop_id, recipient_name, contact_phone, status, round_started_at) "
        "VALUES (:d, 'X', '+251911000000', 'DELIVERED', clock_timestamp())",
        {"d": other.drop_id},
    )


async def test_phone_frozen_once_delivery_agreed(rig: ApiRig, won: Awarded) -> None:
    await attempt(rig, won, "REACHED")
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await _refused(
        rig, "UPDATE prize_claims SET contact_phone = '+251911000001' WHERE drop_id = :d", {"d": won.drop_id}
    )


async def test_phone_must_be_e164(rig: ApiRig, won: Awarded) -> None:
    await _refused(
        rig, "UPDATE prize_claims SET contact_phone = '0911000001' WHERE drop_id = :d", {"d": won.drop_id}
    )


async def test_app_role_cannot_delete_a_claim(rig: ApiRig, won: Awarded) -> None:
    await _refused(rig, "DELETE FROM prize_claims WHERE drop_id = :d", {"d": won.drop_id}, sqlstate="42501")


async def _deliver(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    await attempt(rig, won, "REACHED")
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
    await patch(rig, won, {"status": "DELIVERED", "proof": PROOF})


_PURGE = (
    "UPDATE prize_claims SET contact_phone = NULL, contact_purged_at = clock_timestamp(), "
    "agreed_slot = agreed_slot || jsonb_build_object('place', NULL) WHERE drop_id = :d"
)


async def test_purge_refused_before_90_days(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await _refused(rig, _PURGE, {"d": won.drop_id})  # not ended
    await _deliver(rig, won, clean_db)
    await finished_back(clean_db.admin, won.drop_id, timedelta(days=89, hours=23))
    await _refused(rig, _PURGE, {"d": won.drop_id})  # ended < 90 days ago
    await finished_back(clean_db.admin, won.drop_id, timedelta(hours=2))
    await _app_sql(rig, _PURGE, {"d": won.drop_id})  # now it may go


async def test_an_ended_claim_changes_only_by_the_purge(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await _deliver(rig, won, clean_db)
    await _refused(
        rig, "UPDATE prize_claims SET agreed_slot = '{}'::jsonb WHERE drop_id = :d", {"d": won.drop_id}
    )
    await _refused(rig, "UPDATE prize_claims SET proof = '{}'::jsonb WHERE drop_id = :d", {"d": won.drop_id})
    await _refused(rig, "UPDATE prize_claims SET status = 'FORFEITED' WHERE drop_id = :d", {"d": won.drop_id})


# ---------------------------------------------------------------- awards_guard
@pytest.mark.parametrize(
    ("statement", "label"),
    [
        ("UPDATE awards SET fulfilment_status = 'FULFILLED' WHERE drop_id = :d", "skip CLAIMED"),
        ("UPDATE awards SET fulfilment_status = 'SHIPPED' WHERE drop_id = :d", "unknown status"),
        (
            "UPDATE awards SET claim_deadline = claim_deadline + interval '1 day' WHERE drop_id = :d",
            "deadline",
        ),
        (
            "UPDATE awards SET winner_user_id = (SELECT u.id FROM users u "
            "WHERE u.id <> awards.winner_user_id LIMIT 1) WHERE drop_id = :d",
            "winner",
        ),
    ],
)
async def test_award_status_guard(rig: ApiRig, statement: str, label: str) -> None:
    fresh = await awarded_drop(rig, losers=1, prefix="Award")
    with pytest.raises(DBAPIError):
        await _app_sql(rig, statement, {"d": fresh.drop_id})


async def test_award_back_to_unclaimed_refused(rig: ApiRig, won: Awarded) -> None:
    await _refused(
        rig, "UPDATE awards SET fulfilment_status = 'UNCLAIMED' WHERE drop_id = :d", {"d": won.drop_id}
    )


# ---------------------------------------------------------------- criterion 4: the read-only role
async def test_readonly_role_cannot_select_contact_phone(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    """Criterion 4 and the security review (H1, M1, L3, L4): what drop_readonly can't read."""
    hidden = [
        ("prize_claims", "contact_phone"),
        ("prize_claims", "agreed_slot"),
        ("prize_claims", "recipient_name"),
        ("prize_claims", "proof"),
        ("prize_claims", "name_typed"),  # 0017 (B23d): no grant (plan D13)
        ("prize_claims", "confirmed_at"),
        ("prize_claims", "*"),
        ("claim_contact_attempts", "note"),
        ("admin_idempotency_keys", "response_json"),
        ("admin_idempotency_keys", "request_hash"),
        ("idempotency_keys", "request_hash"),  # a claim's is a hash of the contact phone
    ]
    engine = create_engine(clean_db.readonly, pool_size=1, max_overflow=0)
    try:
        for table, column in hidden:
            with pytest.raises(DBAPIError) as caught:
                async with engine.connect() as conn:
                    await conn.execute(text(f"SELECT {column} FROM {table}"))
            assert getattr(caught.value.orig, "sqlstate", None) == "42501", (table, column)
        async with engine.connect() as conn:
            row = (await conn.execute(text("SELECT drop_id, status, finished_at FROM prize_claims"))).one()
            await conn.execute(
                text("SELECT admin_id, key, status_code, created_at FROM admin_idempotency_keys")
            )
            await conn.execute(
                text("SELECT id, drop_id, agent_id, attempted_at, outcome FROM claim_contact_attempts")
            )
        assert row.drop_id == won.drop_id and row.status == "DETAILS_CONFIRMED"
    finally:
        await engine.dispose()


# ---------------------------------------------------------------- notifications
async def test_notification_rows_only_move_forward(rig: ApiRig, won: Awarded) -> None:
    await attempt(rig, won, "WRONG_NUMBER")  # queues CLAIM_UNREACHABLE (SMS)
    async with rig.engine.begin() as conn:
        await conn.execute(
            text("UPDATE notifications SET status = 'SENT', sent_at = clock_timestamp() WHERE drop_id = :d"),
            {"d": won.drop_id},
        )
    await _refused(
        rig,
        "UPDATE notifications SET status = 'PENDING', sent_at = NULL WHERE drop_id = :d",
        {"d": won.drop_id},
    )
    await _refused(rig, "DELETE FROM notifications WHERE drop_id = :d", {"d": won.drop_id}, sqlstate="42501")


async def test_notification_cursor_never_goes_back(rig: ApiRig) -> None:
    await _app_sql(rig, "UPDATE notification_cursor SET outbox_id = 5", {})
    await _refused(rig, "UPDATE notification_cursor SET outbox_id = 4", {})


async def test_out_for_delivery_needs_the_flag_in_the_database(rig: ApiRig, won: Awarded) -> None:
    """Plan D16 / ADR-009: the flag is enforced by 0011's trigger, not only by the route."""
    await attempt(rig, won, "REACHED")
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await _refused(
        rig,
        "UPDATE prize_claims SET status = 'OUT_FOR_DELIVERY' WHERE drop_id = :d",
        {"d": won.drop_id},
        sqlstate=FLAG_OFF_SQLSTATE,
    )


@pytest.mark.parametrize("column", ["finished_at", "delivered_at"])
async def test_a_claim_ends_at_the_database_clock(
    rig: ApiRig, won: Awarded, clean_db: DbUrls, column: str
) -> None:
    """Security review L1: the 90 days count from a time the app can't choose."""
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    await attempt(rig, won, "REACHED")
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
    other = "delivered_at" if column == "finished_at" else "finished_at"
    await _refused(
        rig,
        f"UPDATE prize_claims SET status = 'DELIVERED', proof = '{{}}'::jsonb, {other} = clock_timestamp(), "
        f"{column} = clock_timestamp() - interval '100 days' WHERE drop_id = :d",
        {"d": won.drop_id},
    )
