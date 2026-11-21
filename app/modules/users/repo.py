"""SQL for `users` (modules/users owns the table, preference columns included — plan D4)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

PREFERENCE_COLUMNS: Final = (
    "locale",
    "show_masked_phone",
    "reminders_enabled",
    "sms_reminders",
    "new_drop_alerts",
)
_PROFILE_COLUMNS: Final = (
    "id, handle, display_name, msisdn, kyc_level, status, consent_version, " + ", ".join(PREFERENCE_COLUMNS)
)


async def find_by_open_id_for_update(conn: AsyncConnection, open_id: str) -> Row[Any] | None:
    return (
        await conn.execute(
            text(
                "SELECT id, handle, status, consent_version FROM users WHERE telebirr_open_id = :o FOR UPDATE"
            ),
            {"o": open_id},
        )
    ).first()


async def insert_user(
    conn: AsyncConnection,
    *,
    user_id: uuid.UUID,
    open_id: str,
    msisdn: str,
    display_name: str,
    handle: str,
    kyc_level: int,
    dob: date | None,
) -> bool:
    """True if inserted; False on a unique conflict (open id taken by a concurrent login, or handle taken)."""
    inserted = (
        await conn.execute(
            text(
                "INSERT INTO users (id, telebirr_open_id, msisdn, display_name, handle, kyc_level, dob) "
                "VALUES (:id, :o, :m, :n, :h, :k, :d) ON CONFLICT DO NOTHING RETURNING id"
            ),
            {
                "id": user_id,
                "o": open_id,
                "m": msisdn,
                "n": display_name,
                "h": handle,
                "k": kyc_level,
                "d": dob,
            },
        )
    ).first()
    return inserted is not None


async def update_kyc(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    *,
    msisdn: str,
    display_name: str,
    kyc_level: int,
    dob: date | None,
) -> None:
    await conn.execute(
        text("UPDATE users SET msisdn = :m, display_name = :n, kyc_level = :k, dob = :d WHERE id = :id"),
        {"m": msisdn, "n": display_name, "k": kyc_level, "d": dob, "id": user_id},
    )


async def auth_state(conn: AsyncConnection, user_id: uuid.UUID) -> Row[Any] | None:
    return (
        await conn.execute(text("SELECT status, consent_version FROM users WHERE id = :id"), {"id": user_id})
    ).first()


async def profile(conn: AsyncConnection, user_id: uuid.UUID, *, for_update: bool = False) -> Row[Any]:
    lock = " FOR UPDATE" if for_update else ""
    sql = f"SELECT {_PROFILE_COLUMNS} FROM users WHERE id = :id{lock}"  # noqa: S608 - constant columns only
    return (await conn.execute(text(sql), {"id": user_id})).one()


async def set_consent(conn: AsyncConnection, user_id: uuid.UUID, version: str) -> None:
    await conn.execute(
        text(
            "UPDATE users SET consent_version = :v, "
            "consent_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :id"
        ),
        {"v": version, "id": user_id},
    )


async def set_preferences(conn: AsyncConnection, user_id: uuid.UUID, changes: Mapping[str, object]) -> None:
    unknown = set(changes) - set(PREFERENCE_COLUMNS)
    if unknown or not changes:
        raise ValueError("unknown or empty preference change")
    assignments = ", ".join(f"{column} = :{column}" for column in changes)  # whitelisted column names only
    await conn.execute(text(f"UPDATE users SET {assignments} WHERE id = :id"), {**changes, "id": user_id})  # noqa: S608


async def active_consented_ids(
    conn: AsyncConnection, *, after: uuid.UUID | None, limit: int
) -> list[uuid.UUID]:
    rows = await conn.execute(
        text(
            "SELECT id FROM users WHERE status = 'ACTIVE' AND consent_at IS NOT NULL "
            "AND (CAST(:after AS uuid) IS NULL OR id > CAST(:after AS uuid)) ORDER BY id LIMIT :limit"
        ),
        {"after": after, "limit": limit},
    )
    return [uuid.UUID(str(r[0])) for r in rows]
