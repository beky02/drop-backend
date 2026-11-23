"""B09c: a chain of writers on one wallet (B09 probe N3) and a probe that times the drop row's lock."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator

from sqlalchemy import text

from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import tx
from tests._payments import PayRig

DROP_WAIT_GUARD_MS = 25.0  # plan §2.2: about 5× one bid transaction here; today 224–275 ms under a chain
CHAIN_WRITERS = 6  # criterion 1: "a chain of at least six writers"
TRIALS = 20


@contextlib.asynccontextmanager
async def wallet_chain(pay: PayRig, user: uuid.UUID, writers: int = CHAIN_WRITERS) -> AsyncIterator[None]:
    """B09 probe N3: `writers` transactions in a row on the user's wallet, each holding it 30 ms."""
    stop = asyncio.Event()

    async def writer() -> None:
        while not stop.is_set():
            with contextlib.suppress(Exception):
                async with tx(pay.engine) as conn:
                    await conn.execute(
                        text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user}
                    )
                    await asyncio.sleep(0.03)
                    ref = uuid.uuid4()
                    await credit(conn, user, Santim(1), LedgerType.TEST_CREDIT, RefType.TEST, ref, f"w:{ref}")

    tasks = [asyncio.create_task(writer()) for _ in range(writers)]
    await asyncio.sleep(0.3)  # the chain has formed
    try:
        yield
    finally:
        stop.set()
        await asyncio.gather(*tasks)


@contextlib.asynccontextmanager
async def drop_probe(pay: PayRig, drop: uuid.UUID) -> AsyncIterator[list[float]]:
    """Keeps taking the drop row `FOR UPDATE` (a rival bid, the closer): every wait in ms."""
    waits: list[float] = []
    stop = asyncio.Event()

    async def probe() -> None:
        while not stop.is_set():
            async with tx(pay.engine) as conn:
                began = time.perf_counter()
                await conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
                waits.append((time.perf_counter() - began) * 1000)
            await asyncio.sleep(0.001)

    task = asyncio.create_task(probe())
    try:
        yield waits
    finally:
        stop.set()
        await task
