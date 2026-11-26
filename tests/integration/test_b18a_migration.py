"""B18a criterion 3 (D1 = A, D2 = A): migration 0013 locks `FREE_TOKENS_ENABLED` OFF and voids the unused
tokens, keeps every used token's history, and its downgrade hands nothing back."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

BEFORE = "0012_public_log_support"
LOCK = "0013_paid_bids_only"
# tokens as 0012 holds them (as the superuser, without foreign keys), by the last digit of their id: 1 unused,
# 2 expired unused, 3 used, 4 voided for another reason. Fixed dates: nothing here depends on the clock.
_ROW = "('00000000-0000-7000-8000-00000000000{n}', gen_random_uuid(), '{g}', '{e}', {used}, {at}, {why})"
TOKENS = "INSERT INTO free_tokens (id, user_id, granted_at, expires_at, used_bid_id, used_at, voided_reason) "
TOKENS += "VALUES " + ", ".join(
    _ROW.format(n=n, g=g, e=e, used=used, at=at, why=why)
    for n, g, e, used, at, why in (
        (1, "2026-11-20", "2026-12-20", "NULL", "NULL", "NULL"),
        (2, "2026-10-01", "2026-10-31", "NULL", "NULL", "NULL"),
        (3, "2026-11-20", "2026-12-20", "gen_random_uuid()", "'2026-11-21'", "NULL"),
        (4, "2026-11-20", "2026-12-20", "NULL", "NULL", "'support'"),
    )
)
FLAG_ON = (  # as `make flags-on` leaves a dev database
    "UPDATE feature_flags SET enabled = true, clearance_ref = 'dev-only', "
    "approved_by = ARRAY[gen_random_uuid()] WHERE key = 'FREE_TOKENS_ENABLED'"
)
TOKENS_NOW = "SELECT right(id::text, 1), used_at IS NOT NULL, voided_reason FROM free_tokens ORDER BY id"
FLAG = (
    "SELECT enabled, clearance_ref, approved_by IS NULL AND changed_at IS NOT NULL FROM feature_flags "
    "WHERE key = 'FREE_TOKENS_ENABLED'"
)
CONSTRAINT = "SELECT count(*) FROM pg_constraint WHERE conname = 'feature_flags_free_tokens_locked'"


async def _as_admin(url: str, sql: str) -> list[Any]:
    """As the superuser, without triggers or foreign keys."""
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql))
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql))


def test_upgrade_locks_the_flag_and_voids_unused_tokens(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        _admin(db_urls, TOKENS)
        _admin(db_urls, FLAG_ON)
        command.upgrade(cfg, LOCK)
        assert _admin(db_urls, FLAG) == [(False, None, True)]
        assert _admin(db_urls, TOKENS_NOW) == [
            ("1", False, "PAID_BIDS_ONLY"),
            ("2", False, "PAID_BIDS_ONLY"),
            ("3", True, None),  # a used token keeps its history
            ("4", False, "support"),  # an earlier void keeps its reason
        ]
        assert _admin(db_urls, CONSTRAINT) == [(1,)]
    finally:
        _admin(db_urls, "TRUNCATE free_tokens CASCADE")
        command.downgrade(cfg, "base")


def test_downgrade_drops_the_lock_and_hands_nothing_back(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        _admin(db_urls, TOKENS)
        command.upgrade(cfg, LOCK)
        command.downgrade(cfg, BEFORE)
        assert _admin(db_urls, CONSTRAINT) == [(0,)]
        assert _admin(db_urls, FLAG) == [(False, None, True)]
        assert [r[2] for r in _admin(db_urls, TOKENS_NOW)] == [
            "PAID_BIDS_ONLY",
            "PAID_BIDS_ONLY",
            None,
            "support",
        ]
    finally:
        _admin(db_urls, "TRUNCATE free_tokens CASCADE")
        command.downgrade(cfg, "base")
