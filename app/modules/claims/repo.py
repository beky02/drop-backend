"""SQL for `prize_claims` and `claim_contact_attempts` (modules/claims owns them). Fixed statements only
(bandit B608). `prize_claims_guard` (0011, redefined by 0017 for B23d's typed name) refuses any change the
claim state machine doesn't allow."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

_GET: Final = text(
    "SELECT drop_id, recipient_name, name_typed, contact_phone, status, agreed_slot, delivered_at, proof, "
    "updated_at, round_started_at, finished_at, contact_purged_at, confirmed_at FROM prize_claims "
    "WHERE drop_id = :d"
)
_LOCK: Final = text(
    "SELECT drop_id, recipient_name, name_typed, contact_phone, status, agreed_slot, delivered_at, proof, "
    "updated_at, round_started_at, finished_at, contact_purged_at, confirmed_at FROM prize_claims "
    "WHERE drop_id = :d FOR UPDATE"
)
# B23d: `confirmed_at` is the insert's DB clock (0017's guard checks it), `name_typed` never changes after it
_INSERT: Final = text(
    "INSERT INTO prize_claims (drop_id, recipient_name, name_typed, contact_phone, status, round_started_at, "
    "confirmed_at, updated_at) VALUES (:d, :name, :typed, :phone, 'DETAILS_CONFIRMED', :now, :now, :now)"
)
_UPDATE: Final = text(
    "UPDATE prize_claims SET status = :status, recipient_name = :name, contact_phone = :phone, "
    "round_started_at = :round, "
    "agreed_slot = CAST(:slot AS jsonb), delivered_at = :delivered, proof = CAST(:proof AS jsonb), "
    "finished_at = :finished, updated_at = :now WHERE drop_id = :d"
)
# B22d (`Me.pendingClaim`): of the awards `:u` won whose award (`:open_awards`) and claim (not `:final`) are
# still open, one waiting on the winner (`:yours`; no claim row on an open award is UNCLAIMED) first, then the
# oldest (`closed_at`, the drop id), with the drop's code and product name. The award's status and the claim's
# status only, never a personal column of `prize_claims` (rule 11).
_PENDING: Final = text(
    "SELECT a.drop_id, a.claim_deadline, a.fulfilment_status, c.status AS claim_status, d.code, "
    "p.name AS product_name FROM awards a JOIN drops d ON d.id = a.drop_id "
    "JOIN products p ON p.id = d.product_id "
    "LEFT JOIN prize_claims c ON c.drop_id = a.drop_id "
    "WHERE a.winner_user_id = :u AND a.fulfilment_status = ANY(:open_awards) "
    "AND (c.status IS NULL OR c.status <> ALL(:final)) "
    "ORDER BY COALESCE(c.status, 'UNCLAIMED') = ANY(:yours) DESC, a.closed_at, a.drop_id LIMIT 1"
)
# B22b: the awards `:u` won among `:ids` and their claim's status (never a personal column: rule 11)
_WON_STATUSES: Final = text(
    "SELECT a.drop_id, a.fulfilment_status, c.status AS claim_status FROM awards a "
    "LEFT JOIN prize_claims c ON c.drop_id = a.drop_id WHERE a.winner_user_id = :u AND a.drop_id = ANY(:ids)"
)
_ATTEMPTS_SINCE: Final = text(
    "SELECT attempted_at, outcome FROM claim_contact_attempts WHERE drop_id = :d AND attempted_at >= :since "
    "ORDER BY attempted_at, id"
)
_INSERT_ATTEMPT: Final = text(
    "INSERT INTO claim_contact_attempts (id, drop_id, agent_id, attempted_at, outcome, note) "
    "VALUES (:id, :d, :agent, :at, :outcome, :note)"
)
_STATS: Final = text(
    "SELECT drop_id, count(*) AS n, max(attempted_at) AS last_at FROM claim_contact_attempts "
    "WHERE drop_id = ANY(:ids) GROUP BY drop_id"
)
_OPEN: Final = text(
    "SELECT drop_id, recipient_name, name_typed, contact_phone, status, agreed_slot, delivered_at, proof, "
    "updated_at, round_started_at, finished_at, contact_purged_at, confirmed_at FROM prize_claims "
    "WHERE status IN ('DETAILS_CONFIRMED','CALLING','UNREACHABLE','CALLBACK_REQUESTED','DELIVERY_AGREED',"
    "'OUT_FOR_DELIVERY')"
)
# the oldest unreachable claims first (the forfeit job checks their deadlines under the locks)
_UNREACHABLE: Final = text(
    "SELECT drop_id FROM prize_claims WHERE status = 'UNREACHABLE' ORDER BY updated_at LIMIT :limit"
)
# The 90-day purge (plan D3). SKIP LOCKED: two runs split the rows. Only ended claims (finished_at) qualify,
# and 0011's guard checks the 90 days again on the DB clock. A typed name goes with the phone (B23d; 0017's
# CHECK refuses a purge that keeps it); a KYC name stays.
# B23c (security review M1): every ID-check photo recorded, so a public photo never names one (a DELIVERED
# with `publicPhotoUrl` only: one row per delivered claim, a scan, fine at launch size)
_PROOF_PHOTOS: Final = text("SELECT proof->>'photoUrl' AS url FROM prize_claims WHERE proof ? 'photoUrl'")
_PURGE_DUE: Final = text(
    "SELECT drop_id FROM prize_claims WHERE contact_phone IS NOT NULL AND finished_at <= :cutoff "
    "ORDER BY finished_at LIMIT :limit FOR UPDATE SKIP LOCKED"
)
_PURGE: Final = text(
    "UPDATE prize_claims SET contact_phone = NULL, contact_purged_at = :now, updated_at = :now, "
    "recipient_name = CASE WHEN name_typed THEN NULL ELSE recipient_name END, "
    "agreed_slot = CASE WHEN agreed_slot IS NULL THEN NULL "
    "ELSE agreed_slot || jsonb_build_object('place', NULL) END WHERE drop_id = ANY(:ids)"
)


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True)


async def get(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_GET, {"d": drop_id})).first()


async def lock(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK, {"d": drop_id})).first()


async def insert(
    conn: AsyncConnection, drop_id: uuid.UUID, name: str, phone: str, now: datetime, *, typed: bool
) -> None:
    params = {"d": drop_id, "name": name, "typed": typed, "phone": phone, "now": now}
    await conn.execute(_INSERT, params)


async def update(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    status: str,
    name: str | None,
    phone: str | None,
    round_started_at: datetime,
    agreed_slot: dict[str, Any] | None,
    delivered_at: datetime | None,
    proof: dict[str, Any] | None,
    finished_at: datetime | None,
    now: datetime,
) -> None:
    params = {
        "d": drop_id,
        "status": status,
        "name": name,
        "phone": phone,
        "round": round_started_at,
        "slot": _json(agreed_slot),
        "delivered": delivered_at,
        "proof": _json(proof),
        "finished": finished_at,
        "now": now,
    }
    await conn.execute(_UPDATE, params)


async def attempts_since(conn: AsyncConnection, drop_id: uuid.UUID, since: datetime) -> list[Row[Any]]:
    return list((await conn.execute(_ATTEMPTS_SINCE, {"d": drop_id, "since": since})).all())


async def insert_attempt(
    conn: AsyncConnection,
    attempt_id: uuid.UUID,
    drop_id: uuid.UUID,
    agent_id: uuid.UUID,
    at: datetime,
    outcome: str,
    note: str | None,
) -> None:
    params = {"id": attempt_id, "d": drop_id, "agent": agent_id, "at": at, "outcome": outcome, "note": note}
    await conn.execute(_INSERT_ATTEMPT, params)


async def attempt_stats(
    conn: AsyncConnection, drop_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, datetime | None]]:
    if not drop_ids:
        return {}
    return {r.drop_id: (int(r.n), r.last_at) for r in await conn.execute(_STATS, {"ids": drop_ids})}


async def won_statuses(conn: AsyncConnection, winner: uuid.UUID, drop_ids: list[uuid.UUID]) -> list[Row[Any]]:
    return list((await conn.execute(_WON_STATUSES, {"u": winner, "ids": drop_ids})).all())


async def pending(
    conn: AsyncConnection, winner: uuid.UUID, *, open_awards: list[str], final: list[str], yours: list[str]
) -> Row[Any] | None:
    params = {"u": winner, "open_awards": open_awards, "final": final, "yours": yours}
    return (await conn.execute(_PENDING, params)).one_or_none()


async def open_claims(conn: AsyncConnection) -> list[Row[Any]]:
    return list((await conn.execute(_OPEN)).all())


async def unreachable_drop_ids(conn: AsyncConnection, *, limit: int) -> list[uuid.UUID]:
    return [r.drop_id for r in await conn.execute(_UNREACHABLE, {"limit": limit})]


async def proof_photo_urls(conn: AsyncConnection) -> list[str]:
    return [str(r.url) for r in await conn.execute(_PROOF_PHOTOS)]


async def lock_purge_due(conn: AsyncConnection, cutoff: datetime, limit: int) -> list[uuid.UUID]:
    return [r.drop_id for r in await conn.execute(_PURGE_DUE, {"cutoff": cutoff, "limit": limit})]


async def purge(conn: AsyncConnection, drop_ids: list[uuid.UUID], now: datetime) -> int:
    return int((await conn.execute(_PURGE, {"ids": drop_ids, "now": now})).rowcount)
