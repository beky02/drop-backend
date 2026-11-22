"""`payment_events`: every message telebirr sent us, as received (TDD §2.2, §7.2; append-only).

`raw_bytes` is the exact body. `raw_body` (jsonb) is a convenience copy kept only for a verified body that
Postgres can hold; a forgery's jsonb is `{}` (plan D17). The bodies can hold personal data: never log them
(rule 11), and `drop_readonly` can't read either column (plan D11).

Each row is committed on its own, before anything acts on it: it is kept even if processing then fails.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Final

from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.topups import repo
from app.shared.db import tx
from app.shared.ids import uuid7

NOTIFY_PAYMENT: Final = "notify.payment"
NOTIFY_REFUND: Final = "notify.refund"
QUERY: Final = "query"
REFUND: Final = "refund"
SETTLEMENT: Final = "settlement"


def jsonb_copy(fields: Mapping[str, str] | None) -> dict[str, str]:
    """Verified fields are a flat, UTF-8 encodable str → str object; NUL is all jsonb can still refuse."""
    if fields is None or any("\x00" in key or "\x00" in value for key, value in fields.items()):
        return {}
    return dict(fields)


async def store(
    engine: AsyncEngine,
    source: str,
    *,
    raw: bytes,
    size: int,
    fields: Mapping[str, str] | None,
    valid: bool,
    merch_order_id: uuid.UUID | None,
) -> uuid.UUID:
    event_id = uuid7()
    async with tx(engine) as conn:
        await repo.insert_event(
            conn,
            event_id=event_id,
            source=source,
            parsed=jsonb_copy(fields) if valid else {},
            raw=raw,
            size=size,
            valid=valid,
            merch_order_id=merch_order_id,
        )
    return event_id


async def store_answer(
    engine: AsyncEngine, source: str, fields: Mapping[str, str], merch_order_id: uuid.UUID | None
) -> uuid.UUID:
    """A signed answer of telebirr's to one of our calls (the adapter verified it)."""
    raw = json.dumps(dict(fields), ensure_ascii=False).encode("utf-8")
    return await store(
        engine, source, raw=raw, size=len(raw), fields=fields, valid=True, merch_order_id=merch_order_id
    )
