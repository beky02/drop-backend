"""`payment_events`: every message telebirr sent us, as received (TDD §2.2, §7.2; append-only).

`raw_bytes` is the exact body. `raw_body` (jsonb) is a convenience copy kept only for a verified body that
Postgres can hold; a forgery's jsonb is `{}` (plan D17). The bodies can hold personal data: never log them
(rule 11), and `drop_readonly` can't read either column (plan D11).

Each row is committed on its own, before anything acts on it: it is kept even if processing then fails.
`reported` is what the message said (state, santim), as columns: PAID must rest on an event that reported
PAID for that amount (0007; review X5).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Final

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.topups import repo
from app.shared.db import tx
from app.shared.ids import uuid7

NOTIFY_PAYMENT: Final = "notify.payment"
NOTIFY_REFUND: Final = "notify.refund"
QUERY: Final = "query"
REFUND: Final = "refund"
SETTLEMENT: Final = "settlement"

Reported = tuple[str, int | None]


def jsonb_copy(fields: Mapping[str, str] | None) -> dict[str, str]:
    """Verified fields are a flat, UTF-8 encodable str → str object; NUL is all jsonb can still refuse."""
    if fields is None or any("\x00" in key or "\x00" in value for key, value in fields.items()):
        return {}
    return dict(fields)


async def insert(
    conn: AsyncConnection,
    source: str,
    *,
    raw: bytes,
    fields: Mapping[str, str] | None,
    valid: bool,
    merch_order_id: uuid.UUID | None,
    reported: Reported | None = None,
    complete: bool = True,
    keep: int | None = None,
) -> uuid.UUID:
    """`complete` is False when `raw` is only the start of a body: its size and hash are then unknown.
    `keep`: store only that much of it (the size and hash are still the whole body's)."""
    event_id = uuid7()
    await repo.insert_event(
        conn,
        event_id=event_id,
        source=source,
        parsed=jsonb_copy(fields) if valid else {},
        raw=raw if keep is None else raw[:keep],
        size=len(raw) if complete else None,
        sha256=hashlib.sha256(raw).digest() if complete else None,
        valid=valid,
        merch_order_id=merch_order_id,
        reported_state=None if reported is None else reported[0],
        reported_amount=None if reported is None else reported[1],
    )
    return event_id


async def store(
    engine: AsyncEngine,
    source: str,
    *,
    raw: bytes,
    fields: Mapping[str, str] | None,
    valid: bool,
    merch_order_id: uuid.UUID | None,
    reported: Reported | None = None,
    complete: bool = True,
    keep: int | None = None,
) -> uuid.UUID:
    async with tx(engine) as conn:
        return await insert(
            conn,
            source,
            raw=raw,
            fields=fields,
            valid=valid,
            merch_order_id=merch_order_id,
            reported=reported,
            complete=complete,
            keep=keep,
        )


async def store_answer(
    engine: AsyncEngine,
    source: str,
    fields: Mapping[str, str],
    merch_order_id: uuid.UUID | None,
    reported: Reported | None = None,
) -> uuid.UUID:
    """A signed answer of telebirr's to one of our calls (the adapter verified it)."""
    raw = json.dumps(dict(fields), ensure_ascii=False).encode("utf-8")
    return await store(
        engine, source, raw=raw, fields=fields, valid=True, merch_order_id=merch_order_id, reported=reported
    )
