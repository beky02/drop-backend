"""B34b migration 0027 (security review m1, plan D12): `drop_readonly` reads nothing of `idempotency_keys`, so
a vote's key row (its voter and its time) can't be matched with the live totals; `drop_app` still stores and
replays keys; the downgrade gives 0007's four columns back."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.modules.polls import service
from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

KEYS_UNREAD = "0027_keys_unread"
POLLS = "0026_polls"
COLUMNS = ("user_id", "key", "status_code", "created_at", "request_hash", "response_json")


async def test_drop_readonly_reads_no_key_column(readonly_engine: AsyncEngine) -> None:
    for column in (*COLUMNS, "count(*)", "*"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with readonly_engine.connect() as conn:
                await conn.execute(text(f"SELECT {column} FROM idempotency_keys"))


async def test_the_app_still_reads_and_writes_keys(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        await conn.execute(
            text("SELECT user_id, key, request_hash, response_json, status_code FROM idempotency_keys")
        )


async def test_the_option_key_is_the_one_the_vote_maps(app_engine: AsyncEngine) -> None:
    """Concurrency review NIT 4: the vote maps a 23503 to 422 only for 0026's composite option key, by
    name."""
    async with app_engine.connect() as conn:
        sql = "SELECT conname FROM pg_constraint WHERE conrelid = 'poll_votes'::regclass AND contype = 'f'"
        names = {str(n) for (n,) in await conn.execute(text(sql))}
    assert service._OPTION_KEY in names and len(names) == 2  # the option and the user


async def _privilege(url: str) -> Any:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            sql = "SELECT has_any_column_privilege('drop_readonly', 'idempotency_keys', 'SELECT')"
            return (await conn.execute(text(sql))).scalar_one()
    finally:
        await engine.dispose()


def test_the_downgrade_gives_0007_s_columns_back(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, KEYS_UNREAD)
    try:
        assert asyncio.run(_privilege(db_urls.mig_db_admin)) is False
        command.downgrade(cfg, POLLS)
        assert asyncio.run(_privilege(db_urls.mig_db_admin)) is True
        command.upgrade(cfg, KEYS_UNREAD)
        assert asyncio.run(_privilege(db_urls.mig_db_admin)) is False
    finally:
        command.downgrade(cfg, "base")
