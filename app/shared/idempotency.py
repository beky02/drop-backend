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

A route that calls out between two transactions (top-ups: B09 review X11) calls `claim` in the first: the
key is then bound to that request before any response exists, and `replay` refuses it to every other one.

Scopes (B05 plan D8): `"user"` (default) stores in `idempotency_keys` (keyed by user id); `"admin"` stores
in `admin_idempotency_keys` (keyed by the admin token's `sub`; admins aren't `users` rows). A route with no
row of its own to lock (admin create) calls `lock_key` first: a transaction advisory lock on (scope, owner,
key) in its own two-int lock space, so a same-key retry waits and then replays instead of losing with 422.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Annotated, Any, Final, Literal

from fastapi import Header
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.shared.errors import ErrorCode, ProblemError

UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", pattern=UUID_PATTERN)]


Scope = Literal["user", "admin"]

# Two-int advisory lock space (never collides with the single-bigint audit lock or the engine's lock 42).
IDEMPOTENCY_LOCK_NS: Final = 0x4944  # "ID"

_SELECT: Final = {
    "user": text(
        "SELECT request_hash, response_json, status_code FROM idempotency_keys "
        "WHERE user_id = :u AND key = :k "
        "UNION ALL SELECT request_hash, NULL, NULL FROM idempotency_claims WHERE user_id = :u AND key = :k"
    ),
    "admin": text(
        "SELECT request_hash, response_json, status_code FROM admin_idempotency_keys "
        "WHERE admin_id = :u AND key = :k"
    ),
}
_INSERT: Final = {
    "user": text(
        "INSERT INTO idempotency_keys (user_id, key, request_hash, response_json, status_code) "
        "VALUES (:u, :k, :h, CAST(:b AS jsonb), :s) ON CONFLICT (user_id, key) DO NOTHING RETURNING 1"
    ),
    "admin": text(
        "INSERT INTO admin_idempotency_keys (admin_id, key, request_hash, response_json, status_code) "
        "VALUES (:u, :k, :h, CAST(:b AS jsonb), :s) ON CONFLICT (admin_id, key) DO NOTHING RETURNING 1"
    ),
}
_CLAIM: Final = text(
    "INSERT INTO idempotency_claims (user_id, key, request_hash) VALUES (:u, :k, :h) "
    "ON CONFLICT (user_id, key) DO NOTHING"
)
_LOCK: Final = text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))")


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


async def lock_key(conn: AsyncConnection, owner_id: uuid.UUID, key: str, *, scope: Scope = "user") -> None:
    """Serialise requests that share (scope, owner, key) until commit. Hash collisions only make two unrelated
    keys wait for each other. Take it first, before any row lock."""
    await conn.execute(_LOCK, {"ns": IDEMPOTENCY_LOCK_NS, "k": f"{scope}:{owner_id}:{key.lower()}"})


async def replay(
    conn: AsyncConnection, user_id: uuid.UUID, key: str, req_hash: bytes, *, scope: Scope = "user"
) -> StoredResponse | None:
    rows = (await conn.execute(_SELECT[scope], {"u": user_id, "k": key.lower()})).all()
    if any(bytes(stored_hash) != req_hash for stored_hash, _, _ in rows):
        raise _reused()
    for _, body, status in rows:
        if status is not None:  # a claim alone has no response yet
            return StoredResponse(int(status), json.loads(body) if isinstance(body, str) else body)
    return None


async def claim(conn: AsyncConnection, user_id: uuid.UUID, key: str, req_hash: bytes) -> None:
    """Bind a user's key to this request before its response exists. Call it after `lock_key` and `replay`."""
    await conn.execute(_CLAIM, {"u": user_id, "k": key.lower(), "h": req_hash})


async def store(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    key: str,
    req_hash: bytes,
    status_code: int,
    body: Any,
    *,
    scope: Scope = "user",
) -> None:
    stored = await conn.execute(
        _INSERT[scope],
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
