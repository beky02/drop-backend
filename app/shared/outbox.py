"""Transactional outbox writer (CLAUDE.md rule 6, TDD §5.4, ADR-006): commit first, broadcast second.

`enqueue` inserts one `outbox` row **inside the caller's transaction**. Nothing is published from a request
handler: the relay (B07, `modules/outbox`) reads committed rows and publishes them to Redis, so an event
exists exactly when the change that caused it committed.

Topics map to Redis channels in the relay:
- `drop.<drop_id>` → channel `drop:<drop_id>`: public live events (`ws-events.schema.json`). The gateway
  (B08) adds `serverTime` when it sends; payloads carry what only the transaction knows.
- `drops` → channel `drops`: drop lifecycle for workers (B10 new-drop alerts). Never forwarded to sockets.

Payloads are JSON without floats (the same rule as audit data) and must never hold PII (rule 11).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.audit_hash import JsonValue, require_json

DROPS_TOPIC: Final = "drops"
_TOPIC = re.compile(r"^(drops|drop\.[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")
_INSERT = text("INSERT INTO outbox (topic, payload) VALUES (:t, CAST(:p AS jsonb)) RETURNING id")


def drop_topic(drop_id: uuid.UUID) -> str:
    return f"drop.{drop_id}"


async def enqueue(conn: AsyncConnection, topic: str, payload: Mapping[str, JsonValue]) -> int:
    """Append one event to the outbox in the caller's transaction. Returns the outbox id."""
    if not _TOPIC.match(topic):
        raise ValueError(f"unknown outbox topic {topic!r}")
    body = dict(payload)
    require_json(body, "payload")
    if not isinstance(body.get("type"), str):
        raise ValueError("an outbox payload needs a string `type`")
    row = await conn.execute(_INSERT, {"t": topic, "p": json.dumps(body, ensure_ascii=False)})
    return int(row.scalar_one())
