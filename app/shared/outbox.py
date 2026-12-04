"""Transactional outbox writer (CLAUDE.md rule 6, TDD §5.4, ADR-006): commit first, broadcast second.

`enqueue` inserts one `outbox` row **inside the caller's transaction**. Nothing is published from a request
handler: the relay (B07, `modules/outbox`) reads committed rows and publishes them to Redis, so an event
exists exactly when the change that caused it committed.

Topics map to Redis channels in the relay:
- `drop.<drop_id>` → channel `drop:<drop_id>`: public live events (`ws-events.schema.json`). The gateway
  (B08) adds `serverTime` when it sends; payloads carry what only the transaction knows.
- `drops` → channel `drops`: drop lifecycle for workers and the API's shared-read cache, never forwarded to
  sockets: `drop.published` (B05, B10 new-drop alerts), B07's `drop.closed` and `drop.cancelled`, and B31a's
  `drop.started`, `drop.paused`, `drop.resumed`, `drop.rescheduled` (the API ends its drop copies on each
  message; the notifications worker passes these four). Each is written just before the change's `drop.<id>`
  event (`lifecycle.service._drop_changed`), so the relay publishes it first. `drop.postponed` is only on rows
  from before B25a (the old funding gate's refund notice). Bids and joins never write here.
- `user.<user_id>` → channel `user:<user_id>` (B06): private events for one user's sockets only (`you`).

The relay publishes each stored payload unchanged (ADR-012). Payloads are JSON without floats (the same rule
as audit data) and must never hold PII (rule 11).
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
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_TOPIC = re.compile(rf"^(drops|drop\.{_UUID}|user\.{_UUID})$")
_INSERT = text("INSERT INTO outbox (topic, payload) VALUES (:t, CAST(:p AS jsonb)) RETURNING id")


def drop_topic(drop_id: uuid.UUID) -> str:
    return f"drop.{drop_id}"


def user_topic(user_id: uuid.UUID) -> str:
    """Private to one user (B06 `you` events): the gateway sends it only on that user's own sockets."""
    return f"user.{user_id}"


def checked(topic: str, payload: Mapping[str, JsonValue]) -> str:
    """The payload as the outbox stores it (JSON text), after the checks `enqueue` makes. For a caller that
    inserts the outbox row inside one of its own statements (B06: the bid, to save a round trip under the
    drop lock): `INSERT INTO outbox (topic, payload) VALUES (:topic, CAST(:payload AS jsonb))`."""
    if not _TOPIC.match(topic):
        raise ValueError(f"unknown outbox topic {topic!r}")
    body = dict(payload)
    require_json(body, "payload")
    if not isinstance(body.get("type"), str):
        raise ValueError("an outbox payload needs a string `type`")
    return json.dumps(body, ensure_ascii=False)


async def enqueue(conn: AsyncConnection, topic: str, payload: Mapping[str, JsonValue]) -> int:
    """Append one event to the outbox in the caller's transaction. Returns the outbox id."""
    row = await conn.execute(_INSERT, {"t": topic, "p": checked(topic, payload)})
    return int(row.scalar_one())
