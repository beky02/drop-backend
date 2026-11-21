"""Feature flags (TDD §11.2; PRD §10.1). Default OFF; a missing row counts as OFF (fail closed).

`is_enabled` reads the committed row in the caller's transaction (no cache: the 5 s cache for hot-path
pre-checks arrives with its first user in B06). The paid flags are also enforced inside the database
(ADR-009 triggers); this read is for cheap rejections, good errors, and the flags with no trigger
(`FREE_TOKENS_ENABLED`, `PRIZE_FULFILLMENT_ENABLED`).
"""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.shared.errors import ErrorCode, ProblemError


class FlagKey(StrEnum):
    TOPUP_ENABLED = "TOPUP_ENABLED"
    PAID_BIDDING_ENABLED = "PAID_BIDDING_ENABLED"
    FREE_TOKENS_ENABLED = "FREE_TOKENS_ENABLED"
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
