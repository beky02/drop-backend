"""`Idempotency-Key` for state-changing endpoints (CLAUDE.md rule 5; contract conventions), on the
append-only `idempotency_keys` table (bids use `bid_attempts` instead).

Usage inside one `tx()`:
1. Lock the user-scoped row the endpoint changes (`users` or `user_limits` `FOR UPDATE`). That serialises
   two retries with the same key, so the second one finds the first one's stored response.
2. `replay(conn, user_id, key, request_hash(...))`: the stored response, or None. The same key with a
   different request raises 422 `VALIDATION`.
3. Do the work, then `store(...)` the response in the same transaction.

Only successes are stored: a rejected request (4xx) is re-evaluated on retry, which is safe because it wrote
nothing.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Header
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.shared.errors import ErrorCode, ProblemError

IdempotencyKey = Annotated[uuid.UUID, Header(alias="Idempotency-Key")]


@dataclass(frozen=True, slots=True)
class StoredResponse:
    status_code: int
    body: Any  # JSON value (None for 204)


def request_hash(method: str, route: str, body: Any) -> bytes:
    """sha256 of the method, the route template and the canonical JSON of what the client sent."""
    canonical = json.dumps(
        {"method": method.upper(), "route": route, "body": body},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).digest()


async def replay(
    conn: AsyncConnection, user_id: uuid.UUID, key: uuid.UUID, req_hash: bytes
) -> StoredResponse | None:
    row = (
        await conn.execute(
            text(
                "SELECT request_hash, response_json, status_code FROM idempotency_keys "
                "WHERE user_id = :u AND key = :k"
            ),
            {"u": user_id, "k": str(key)},
        )
    ).first()
    if row is None:
        return None
    stored_hash, body, status = row
    if bytes(stored_hash) != req_hash:
        raise ProblemError(
            ErrorCode.VALIDATION, 422, "Idempotency-Key was already used for a different request"
        )
    return StoredResponse(int(status), json.loads(body) if isinstance(body, str) else body)


async def store(
    conn: AsyncConnection, user_id: uuid.UUID, key: uuid.UUID, req_hash: bytes, status_code: int, body: Any
) -> None:
    await conn.execute(
        text(
            "INSERT INTO idempotency_keys (user_id, key, request_hash, response_json, status_code) "
            "VALUES (:u, :k, :h, CAST(:b AS jsonb), :s)"
        ),
        {
            "u": user_id,
            "k": str(key),
            "h": req_hash,
            "b": json.dumps(body, ensure_ascii=False),
            "s": status_code,
        },
    )
