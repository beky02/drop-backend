"""modules/audit: hash-chained writer and verifier."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.audit.interface import verify_chain, write
from app.shared.db import create_engine, tx
from app.shared.ids import uuid7
from tests._db import DbUrls

pytestmark = pytest.mark.slow


async def test_chain_links_and_verifies(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        a = await write(
            conn,
            actor_type="SYSTEM",
            actor_id=None,
            action="drop.start",
            entity="drop",
            entity_id=uuid7(),
            data={"n": 1, "note": "ሰላም"},
        )
        b = await write(
            conn,
            actor_type="ADMIN",
            actor_id=uuid7(),
            action="drop.pause",
            entity="drop",
            entity_id=uuid7(),
            data={"reason": "x"},
            ip="2001:DB8::1",
        )
    async with tx(app_engine) as conn:
        rows = (await conn.execute(text("SELECT id, prev_hash, hash FROM audit_log ORDER BY id"))).all()
        assert [r[0] for r in rows] == [a, b]
        assert rows[0][1] is None and rows[1][1] == rows[0][2]
        assert await verify_chain(conn) == []


async def test_concurrent_writers_keep_one_chain(clean_db: DbUrls) -> None:
    engine = create_engine(clean_db.app, pool_size=20, max_overflow=0)
    try:

        async def one(i: int) -> None:
            async with tx(engine) as conn:
                await write(
                    conn,
                    actor_type="SYSTEM",
                    actor_id=None,
                    action="t",
                    entity="x",
                    entity_id=None,
                    data={"i": i},
                )

        await asyncio.gather(*(one(i) for i in range(50)))
        async with tx(engine) as conn:
            assert (await conn.execute(text("SELECT count(*) FROM audit_log"))).scalar_one() == 50
            assert await verify_chain(conn) == []
            heads = (
                await conn.execute(text("SELECT count(*) FROM audit_log WHERE prev_hash IS NULL"))
            ).scalar_one()
            assert heads == 1
    finally:
        await engine.dispose()


async def test_verify_finds_tampered_row(app_engine: AsyncEngine, migrator_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        for i in range(3):
            await write(
                conn,
                actor_type="SYSTEM",
                actor_id=None,
                action="t",
                entity="x",
                entity_id=None,
                data={"i": i},
            )
    async with migrator_engine.begin() as conn:  # the owner bypasses the append-only trigger on purpose
        await conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only"))
        await conn.execute(text("""UPDATE audit_log SET data = '{"i": 9}' WHERE id = 2"""))
        await conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_append_only"))
    async with tx(app_engine) as conn:
        assert await verify_chain(conn) == [2]


async def test_pii_free_data_only_json(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(TypeError):
            await write(
                conn,
                actor_type="SYSTEM",
                actor_id=None,
                action="t",
                entity="x",
                entity_id=None,
                data={"amount": 1.5},  # type: ignore[dict-item]
            )


@pytest.mark.parametrize(
    "data",
    [
        {"msisdn": "+251912345678"},
        {"note": "call +251 91 234 5678"},
        {"contactPhone": "0911234567"},
        {"token": "abc"},
    ],
)
async def test_refuses_pii_in_data(app_engine: AsyncEngine, data: dict[str, str]) -> None:
    """Security review S4: an audit row is permanent; PII must never get in."""
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="PII"):
            await write(
                conn,
                actor_type="ADMIN",
                actor_id=None,
                action="claim.update",
                entity="claim",
                entity_id=None,
                data=data,
            )
