"""SQL for `bids` and `bid_attempts` (modules/bids owns both; both append-only). Fixed statements only
(bandit B608).

`bid_attempts (user_id, idempotency_key)` is UNIQUE: one decision per key, ever (B06 plan D1). The accepted
path inserts its attempt in the same statement as the bid (the FK to `bids` is checked at the end of the
statement); a unique violation there means a same-key request was decided first, and the whole bid transaction
rolls back. The rejected path inserts with `ON CONFLICT DO NOTHING` in its own small transaction.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

# The constraint behind "this key was already decided" (0001: UNIQUE (user_id, idempotency_key)).
ATTEMPT_KEY_CONSTRAINT: Final = "bid_attempts_user_id_idempotency_key_key"

# Always one row: the DB clock (the bid's `received_at`, ms like every clock column the bid writes) and the
# stored answer for this key, if any.
_FIND: Final = text(
    "SELECT date_trunc('milliseconds', clock_timestamp()) AS now, a.request_hash, a.status_code, "
    "a.response_json "
    "FROM (SELECT 1) AS one LEFT JOIN bid_attempts a ON a.user_id = :u AND a.idempotency_key = :k"
)
# B21c: the same row, and the bid's `statement_timeout` for every later statement of its transaction (the time
# left before the decision ceiling), in this one statement: no round trip of its own. `set_config(…, true)` is
# `SET LOCAL`: it ends with the transaction. This statement's own timer was armed before it ran.
_FIND_BOUNDED: Final = text(
    "SELECT date_trunc('milliseconds', clock_timestamp()) AS now, a.request_hash, a.status_code, "
    "a.response_json, set_config('statement_timeout', :st, true) AS st "
    "FROM (SELECT 1) AS one LEFT JOIN bid_attempts a ON a.user_id = :u AND a.idempotency_key = :k"
)
_GET: Final = text(
    "SELECT request_hash, status_code, response_json FROM bid_attempts "
    "WHERE user_id = :u AND idempotency_key = :k"
)
# The bid, its outbox events (the public `bid`, then the bidder's private `you`; topics and payloads from
# `app.shared.outbox.checked`) and its ACCEPTED attempt, in one statement: one round trip under the drop lock.
_INSERT_ACCEPTED: Final = text(
    "WITH o AS (INSERT INTO outbox (topic, payload) VALUES (:otopic, CAST(:opayload AS jsonb)),"
    " (:ytopic, CAST(:ypayload AS jsonb))), "
    "b AS ("
    " INSERT INTO bids (id, drop_id, seq, user_id, handle, bid_number, fee_santim, paid_with,"
    " ledger_entry_id, accepted_at, deadline_after, prev_hash, hash) VALUES (:bid, :d, :seq,"
    " :u, :handle, :n, :fee, :paid_with, :ledger, :at, :dl, :prev, :hash) RETURNING id) "
    "INSERT INTO bid_attempts (id, drop_id, user_id, idempotency_key, expected_bid_number, outcome, reason,"
    " bid_id, received_at, decided_at, client_meta, request_hash, status_code, response_json) "
    "SELECT :attempt, :d, :u, :k, :n, 'ACCEPTED', NULL, b.id, :received, :at, CAST(:meta AS jsonb), :rh, 201,"
    " CAST(:body AS jsonb) FROM b"
)
# A rejection, in its own transaction. Times default to the DB clock now (pre-check rejections never read it).
_INSERT_REJECTED: Final = text(
    "INSERT INTO bid_attempts (id, drop_id, user_id, idempotency_key, expected_bid_number, outcome, reason,"
    " received_at, decided_at, client_meta, request_hash, status_code, response_json) "
    "SELECT :attempt, :d, :u, :k, :n, 'REJECTED', :reason, coalesce(:received, t.now), coalesce(:at, t.now),"
    " CAST(:meta AS jsonb), :rh, :status, CAST(:body AS jsonb)"
    " FROM (SELECT date_trunc('milliseconds', clock_timestamp()) AS now) AS t "
    "ON CONFLICT (user_id, idempotency_key) DO NOTHING RETURNING id"
)


@dataclass(frozen=True, slots=True)
class StoredAttempt:
    request_hash: bytes
    status_code: int
    body: Any


def _stored(row: Any) -> StoredAttempt | None:
    if row is None or row.status_code is None:
        return None
    body = json.loads(row.response_json) if isinstance(row.response_json, str) else row.response_json
    return StoredAttempt(bytes(row.request_hash), int(row.status_code), body)


async def find(
    conn: AsyncConnection, user_id: uuid.UUID, key: str, *, statement_timeout_ms: int | None = None
) -> tuple[datetime, StoredAttempt | None]:
    """The DB clock and the stored answer for this key. `statement_timeout_ms` (B21c, at least 1): every later
    statement of the transaction runs at most that long (57014 after); None leaves the timeout as it is."""
    if statement_timeout_ms is None:
        row = (await conn.execute(_FIND, {"u": user_id, "k": key})).one()
    else:
        if type(statement_timeout_ms) is not int or statement_timeout_ms < 1:
            raise ValueError("statement_timeout_ms must be a positive int")
        params = {"u": user_id, "k": key, "st": f"{statement_timeout_ms}ms"}
        row = (await conn.execute(_FIND_BOUNDED, params)).one()
    return row.now, _stored(row)


async def get(conn: AsyncConnection, user_id: uuid.UUID, key: str) -> StoredAttempt | None:
    return _stored((await conn.execute(_GET, {"u": user_id, "k": key})).first())


def _meta(use_free_token: bool | None) -> str:
    """What the client sent (B18a: ignored, never read; `{}` when left out)."""
    return json.dumps({} if use_free_token is None else {"useFreeToken": use_free_token})


async def insert_accepted(
    conn: AsyncConnection,
    *,
    attempt_id: uuid.UUID,
    bid_id: uuid.UUID,
    drop_id: uuid.UUID,
    user_id: uuid.UUID,
    key: str,
    seq: int,
    handle: str,
    bid_number: int,
    fee: int,
    paid_with: str,
    ledger_entry_id: uuid.UUID,
    accepted_at: datetime,
    deadline_after: datetime,
    prev_hash: bytes,
    hash_: bytes,
    received_at: datetime,
    use_free_token: bool | None,
    request_hash: bytes,
    body: Any,
    event_topic: str,
    event_json: str,
    you_topic: str,
    you_json: str,
) -> None:
    await conn.execute(
        _INSERT_ACCEPTED,
        {
            "otopic": event_topic,
            "opayload": event_json,
            "ytopic": you_topic,
            "ypayload": you_json,
            "attempt": attempt_id,
            "bid": bid_id,
            "d": drop_id,
            "u": user_id,
            "k": key,
            "seq": seq,
            "handle": handle,
            "n": bid_number,
            "fee": fee,
            "paid_with": paid_with,
            "ledger": ledger_entry_id,
            "at": accepted_at,
            "dl": deadline_after,
            "prev": prev_hash,
            "hash": hash_,
            "received": received_at,
            "meta": _meta(use_free_token),
            "rh": request_hash,
            "body": json.dumps(body, ensure_ascii=False),
        },
    )


async def insert_rejected(
    conn: AsyncConnection,
    *,
    attempt_id: uuid.UUID,
    drop_id: uuid.UUID,
    user_id: uuid.UUID,
    key: str,
    expected_bid_number: int,
    reason: str,
    received_at: datetime | None,
    decided_at: datetime | None,
    use_free_token: bool | None,
    request_hash: bytes,
    status_code: int,
    body: Any,
) -> bool:
    """True if recorded; False if this key already has a decision (the caller returns that one)."""
    result = await conn.execute(
        _INSERT_REJECTED,
        {
            "attempt": attempt_id,
            "d": drop_id,
            "u": user_id,
            "k": key,
            "n": expected_bid_number,
            "reason": reason,
            "received": received_at,
            "at": decided_at,
            "meta": _meta(use_free_token),
            "rh": request_hash,
            "status": status_code,
            "body": json.dumps(body, ensure_ascii=False),
        },
    )
    return result.first() is not None
