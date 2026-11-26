"""Feature flags (TDD §11.2; PRD §10.1). Default OFF; a missing row counts as OFF (fail closed).

`is_enabled` reads the committed row in the caller's transaction. `is_enabled_cached` (B06) is the 5 s
per-process cache of TDD §11.2, **for pre-checks only** (the bid path's cheap rejections before the drop
lock): after a flag is switched ON a pre-check may still say OFF for up to 5 s. The money flags are also
enforced inside the database (ADR-009 triggers on paid inserts), so a flag switched OFF stops them at once
whatever a cache says. `PRIZE_FULFILLMENT_ENABLED` has no trigger. `FREE_TOKENS_ENABLED` is not a key here: it
is locked OFF in the database (B18a, O36, migration 0013) and no code reads it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from enum import StrEnum
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.shared.errors import ErrorCode, ProblemError


class FlagKey(StrEnum):
    TOPUP_ENABLED = "TOPUP_ENABLED"
    PAID_BIDDING_ENABLED = "PAID_BIDDING_ENABLED"
    PRIZE_FULFILLMENT_ENABLED = "PRIZE_FULFILLMENT_ENABLED"


async def is_enabled(conn: AsyncConnection, key: FlagKey) -> bool:
    value = (
        await conn.execute(
            text("SELECT enabled FROM feature_flags WHERE key = :k"), {"k": FlagKey(key).value}
        )
    ).scalar_one_or_none()
    return value is True


async def require(conn: AsyncConnection, key: FlagKey) -> None:
    """409 `FLAG_OFF` unless `key` is ON."""
    if not await is_enabled(conn, key):
        raise ProblemError(ErrorCode.FLAG_OFF, 409)


CACHE_TTL_S: Final = 5.0
_cache: dict[FlagKey, tuple[bool, float]] = {}


async def is_enabled_cached(
    engine: AsyncEngine, key: FlagKey, *, clock: Callable[[], float] = time.monotonic
) -> bool:
    """`is_enabled` through a 5 s per-process cache, on its own pooled connection (outside any transaction).
    For pre-checks only: never decide a money movement with it (the DB triggers decide)."""
    flag = FlagKey(key)
    hit = _cache.get(flag)
    now = clock()
    if hit is not None and hit[1] > now:
        return hit[0]
    async with engine.connect() as conn:
        value = await is_enabled(conn, flag)
    _cache[flag] = (value, now + CACHE_TTL_S)
    return value


def clear_cache() -> None:
    """Tests switch flags as the migrator and must not wait 5 s for the cache."""
    _cache.clear()
