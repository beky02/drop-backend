"""B09d (S2-15): an hourly alert on the unverified webhook bodies stored in the last hour.

The router's own alert fires per process when its budget is spent. This one counts what reached the database
from every process, also while Redis is down (each process then keeps its own windows). Ids are UUIDv7, so the
last hour is a range of the primary key: no scan of the whole table. It reads no body (rule 11).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final

import sentry_sdk
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.shared.db import db_now_ms, snapshot
from app.shared.logging import get_logger

log = get_logger(__name__)

GROWTH_ALERT: Final = "unverified webhook bodies growing"
WINDOW_MS: Final = 3_600_000
KEPT_BYTES: Final = 1024  # webhooks.UNVERIFIED_KEPT_BYTES: a body's size is the whole body's
_LAST_HOUR: Final = text(
    "SELECT count(*), coalesce(sum(least(coalesce(body_size, :kept), :kept)), 0)::bigint "
    "FROM payment_events WHERE id >= :floor AND NOT signature_valid"
)


@dataclass(frozen=True, slots=True)
class Growth:
    rows: int
    kept_bytes: int  # about: what of each body was kept, without row overhead or indexes


def uuid7_floor(ms: int) -> uuid.UUID:
    """The smallest UUIDv7 of that millisecond."""
    return uuid.UUID(int=(ms << 80) | (0x7 << 76) | (0b10 << 62))


async def watch_unverified(engine: AsyncEngine, alert_over: int) -> Growth:
    async with snapshot(engine) as conn:
        now = to_ms(await db_now_ms(conn))
        row = (
            await conn.execute(_LAST_HOUR, {"kept": KEPT_BYTES, "floor": uuid7_floor(now - WINDOW_MS)})
        ).one()
    growth = Growth(int(row[0]), int(row[1]))
    if growth.rows > alert_over:
        log.warning("webhook.unverified_growing", rows=growth.rows, kept_bytes=growth.kept_bytes)
        sentry_sdk.capture_message(GROWTH_ALERT, level="warning")
    return growth
