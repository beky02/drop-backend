"""API lifespan builds its own resources and refuses a DB recorded for another environment (B03 follow-up)."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.entrypoints.api import CLOCK_SYNC_TASK, build_resources, create_app
from app.shared.db import DeploymentEnvMismatchError
from tests._api import api_settings
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow


async def test_lifespan_builds_resources_and_closes_them(clean_db: DbUrls, telebirr_keys: KeySet) -> None:
    app = create_app(api_settings(telebirr_keys, clean_db))
    async with app.router.lifespan_context(app):
        assert app.state.engine is not None and app.state.telebirr is not None
        async with app.state.engine.connect() as conn:
            assert (await conn.execute(text("SELECT current_user"))).scalar_one() == "drop_app"
        # B18 (concurrency review 2): the process's own resources sample the DB clock for X-Server-Time
        assert [t for t in asyncio.all_tasks() if t.get_name() == CLOCK_SYNC_TASK]
    assert not [t for t in asyncio.all_tasks() if t.get_name() == CLOCK_SYNC_TASK]


async def test_refuses_db_of_another_env(
    clean_db: DbUrls, telebirr_keys: KeySet, migrator_engine: AsyncEngine
) -> None:
    async with migrator_engine.begin() as conn:
        await conn.execute(text("UPDATE deployment SET env = 'staging'"))
    with pytest.raises(DeploymentEnvMismatchError):
        await build_resources(api_settings(telebirr_keys, clean_db))


async def test_refuses_without_keys(clean_db: DbUrls, telebirr_keys: KeySet) -> None:
    with pytest.raises(RuntimeError, match="JWT_PUBLIC_KEY_PATH"):
        await build_resources(api_settings(telebirr_keys, clean_db, jwt_public_key_path=None))
