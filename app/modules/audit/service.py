"""Hash-chained `audit_log` writer (TDD §3.2, §8.2) and chain verifier.

`write` runs inside the caller's transaction and must be the **last lock it takes** (after drop →
registration → wallet → spend_counters). It serialises all audit writers with a transaction-level advisory
lock, so two writers can never read the same head and fork the chain. That makes audit writes globally
serial: fine for state transitions and admin actions, **never call it on the bid hot path**.

Never put PII in `data` (full MSISDNs, names, tokens, telebirr payloads): rule 11. Use ids.
"""

from __future__ import annotations

import ipaddress
import uuid
from collections.abc import Mapping
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.audit_hash import JsonValue, audit_hash, canonical_json
from app.core.hashchain import iso_ms
from app.shared.db import db_now_ms
from app.shared.redaction import scrub

AUDIT_LOCK_KEY: Final = 0x4155_4449_5401  # pg_advisory_xact_lock key; distinct from the engine's lock 42

_HEAD_SQL = text("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1")
_INSERT_SQL = text(
    "INSERT INTO audit_log (actor_type, actor_id, action, entity, entity_id, data, ip, at, prev_hash, hash) "
    "VALUES (:actor_type, :actor_id, :action, :entity, :entity_id, CAST(:data AS jsonb), CAST(:ip AS inet), "
    ":at, :prev, :hash) RETURNING id"
)


def _s(value: uuid.UUID | None) -> str | None:
    return None if value is None else str(value)


# B14: what a canonical UUID is checked as. No digits, so `MSISDN_RE` can't read a phone number into it; still
# text, so a sensitive key (`token`) hides it and the row is refused as before.
_UUID_STANDIN: Final = "uuid"


def _canonical_uuid(value: str) -> bool:
    """Exactly what `str(uuid.UUID(x))` gives: lowercase 8-4-4-4-12. Uppercase, braces, `urn:uuid:` or a
    truncated one are a client's spelling, checked as text (B14 plan reading 2)."""
    if len(value) != 36:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _ids_out(value: JsonValue) -> JsonValue:
    """`data` with each canonical UUID replaced by the stand-in: for the PII check only, never stored."""
    if isinstance(value, str):
        return _UUID_STANDIN if _canonical_uuid(value) else value
    if isinstance(value, list):
        return [_ids_out(item) for item in value]
    if isinstance(value, dict):
        return {key: _ids_out(item) for key, item in value.items()}
    return value


async def write(
    conn: AsyncConnection,
    *,
    actor_type: str,
    actor_id: uuid.UUID | None,
    action: str,
    entity: str,
    entity_id: uuid.UUID | None,
    data: Mapping[str, JsonValue] | None = None,
    ip: str | None = None,
) -> int:
    """Append one audit row chained to the current head. Returns its id."""
    payload = dict(data or {})
    checked = _ids_out(payload)  # B14: a canonical UUID is an id, never a phone number in disguise
    if scrub(checked) != checked:
        # the row is permanent and hash-chained: PII here could never be erased (rule 11)
        raise ValueError("audit data must not hold PII (phone numbers, tokens, sensitive keys)")
    if ip is not None:
        ip = str(ipaddress.ip_address(ip))  # the canonical text Postgres' host(inet) returns on verify
    await conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": AUDIT_LOCK_KEY})
    head = (await conn.execute(_HEAD_SQL)).scalar_one_or_none()
    prev = None if head is None else bytes(head).hex()
    at = await db_now_ms(conn)
    digest = audit_hash(
        prev,
        actor_type=actor_type,
        actor_id=_s(actor_id),
        action=action,
        entity=entity,
        entity_id=_s(entity_id),
        data=payload,
        ip=ip,
        at_iso=iso_ms(at),
    )
    new_id = (
        await conn.execute(
            _INSERT_SQL,
            {
                "actor_type": actor_type,
                "actor_id": actor_id,
                "action": action,
                "entity": entity,
                "entity_id": entity_id,
                "data": canonical_json(payload),
                "ip": ip,
                "at": at,
                "prev": None if prev is None else bytes.fromhex(prev),
                "hash": bytes.fromhex(digest),
            },
        )
    ).scalar_one()
    return int(new_id)


_ACTORS_SQL = text(
    "SELECT DISTINCT actor_id FROM audit_log "
    "WHERE entity = :e AND entity_id = :id AND action = ANY(:actions) AND actor_id IS NOT NULL"
)


async def actors_of(
    conn: AsyncConnection, entity: str, entity_id: uuid.UUID, actions: tuple[str, ...]
) -> set[uuid.UUID]:
    """Who did `actions` to this entity (B07 plan D9, D29: who created a drop, so that admin can't approve its
    cancellation). Reads the hash-chained log, which nobody can rewrite."""
    rows = await conn.execute(_ACTORS_SQL, {"e": entity, "id": entity_id, "actions": list(actions)})
    return {uuid.UUID(str(r.actor_id)) for r in rows}


async def verify_chain(conn: AsyncConnection) -> list[int]:
    """Ids of audit rows whose link or hash does not verify (empty list = chain intact)."""
    rows = await conn.execute(
        text(
            "SELECT id, actor_type, actor_id, action, entity, entity_id, data, host(ip), at, prev_hash, hash "
            "FROM audit_log ORDER BY id"
        )
    )
    bad: list[int] = []
    expected_prev: str | None = None
    for row in rows:
        rid, actor_type, actor_id, action, entity, entity_id, data, ip, at, prev_b, hash_b = row
        prev = None if prev_b is None else bytes(prev_b).hex()
        try:
            digest = audit_hash(
                prev,
                actor_type=actor_type,
                actor_id=_s(actor_id),
                action=action,
                entity=entity,
                entity_id=_s(entity_id),
                data=data,
                ip=ip,
                at_iso=iso_ms(at),
            )
        except (TypeError, ValueError):
            digest = None
        if prev != expected_prev or digest != bytes(hash_b).hex():
            bad.append(int(rid))
        expected_prev = bytes(hash_b).hex()
    return bad
