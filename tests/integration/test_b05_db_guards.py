"""Migration 0003 guards (B05 plan §2.2), exercised as the app role.

- `registrations_write_guard`: the key never changes, the entry fee link is set once and must point at this
  user's ENTRY_FEE_DEBIT for this drop and amount, at the drop's own price; a new row starts ACTIVE with no
  bids; counters only grow; a paid row becomes REFUNDED only after its refund, and REFUNDED is final.
- `drops_terms_frozen`: once published, a drop's product, entry fee, ladder, phases and safety stop never
  change, and it never goes back to DRAFT.
- `products`: condition, images and specs CHECKs.
- `drops`: ms-aligned start and registration times, registration opens before the start.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, credit, spend
from app.shared.db import db_now_ms, tx
from tests._db import DbUrls, insert_user
from tests._drops import insert_drop, insert_product

pytestmark = pytest.mark.slow


def _sqlstate(err: DBAPIError) -> str | None:
    orig = err.orig
    return getattr(orig, "sqlstate", None) or getattr(getattr(orig, "__cause__", None), "sqlstate", None)


async def _fund(conn: AsyncConnection, user_id: str, amount: int) -> None:
    await credit(
        conn, uuid.UUID(user_id), Santim(amount), LedgerType.TEST_CREDIT, RefType.TEST, uuid.uuid4(), "fund"
    )


async def _paid_registration(conn: AsyncConnection, drop_id: uuid.UUID, user_id: str, fee: int) -> uuid.UUID:
    """A registration paid exactly as the join does it: insert, spend, link."""
    await conn.execute(
        text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"), {"d": drop_id, "u": user_id}
    )
    paid = await spend(
        conn,
        uuid.UUID(user_id),
        Santim(fee),
        LedgerType.ENTRY_FEE_DEBIT,
        RefType.REGISTRATION,
        drop_id,
        f"entry:{drop_id}",
        await db_now_ms(conn),
    )
    await conn.execute(
        text(
            "UPDATE registrations SET entry_fee_santim = :f, entry_ledger_entry_id = :l "
            "WHERE drop_id = :d AND user_id = :u"
        ),
        {"f": fee, "l": paid.entry.id, "d": drop_id, "u": user_id},
    )
    return paid.entry.id


@pytest.fixture
async def paid_setup(app_engine: AsyncEngine, paid_flags_on: DbUrls) -> dict[str, object]:
    async with tx(app_engine) as conn:
        product = await insert_product(conn)
        drop_a, _ = await insert_drop(conn, product)
        drop_b, _ = await insert_drop(conn, product)
        alice, bob = await insert_user(conn), await insert_user(conn)
        for u in (alice, bob):
            await _fund(conn, u, 10_000)
        alice_entry = await _paid_registration(conn, drop_a, alice, 1000)
        bob_entry = await _paid_registration(conn, drop_a, bob, 1000)
    return {"drop_a": drop_a, "drop_b": drop_b, "alice": alice, "bob": bob, "alice_entry": alice_entry,
            "bob_entry": bob_entry}  # fmt: skip


async def _refused(engine: AsyncEngine, sql: str, params: dict[str, object]) -> DBAPIError:
    with pytest.raises(DBAPIError) as info:
        async with tx(engine) as conn:
            await conn.execute(text(sql), params)
    return info.value


async def test_paid_registration_join_path_is_allowed(paid_setup: dict[str, object]) -> None:
    assert paid_setup["alice_entry"] != paid_setup["bob_entry"]


@pytest.mark.parametrize(
    ("sql", "match"),
    [
        ("UPDATE registrations SET entry_ledger_entry_id = :other WHERE drop_id = :d AND user_id = :u",
         "rewrite refused"),
        ("UPDATE registrations SET entry_fee_santim = 500 WHERE drop_id = :d AND user_id = :u",
         "rewrite refused"),
        ("UPDATE registrations SET entry_fee_santim = 0, entry_ledger_entry_id = NULL "
         "WHERE drop_id = :d AND user_id = :u", "rewrite refused"),
        ("UPDATE registrations SET registered_at = registered_at - interval '1 day' "
         "WHERE drop_id = :d AND user_id = :u", "rewrite refused"),
        ("UPDATE registrations SET drop_id = :d2 WHERE drop_id = :d AND user_id = :u", "rewrite refused"),
    ],
    ids=["relink", "fee_changed", "fee_cleared", "registered_at", "moved_drop"],
)  # fmt: skip
async def test_paid_registration_cannot_be_rewritten(
    app_engine: AsyncEngine, paid_setup: dict[str, object], sql: str, match: str
) -> None:
    params = {"d": paid_setup["drop_a"], "u": paid_setup["alice"], "other": paid_setup["bob_entry"],
              "d2": paid_setup["drop_b"]}  # fmt: skip
    err = await _refused(app_engine, sql, params)
    assert _sqlstate(err) == "23514" and match in str(err)


async def test_entry_link_must_be_own_debit_for_this_drop(
    app_engine: AsyncEngine, paid_setup: dict[str, object]
) -> None:
    """A free registration can't be "paid" by pointing it at someone else's (or another drop's) debit."""
    async with tx(app_engine) as conn:
        await conn.execute(
            text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"),
            {"d": paid_setup["drop_b"], "u": paid_setup["alice"]},
        )
    for entry in (paid_setup["bob_entry"], paid_setup["alice_entry"]):  # bob's; alice's but for drop A
        err = await _refused(
            app_engine,
            "UPDATE registrations SET entry_fee_santim = 1000, entry_ledger_entry_id = :l "
            "WHERE drop_id = :d AND user_id = :u",
            {"l": entry, "d": paid_setup["drop_b"], "u": paid_setup["alice"]},
        )
        assert "linked to this user" in str(err)
    err = await _refused(  # and an INSERT with a borrowed link is refused too
        app_engine,
        "INSERT INTO registrations (drop_id, user_id, entry_fee_santim, entry_ledger_entry_id) "
        "VALUES (:d, :u, 1000, :l)",
        {"d": paid_setup["drop_b"], "u": paid_setup["bob"], "l": paid_setup["alice_entry"]},
    )
    assert "linked to this user" in str(err)


async def test_counters_only_grow_and_refunded_is_final(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, paid_setup: dict[str, object]
) -> None:
    key = {"d": paid_setup["drop_a"], "u": paid_setup["alice"]}
    async with tx(app_engine) as conn:  # growing is fine (B06 does this on every bid)
        await conn.execute(
            text(
                "UPDATE registrations SET bids_used = 2, spent_santim = 500 "
                "WHERE drop_id = :d AND user_id = :u"
            ),
            key,
        )
    for sql in (
        "UPDATE registrations SET bids_used = 1 WHERE drop_id = :d AND user_id = :u",
        "UPDATE registrations SET spent_santim = 0 WHERE drop_id = :d AND user_id = :u",
    ):
        assert "rewrite refused" in str(await _refused(app_engine, sql, key))
    to_refunded = "UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u"
    err = await _refused(app_engine, to_refunded, key)  # paid, but the entry fee wasn't refunded yet
    assert "only after its entry fee refund" in str(err)
    async with tx(app_engine) as conn:  # what B07's cancel does: refund first, then mark
        # B25d (0024): a refund is booked only for a cancelled drop
        await conn.execute(text("UPDATE drops SET status = 'CANCELLED' WHERE id = :d"), {"d": key["d"]})
        entry = paid_setup["alice_entry"]
        assert isinstance(entry, uuid.UUID)
        await credit(conn, uuid.UUID(str(paid_setup["alice"])), Santim(1000), LedgerType.ENTRY_FEE_REFUND,
                     RefType.REGISTRATION, paid_setup["drop_a"], f"refund:{entry}", reverses=entry)  # type: ignore[arg-type]  # fmt: skip
        await conn.execute(text(to_refunded), key)
    err = await _refused(
        app_engine, "UPDATE registrations SET status = 'ACTIVE' WHERE drop_id = :d AND user_id = :u", key
    )
    assert "rewrite refused" in str(err)


@pytest.mark.parametrize(
    ("columns", "values"),
    [("status", "'REFUNDED'"), ("bids_used", "1"), ("spent_santim", "200")],
)
async def test_new_registration_starts_active_with_no_bids(
    app_engine: AsyncEngine, paid_setup: dict[str, object], columns: str, values: str
) -> None:
    err = await _refused(
        app_engine,
        f"INSERT INTO registrations (drop_id, user_id, {columns}) VALUES (:d, :u, {values})",
        {"d": paid_setup["drop_b"], "u": paid_setup["alice"]},
    )
    assert "starts ACTIVE with no bids" in str(err)


async def test_entry_link_amount_and_drop_price_must_match(
    app_engine: AsyncEngine, paid_setup: dict[str, object]
) -> None:
    """Money review L7 and M1: alice's own debit for drop B, but for another amount than she claims, or at a
    price that isn't drop B's."""
    drop_b, alice = paid_setup["drop_b"], str(paid_setup["alice"])
    async with tx(app_engine) as conn:
        await conn.execute(
            text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"), {"d": drop_b, "u": alice}
        )
        assert isinstance(drop_b, uuid.UUID)
        now = await db_now_ms(conn)
        fee = Santim(500)
        cheap = await spend(
            conn,
            uuid.UUID(alice),
            fee,
            LedgerType.ENTRY_FEE_DEBIT,
            RefType.REGISTRATION,
            drop_b,
            f"entry:{drop_b}",
            now,
        )
    link = (
        "UPDATE registrations SET entry_fee_santim = :fee, entry_ledger_entry_id = :l "
        "WHERE drop_id = :d AND user_id = :u"
    )
    for claimed in (1000, 500):  # 1000: the debit was 500; 500: matches the debit, but drop B costs 1000
        err = await _refused(app_engine, link, {"fee": claimed, "l": cheap.entry.id, "d": drop_b, "u": alice})
        assert "entry fee must be the drop's" in str(err), claimed


@pytest.mark.parametrize(
    "change",
    [
        "entry_fee_santim = 2000",
        "fee_ladder_santim = '{200,300}'",
        'phases = \'[{"from_s": 0, "reset_s": 60}]\'',
        "max_duration_s = 3600",
        "status = 'DRAFT'",
    ],
)
async def test_published_drop_terms_are_frozen(app_engine: AsyncEngine, change: str) -> None:
    async with tx(app_engine) as conn:
        product = await insert_product(conn)
        draft, _ = await insert_drop(conn, product, status="DRAFT")
        published, _ = await insert_drop(conn, product, status="SCHEDULED")
        await conn.execute(text(f"UPDATE drops SET {change} WHERE id = :d"), {"d": draft})
    err = await _refused(app_engine, f"UPDATE drops SET {change} WHERE id = :d", {"d": published})
    # B07: back to DRAFT isn't a lifecycle transition either; that guard (0005) fires first (by trigger name)
    expected = "not a lifecycle transition" if change.startswith("status") else "keeps its terms"
    assert expected in str(err)


async def test_published_drop_status_and_times_stay_writable(app_engine: AsyncEngine) -> None:
    """The engine (B07) moves status, deadlines and counters; the times are left writable on purpose."""
    async with tx(app_engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, status="SCHEDULED")
        await conn.execute(
            text(
                "UPDATE drops SET status = 'LIVE', started_at = start_at, "
                "deadline_at = start_at + interval '5 min', min_registrations = 3 WHERE id = :d"
            ),
            {"d": drop},
        )


@pytest.mark.parametrize(
    ("kwargs", "constraint"),
    [
        ({"condition": "LIKE_NEW"}, "products_condition_valid"),
        ({"images": ["ftp://x/y.png"]}, "products_images_valid"),
        ({"images": ["https://x/a b.png"]}, "products_images_valid"),
        ({"images": [f"https://x/{i}.png" for i in range(11)]}, "products_images_valid"),
        ({"specs": {"storage": 128}}, "products_specs_flat_strings"),
        ({"specs": {"nested": {"a": "b"}}}, "products_specs_flat_strings"),
    ],
    ids=["condition", "scheme", "space", "eleven_images", "number_spec", "nested_spec"],
)
async def test_product_checks(app_engine: AsyncEngine, kwargs: dict[str, object], constraint: str) -> None:
    with pytest.raises(DBAPIError) as info:
        async with tx(app_engine) as conn:
            await insert_product(conn, **kwargs)  # type: ignore[arg-type]
    assert _sqlstate(info.value) == "23514" and constraint in str(info.value)


async def test_product_without_images_is_allowed_in_the_db(app_engine: AsyncEngine) -> None:
    """The DB allows it (dev rows from before 0003); create/publish refuse such a product (plan D5)."""
    async with tx(app_engine) as conn:
        await insert_product(conn, images=[])


@pytest.mark.parametrize(
    ("start_ms_offset", "opens_before", "constraint"),
    [
        # opens stays ms-aligned (start - 1 day - 0.5 ms), so only the start CHECK fires
        (timedelta(microseconds=500), timedelta(days=1, microseconds=500), "drops_start_at_ms"),
        (timedelta(0), timedelta(days=1, microseconds=500), "drops_registration_opens_at_ms"),
        (timedelta(0), timedelta(0), "drops_registration_before_start"),
        (timedelta(0), -timedelta(hours=1), "drops_registration_before_start"),
    ],
    ids=["start_not_ms", "opens_not_ms", "opens_at_start", "opens_after_start"],
)
async def test_drop_time_checks(
    app_engine: AsyncEngine, start_ms_offset: timedelta, opens_before: timedelta, constraint: str
) -> None:
    with pytest.raises(DBAPIError) as info:
        async with tx(app_engine) as conn:
            product = await insert_product(conn)
            start = await db_now_ms(conn) + timedelta(hours=2) + start_ms_offset
            await insert_drop(conn, product, start_at=start, opens_before_start=opens_before)
    assert _sqlstate(info.value) == "23514" and constraint in str(info.value)
