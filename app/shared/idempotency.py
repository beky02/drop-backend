"""`Idempotency-Key` for state-changing endpoints (CLAUDE.md rule 5; contract conventions), on the
append-only `idempotency_keys` table (bids use `bid_attempts` instead).

Usage inside one `tx()`:
1. Lock the user-scoped row the endpoint changes (`users` or `user_limits` `FOR UPDATE`). That serialises
   two retries with the same key, so the second one finds the first one's stored response.
2. `replay(conn, user_id, key, request_hash(...))`: the stored response, or None. The same key with a
   different request raises 422 `VALIDATION`.
3. Do the work, then `store(...)` the response in the same transaction.

Only successes are stored: a rejected request (4xx) is re-evaluated on retry, which is safe because it wrote
nothing. `store` uses `ON CONFLICT DO NOTHING`: if the same key was used concurrently on a route that locks a
different row (e.g. preferences and limits), the loser gets 422 and its transaction rolls back (never a 500).

The key must be a UUID in the standard hyphenated form (contract `IdempotencyKey`); it is stored lower-case.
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

UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", pattern=UUID_PATTERN)]


def _reused() -> ProblemError:
    return ProblemError(ErrorCode.VALIDATION, 422, "Idempotency-Key was already used for a different request")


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
    conn: AsyncConnection, user_id: uuid.UUID, key: str, req_hash: bytes
) -> StoredResponse | None:
    row = (
        await conn.execute(
            text(
                "SELECT request_hash, response_json, status_code FROM idempotency_keys "
                "WHERE user_id = :u AND key = :k"
            ),
            {"u": user_id, "k": key.lower()},
        )
    ).first()
    if row is None:
        return None
    stored_hash, body, status = row
    if bytes(stored_hash) != req_hash:
        raise _reused()
    return StoredResponse(int(status), json.loads(body) if isinstance(body, str) else body)


async def store(
    conn: AsyncConnection, user_id: uuid.UUID, key: str, req_hash: bytes, status_code: int, body: Any
) -> None:
    stored = await conn.execute(
        text(
            "INSERT INTO idempotency_keys (user_id, key, request_hash, response_json, status_code) "
            "VALUES (:u, :k, :h, CAST(:b AS jsonb), :s) ON CONFLICT (user_id, key) DO NOTHING RETURNING 1"
        ),
        {
            "u": user_id,
            "k": key.lower(),
            "h": req_hash,
            "b": json.dumps(body, ensure_ascii=False),
            "s": status_code,
        },
    )
    if stored.first() is None:  # used concurrently on a route that locks another row; this request loses
        raise _reused()
