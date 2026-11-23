"""Reading the `drops` topic from the outbox table (B10): workers that must not miss a lifecycle event read
the committed rows, not only the Redis channel (pub/sub loses messages while nobody listens).

`drops_events_after(conn, after_id, limit)`: the `drops` rows with `id > after_id`, oldest first, through the
partial index `outbox_drops_topic_idx` (0011). `published_at` is not looked at: a row is read whether the
relay published it or not. Readers keep their own cursor and must cope with a bigserial id that commits after
a higher one (B10: they re-read rows younger than a lag before moving past them).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

# `topic = 'drops'` as a literal (= DROPS_TOPIC, tested): a generic plan for `topic = :t` couldn't prove that
# the partial index applies (B10 concurrency review L5)
_AFTER: Final = text(
    "SELECT id, payload, created_at FROM outbox WHERE topic = 'drops' AND id > :after "
    "ORDER BY id LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    id: int
    payload: dict[str, Any]
    created_at: datetime


async def drops_events_after(conn: AsyncConnection, after_id: int, limit: int) -> list[OutboxEvent]:
    rows = await conn.execute(_AFTER, {"after": after_id, "limit": limit})
    out: list[OutboxEvent] = []
    for r in rows:
        payload = r.payload if isinstance(r.payload, dict) else json.loads(r.payload)
        out.append(OutboxEvent(int(r.id), payload, r.created_at))
    return out
