"""B09g criterion 8: migration 0008 destroys nothing and loses nothing, up or down."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

ORDER = (
    "INSERT INTO topup_orders (id, user_id, amount_santim, status, refunded_santim, credit_outcome) "
    "VALUES (gen_random_uuid(), gen_random_uuid(), 1000, 'PAID', {refunded}, '{outcome}')"
)
RETURN_DATA = {
    "wallet_returns": "INSERT INTO wallet_returns (id, user_id, amount_santim) "
    "VALUES (gen_random_uuid(), gen_random_uuid(), 100)",
    "return_refunds": "INSERT INTO return_refunds (id, kind, order_id, user_id, amount_santim) "
    "VALUES (gen_random_uuid(), 'OVER_CAP', gen_random_uuid(), gen_random_uuid(), 100)",
    "ledger_entries": "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
    "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version) VALUES (gen_random_uuid(), "
    "gen_random_uuid(), 'RETURN_TO_TELEBIRR_DEBIT', -100, 100, 0, 'RETURN', gen_random_uuid(), 'r', 1)",
    "over_cap_order": ORDER.format(refunded=0, outcome="OVER_CAP"),
    "refunded_order": ORDER.format(refunded=100, outcome="CREDITED"),
}
PAYMENT_DATA = {
    "payment_events": "INSERT INTO payment_events (id, source, raw_body, signature_valid) "
    "VALUES (gen_random_uuid(), 'notify.payment', '{}', true)",
    "topup_orders": "INSERT INTO topup_orders (id, user_id, amount_santim, status) "
    "VALUES (gen_random_uuid(), gen_random_uuid(), 100, 'PENDING')",
    "finance_cases": "INSERT INTO finance_cases (id, kind, subject_id) "
    "VALUES (gen_random_uuid(), 'PAYMENT_OVER_CAP', gen_random_uuid())",
    "settlement_items": "INSERT INTO settlement_items (id, kind, subject_id, amount_santim, settled_on) "
    "VALUES (gen_random_uuid(), 'PAYMENT', gen_random_uuid(), 100, '2026-11-21')",
    "webhook_messages": "INSERT INTO webhook_messages (route, digest, first_event_id) "
    "VALUES ('payment', decode(repeat('00', 32), 'hex'), gen_random_uuid())",
    "idempotency_claims": "INSERT INTO idempotency_claims (user_id, key, request_hash) "
    "VALUES (gen_random_uuid(), 'k', decode(repeat('00', 32), 'hex'))",
}
CLEAN = (
    "TRUNCATE wallet_returns, return_refunds, ledger_entries, topup_orders, payment_events, finance_cases, "
    "settlement_items, webhook_messages, idempotency_claims CASCADE"
)
SCHEMA = """
SELECT 'column', table_name::text, column_name || ' ' || data_type FROM information_schema.columns
  WHERE table_schema = 'public'
UNION ALL SELECT 'trigger', tgrelid::regclass::text, pg_get_triggerdef(oid) FROM pg_trigger
  WHERE NOT tgisinternal
UNION ALL SELECT 'check', conrelid::regclass::text, conname || ' ' || pg_get_constraintdef(oid)
  FROM pg_constraint WHERE connamespace = 'public'::regnamespace
UNION ALL SELECT 'function', proname::text, prosrc FROM pg_proc WHERE pronamespace = 'public'::regnamespace
UNION ALL SELECT 'table grant', table_name::text, grantee || ' ' || privilege_type
  FROM information_schema.table_privileges WHERE table_schema = 'public'
UNION ALL SELECT 'column grant', table_name::text, grantee || ' ' || privilege_type || ' ' || column_name
  FROM information_schema.column_privileges WHERE table_schema = 'public'
UNION ALL SELECT 'index', tablename::text, indexdef FROM pg_indexes WHERE schemaname = 'public'
"""


async def _as_admin(url: str, sql: str) -> list[Any]:
    """As the superuser, without triggers or foreign keys."""
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


@pytest.mark.parametrize("what", sorted(RETURN_DATA))
def test_upgrade_refuses_return_data(db_urls: DbUrls, what: str) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, "0007_payment_review")
    try:
        asyncio.run(_as_admin(db_urls.mig_db_admin, RETURN_DATA[what]))
        with pytest.raises(DBAPIError, match="return or refund rows"):
            command.upgrade(cfg, "head")
        version = asyncio.run(_as_admin(db_urls.mig_db_admin, "SELECT version_num FROM alembic_version"))
        assert version[0][0] == "0007_payment_review"
    finally:
        asyncio.run(_as_admin(db_urls.mig_db_admin, CLEAN))
        command.downgrade(cfg, "base")


@pytest.mark.parametrize("table", sorted(PAYMENT_DATA))
def test_downgrade_refuses_payment_data(db_urls: DbUrls, table: str) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, "head")
    try:
        asyncio.run(_as_admin(db_urls.mig_db_admin, PAYMENT_DATA[table]))
        with pytest.raises(DBAPIError, match="payment rows"):
            command.downgrade(cfg, "0006_payments")
        kept = asyncio.run(_as_admin(db_urls.mig_db_admin, f"SELECT count(*) FROM {table}"))
        assert kept[0][0] == 1
    finally:
        asyncio.run(_as_admin(db_urls.mig_db_admin, CLEAN))
        command.downgrade(cfg, "base")


def test_empty_downgrade_restores_0007(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, "0007_payment_review")
    try:
        before = sorted(tuple(r) for r in asyncio.run(_as_admin(db_urls.mig_db_admin, SCHEMA)))
        command.upgrade(cfg, "0008_no_returns")
        command.downgrade(cfg, "0007_payment_review")
        assert sorted(tuple(r) for r in asyncio.run(_as_admin(db_urls.mig_db_admin, SCHEMA))) == before
    finally:
        command.downgrade(cfg, "base")
