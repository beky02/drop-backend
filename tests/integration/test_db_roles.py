"""B03 criterion 2: the app role is INSERT-only on append-only tables (TDD §4, §8.2; CLAUDE.md rule 4)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.ids import uuid7
from tests._db import insert_user

pytestmark = pytest.mark.slow

APPEND_ONLY = (
    "ledger_entries", "bids", "bid_attempts", "payment_events", "audit_log", "idempotency_keys",
    "admin_idempotency_keys", "wallet_returns", "finance_cases", "settlement_items",
    "idempotency_claims",
    "daily_roots", "daily_root_drops",  # B11 (0012): a published root never changes
    "poll_options", "poll_votes",  # B34a (0026): an option never changes, a vote is never changed
)  # fmt: skip
KEYED = ("idempotency_keys", "admin_idempotency_keys", "idempotency_claims")  # no `id` column
KEY_COLUMN = {"daily_roots": "day", "daily_root_drops": "drop_id", "poll_votes": "poll_id"}  # no `id` either
ALL_TABLES = (
    "users", "user_limits", "spend_counters", "products", "drops", "wallets", "ledger_entries",
    "registrations", "free_tokens", "bids", "bid_attempts", "idempotency_keys", "topup_orders",
    "payment_events", "awards", "prize_claims", "claim_contact_attempts", "audit_log", "outbox",
    "feature_flags", "deployment", "auth_sessions", "refresh_tokens", "admin_idempotency_keys",
    "admin_approvals", "wallet_returns", "return_refunds", "finance_cases", "settlement_items",
    "webhook_messages", "idempotency_claims",
    "notifications", "notice_fanouts", "notification_cursor",  # B10 (0011)
    "daily_roots", "daily_root_drops", "support_cases",  # B11 (0012)
    "otp_numbers", "otp_sends", "signup_tokens",  # B16 (0014)
    "inbox_notifications", "inbox_outbid_progress",  # B22a (0019)
    "polls", "poll_options", "poll_votes",  # B34a (0026)
)  # fmt: skip
BY_COLUMN = (  # B09 (0006, 0007): drop_readonly reads these without bodies, references or stored responses
    "payment_events", "topup_orders", "return_refunds", "settlement_items",
    "webhook_messages",  # B09d (0010): without the digest
    # B10 (0011): a claim's status only, an attempt without its note, an admin key without response or hash
    "prize_claims", "claim_contact_attempts", "admin_idempotency_keys",
    "support_cases",  # B11 (0012): a case without its message
    "awards",  # B23c (0022): without the publishable photo URL and the unused delivery / proof (plan D6)
)  # fmt: skip
# B23c (0022, plan D6): the `awards` columns drop_readonly reads (never `public_photo_url`, `delivery` or
# `proof`); B25 fixed this test, which still expected 0011's table grant
READONLY_AWARDS = frozenset(
    {"drop_id", "winner_user_id", "winning_bid_id", "closed_at", "claim_deadline", "fulfilment_status",
     "show_delivery_photo"}
)  # fmt: skip
NOT_READ = (
    "idempotency_claims",  # B09d (0010): drop_readonly reads none of it
    "otp_numbers", "otp_sends", "signup_tokens",  # B16 (0014): hashes of secrets, a number
    "inbox_notifications", "inbox_outbid_progress",  # B22a (0019): nothing drop_readonly runs needs them
    "poll_votes",  # B34a (0026, security review M1): who voted for what, even by timing, never
    "idempotency_keys",  # B34b (0027, security review m1): a vote's key row, timed against the live totals
)  # fmt: skip


def _sqlstate(err: DBAPIError) -> str | None:
    orig = err.orig
    return getattr(orig, "sqlstate", None) or getattr(getattr(orig, "__cause__", None), "sqlstate", None)


async def _insert_ledger_row(engine: AsyncEngine) -> str:
    async with engine.begin() as conn:
        user_id = await insert_user(conn)
        await conn.execute(
            text(
                "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
                "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version) "
                "VALUES (:id, :u, 'TEST_CREDIT', 100, 0, 100, 'TEST', :ref, 'k1', 1)"
            ),
            {"id": str(uuid7()), "u": user_id, "ref": str(uuid7())},
        )
    return user_id


@pytest.mark.parametrize("op", ["UPDATE", "DELETE", "TRUNCATE"])
@pytest.mark.parametrize("table", APPEND_ONLY)
async def test_app_cannot_update_delete_or_truncate_append_only(
    app_engine: AsyncEngine, table: str, op: str
) -> None:
    column = KEY_COLUMN.get(table, "key" if table in KEYED else "id")
    sql = {
        "UPDATE": f"UPDATE {table} SET {column} = {column}",
        "DELETE": f"DELETE FROM {table}",
        "TRUNCATE": f"TRUNCATE {table}",
    }[op]
    with pytest.raises(DBAPIError) as info:
        async with app_engine.begin() as conn:
            await conn.execute(text(sql))
    assert _sqlstate(info.value) == "42501"  # insufficient_privilege
    assert "permission denied" in str(info.value)


async def test_app_cannot_update_ledger_row_that_exists(app_engine: AsyncEngine) -> None:
    await _insert_ledger_row(app_engine)
    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_engine.begin() as conn:
            await conn.execute(text("UPDATE ledger_entries SET amount_santim = 1000000"))


async def test_app_can_insert_and_select_append_only(app_engine: AsyncEngine) -> None:
    await _insert_ledger_row(app_engine)
    async with app_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM ledger_entries"))).scalar_one() == 1


@pytest.mark.parametrize("op", ["UPDATE", "DELETE"])
async def test_append_only_trigger_blocks_owner_too(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, op: str
) -> None:
    await _insert_ledger_row(app_engine)
    sql = "UPDATE ledger_entries SET amount_santim = 100" if op == "UPDATE" else "DELETE FROM ledger_entries"
    with pytest.raises(DBAPIError, match="append-only"):
        async with migrator_engine.begin() as conn:
            await conn.execute(text(sql))


@pytest.mark.parametrize("table", ALL_TABLES)
async def test_readonly_role_cannot_write(readonly_engine: AsyncEngine, table: str) -> None:
    if table not in NOT_READ:
        async with readonly_engine.connect() as conn:
            await conn.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))
    with pytest.raises(DBAPIError, match="permission denied"):
        async with readonly_engine.begin() as conn:
            await conn.execute(text(f"DELETE FROM {table}"))


async def test_app_cannot_change_flags_or_deployment(app_engine: AsyncEngine) -> None:
    for sql in ("UPDATE feature_flags SET enabled = true", "UPDATE deployment SET env = 'dev'"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app_engine.begin() as conn:
                await conn.execute(text(sql))


async def test_every_table_has_explicit_grants(migrator_engine: AsyncEngine) -> None:
    """A future migration that forgets grants (or grants too much) fails here."""
    async with migrator_engine.connect() as conn:
        tables = {
            r[0]
            for r in await conn.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname='public' AND tablename <> 'alembic_version'"
                )
            )
        }
        assert tables == set(ALL_TABLES)
        rows = await conn.execute(
            text(
                "SELECT table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) "
                "FROM information_schema.role_table_grants "
                "WHERE grantee = 'drop_app' AND table_schema='public' "
                "GROUP BY table_name"
            )
        )
        app = {str(t): str(p) for t, p in rows}
        ro_rows = await conn.execute(
            text(
                "SELECT table_name, string_agg(privilege_type, ',') "
                "FROM information_schema.role_table_grants "
                "WHERE grantee = 'drop_readonly' AND table_schema='public' GROUP BY table_name"
            )
        )
        ro = {str(t): str(p) for t, p in ro_rows}
        awards = await conn.execute(
            text(
                "SELECT column_name FROM information_schema.column_privileges "
                "WHERE grantee = 'drop_readonly' AND table_schema = 'public' AND table_name = 'awards' "
                "AND privilege_type = 'SELECT'"
            )
        )
        readonly_awards = {str(c) for (c,) in awards}
    assert ro == dict.fromkeys([t for t in ALL_TABLES if t not in BY_COLUMN + NOT_READ], "SELECT")
    assert readonly_awards == READONLY_AWARDS
    for t in APPEND_ONLY:
        assert app[t] == ("SELECT" if t == "wallet_returns" else "INSERT,SELECT"), t
    assert app["registrations"] == "DELETE,INSERT,SELECT,UPDATE"
    assert app["prize_claims"] == "INSERT,SELECT,UPDATE"  # B10 (0011): the purge sets NULL, never deletes
    assert app["notifications"] == "INSERT,SELECT,UPDATE"  # B10: forward only (trigger), never deleted
    assert app["notice_fanouts"] == "INSERT,SELECT"
    assert app["notification_cursor"] == "SELECT,UPDATE"  # one row, seeded by 0011, forward only
    for t in ("feature_flags", "deployment"):
        assert app[t] == "SELECT", t
    for t in ("auth_sessions", "refresh_tokens"):  # B04: rotation/revocation are UPDATEs; no DELETE
        assert app[t] == "INSERT,SELECT,UPDATE", t
    assert app["admin_approvals"] == "INSERT,SELECT,UPDATE"  # B07: PENDING → APPROVED / EXPIRED; no DELETE
    assert app["return_refunds"] == "SELECT"  # B09g (0008): retired, like wallet_returns
    assert app["webhook_messages"] == "INSERT,SELECT"  # B09d (0010): UPDATE only by column, forward only
    assert app["support_cases"] == "INSERT,SELECT"  # B11 (0012): no handling (UPDATE) before a task adds it
    for t in ("otp_numbers", "signup_tokens"):  # B16 (0014): codes and tokens change, the sweep deletes
        assert app[t] == "DELETE,INSERT,SELECT,UPDATE", t
    assert app["otp_sends"] == "DELETE,INSERT,SELECT"  # B16: kept 24 h for the caps, never changed
    assert app["polls"] == "INSERT,SELECT"  # B34a (0026): UPDATE (status) by column only, forward only
    for t in ("inbox_notifications", "inbox_outbid_progress"):  # B22a (0019): marks, OUTBID moves, the purge
        assert app[t] == "DELETE,INSERT,SELECT,UPDATE", t
    assert set(app) == set(ALL_TABLES)
    assert all("TRUNCATE" not in p and "REFERENCES" not in p and "TRIGGER" not in p for p in app.values())


@pytest.mark.parametrize("column", ["raw_body", "raw_bytes", "*"])
async def test_readonly_cannot_read_payment_bodies(readonly_engine: AsyncEngine, column: str) -> None:
    """B09 plan D11 (rule 11): the gateway's role never reads telebirr bodies (a payer's number)."""
    with pytest.raises(DBAPIError, match="permission denied"):
        async with readonly_engine.connect() as conn:
            await conn.execute(text(f"SELECT {column} FROM payment_events"))
    async with readonly_engine.connect() as conn:  # what invariants and reports need still works
        await conn.execute(
            text(
                "SELECT id, source, signature_valid, merch_order_id, received_at, body_size "
                "FROM payment_events"
            )
        )


@pytest.mark.parametrize("which", ["app", "readonly"])
async def test_roles_cannot_create_temp_tables(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine, which: str
) -> None:
    """A temp table named like a real one would shadow it on a pooled connection (security review S1)."""
    engine = app_engine if which == "app" else readonly_engine
    with pytest.raises(DBAPIError, match="permission denied"):
        async with engine.connect() as conn:
            await conn.execute(text("CREATE TEMP TABLE feature_flags (key text, enabled boolean)"))


async def test_no_role_can_create_in_public(migrator_engine: AsyncEngine) -> None:
    async with migrator_engine.connect() as conn:
        for role in ("drop_app", "drop_readonly"):
            sql = text("SELECT has_schema_privilege(:r, 'public', 'CREATE')")
            assert (await conn.execute(sql, {"r": role})).scalar_one() is False


@pytest.mark.parametrize("table", APPEND_ONLY)
async def test_owner_cannot_truncate_append_only(migrator_engine: AsyncEngine, table: str) -> None:
    with pytest.raises(DBAPIError, match="append-only"):
        async with migrator_engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {table} CASCADE"))


@pytest.mark.usefixtures("paid_flags_on")  # the seed pays entry fees (ADR-009)
async def test_paid_registration_cannot_be_deleted(app_engine: AsyncEngine) -> None:
    """TDD §5.5: leaving is allowed only when no entry fee was paid (money review #6)."""
    from tools.seed import seed

    summary = await seed(app_engine, env="test")
    with pytest.raises(DBAPIError, match="cannot be deleted"):
        async with app_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM registrations WHERE drop_id = :d"), {"d": summary.drops["scheduled"]}
            )
    async with app_engine.begin() as conn:  # an unpaid registration with no bids can be left
        params = {"d": summary.drops["scheduled"], "u": summary.users[2]}
        await conn.execute(text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"), params)
        gone = await conn.execute(
            text("DELETE FROM registrations WHERE drop_id = :d AND user_id = :u"), params
        )
    assert gone.rowcount == 1
