"""SQL for `users` (modules/users owns the table, preference columns included — plan D4)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.shared.db import LOCK_TIMEOUT_SQLSTATE, sqlstate_of

PREFERENCE_COLUMNS: Final = (
    "locale",
    "show_masked_phone",
    "reminders_enabled",
    "sms_reminders",
    "new_drop_alerts",
    "home_checklist_hidden",  # B22e: Home's "Get started" closed (not an opt-out: consent-gated)
)
# Fixed statements only (no SQL built from strings; bandit B608). User-row locks are `FOR NO KEY UPDATE`:
# they serialise a user's own consent/preference writes and logins, but don't block the foreign-key checks
# that every insert into wallets / ledger_entries / registrations / bids … makes on the user row (a plain
# FOR UPDATE would stall a B05/B06 join or bid of the same user while it holds the drop lock).
# B22d: `telebirr_made` (`Me.verification`: the account came from the telebirr login; never the open id
# itself) and `handle_changed_at` (`Me.handleChangeableAt`). B22e: `home_checklist_hidden` (0021).
_PROFILE_SQL: Final = text(
    "SELECT id, handle, display_name, msisdn, kyc_level, status, consent_version, "
    "locale, show_masked_phone, reminders_enabled, sms_reminders, new_drop_alerts, home_checklist_hidden, "
    "entry_fee_ack_at IS NOT NULL AS entry_fee_acknowledged, "
    "telebirr_open_id IS NOT NULL AS telebirr_made, handle_changed_at FROM users WHERE id = :id"
)
_PROFILE_FOR_UPDATE_SQL: Final = text(
    "SELECT id, handle, display_name, msisdn, kyc_level, status, consent_version, "
    "locale, show_masked_phone, reminders_enabled, sms_reminders, new_drop_alerts, home_checklist_hidden, "
    "entry_fee_ack_at IS NOT NULL AS entry_fee_acknowledged, "
    "telebirr_open_id IS NOT NULL AS telebirr_made, handle_changed_at FROM users WHERE id = :id "
    "FOR NO KEY UPDATE"
)
# NULL = "not sent": every preference column is NOT NULL, and the API refuses null values.
_SET_PREFERENCES_SQL: Final = text(
    "UPDATE users SET locale = COALESCE(:locale, locale), "
    "show_masked_phone = COALESCE(:show_masked_phone, show_masked_phone), "
    "reminders_enabled = COALESCE(:reminders_enabled, reminders_enabled), "
    "sms_reminders = COALESCE(:sms_reminders, sms_reminders), "
    "new_drop_alerts = COALESCE(:new_drop_alerts, new_drop_alerts), "
    "home_checklist_hidden = COALESCE(:home_checklist_hidden, home_checklist_hidden) WHERE id = :id"
)


async def find_by_open_id_for_update(conn: AsyncConnection, open_id: str) -> Row[Any] | None:
    return (
        await conn.execute(
            text(
                "SELECT id, handle, status, consent_version FROM users WHERE telebirr_open_id = :o "
                "FOR NO KEY UPDATE"
            ),
            {"o": open_id},
        )
    ).first()


async def find_by_msisdn(conn: AsyncConnection, msisdn: str) -> Row[Any] | None:
    """B16: the account holding this number (`users_msisdn_uq`): the phone login and the telebirr guard."""
    return (
        await conn.execute(
            text("SELECT id, status, consent_version, telebirr_open_id FROM users WHERE msisdn = :m"),
            {"m": msisdn},
        )
    ).first()


async def lookup_by_msisdn(conn: AsyncConnection, msisdn: str) -> Row[Any] | None:
    """B16a: the admin user search's row (`users_msisdn_uq`): no number, name or birth date in it."""
    return (
        await conn.execute(
            text("SELECT id, handle, status, created_at FROM users WHERE msisdn = :m"), {"m": msisdn}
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
    """True if inserted; False on a unique conflict (open id taken by a concurrent login, handle taken or,
    B16, the number held by another account). `sms_reminders` takes the column default (on since 0021, O14,
    B22e): a telebirr-made account starts with SMS on."""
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


async def insert_phone_account(
    conn: AsyncConnection,
    *,
    user_id: uuid.UUID,
    msisdn: str,
    handle: str,
    locale: str,
    sms_reminders: bool,
    consent_version: str,
    now: datetime,
) -> bool:
    """B16c: an account made by sign-up (no open id, no name, KYC 0, consent at `now`, `handle_changed_at`
    NULL: the first rename may come at once, D2). True if inserted; False on a unique conflict (the number
    holds an account, or the handle is taken in any case)."""
    inserted = (
        await conn.execute(
            text(
                "INSERT INTO users (id, msisdn, handle, kyc_level, locale, sms_reminders, consent_version, "
                "consent_at) VALUES (:id, :m, :h, 0, :l, :s, :v, :now) ON CONFLICT DO NOTHING RETURNING id"
            ),
            {
                "id": user_id,
                "m": msisdn,
                "h": handle,
                "l": locale,
                "s": sms_reminders,
                "v": consent_version,
                "now": now,
            },
        )
    ).first()
    return inserted is not None


_HANDLE_HOLDER_SQL: Final = text("SELECT id, handle FROM users WHERE lower(handle) = lower(:h)")
_TAKEN_AMONG_SQL: Final = text("SELECT lower(handle) AS taken FROM users WHERE lower(handle) = ANY(:hs)")


async def handle_holder(conn: AsyncConnection, handle: str) -> Row[Any] | None:
    """B16c: the account holding `handle` ignoring case (`users_handle_lower_uq`)."""
    return (await conn.execute(_HANDLE_HOLDER_SQL, {"h": handle})).first()


async def taken_among(conn: AsyncConnection, lowered: list[str]) -> set[str]:
    """B16c: which of these lower-cased handles an account holds (any case)."""
    return {str(r.taken) for r in await conn.execute(_TAKEN_AMONG_SQL, {"hs": lowered})}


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


_LOCK_ACCOUNT_SQL: Final = text("SELECT status, consent_version FROM users WHERE id = :id FOR NO KEY UPDATE")


async def lock_account(conn: AsyncConnection, user_id: uuid.UUID) -> Row[Any] | None:
    """B16d: the user's row `FOR NO KEY UPDATE` (never FOR UPDATE: see above), or None for no such user."""
    return (await conn.execute(_LOCK_ACCOUNT_SQL, {"id": user_id})).first()


# B16e: the rename's user lock. An UPDATE of `handle` is a key update (0001's plain UNIQUE), so it takes this
# `FOR UPDATE` lock anyway; the rename takes it first, before its clock read and its re-read of the user's
# registrations, and holds the user's join, bid and session inserts (their foreign-key KEY SHARE) from then
# on.
_LOCK_FOR_RENAME_SQL: Final = text("SELECT handle, handle_changed_at FROM users WHERE id = :id FOR UPDATE")
_RENAME_STATE_SQL: Final = text("SELECT handle, handle_changed_at FROM users WHERE id = :id")
_SET_HANDLE_SQL: Final = text("UPDATE users SET handle = :h, handle_changed_at = :now WHERE id = :id")


async def lock_for_rename(conn: AsyncConnection, user_id: uuid.UUID) -> Row[Any]:
    """B16e: the user's `handle` and `handle_changed_at`, the row `FOR UPDATE` (see above)."""
    return (await conn.execute(_LOCK_FOR_RENAME_SQL, {"id": user_id})).one()


async def rename_state(conn: AsyncConnection, user_id: uuid.UUID) -> Row[Any]:
    """B16e: the same row unlocked, for the refusals a rename makes before any lock."""
    return (await conn.execute(_RENAME_STATE_SQL, {"id": user_id})).one()


async def set_handle(conn: AsyncConnection, user_id: uuid.UUID, handle: str, now: datetime) -> None:
    """B16e: the rename (an IntegrityError on `users_handle_lower_uq` / `users_handle_key`: taken)."""
    await conn.execute(_SET_HANDLE_SQL, {"h": handle, "now": now, "id": user_id})


# B20b: the entry-fee tick (0018: set once, guarded). The read takes no lock: a set tick never changes, so a
# "ticked" answer is final. The write is the join's, under its drop lock, so it never waits for the user's row
# (a login, consent or preferences write holds it `FOR NO KEY UPDATE`, a rename `FOR UPDATE`): the CTE takes
# the row `FOR NO KEY UPDATE NOWAIT` (the UPDATE's own lock, a non-key column: foreign-key checks' KEY SHARE
# never conflicts with it), and a miss is 55P03. A row ticked meanwhile is skipped (no rows), its time kept.
_ENTRY_FEE_ACK_SQL: Final = text("SELECT entry_fee_ack_at IS NOT NULL AS acked FROM users WHERE id = :id")
_ACKNOWLEDGE_ENTRY_FEE_SQL: Final = text(
    "WITH u AS MATERIALIZED (SELECT id FROM users WHERE id = :id AND entry_fee_ack_at IS NULL "
    "FOR NO KEY UPDATE NOWAIT) "
    "UPDATE users SET entry_fee_ack_at = :at FROM u WHERE users.id = u.id AND users.entry_fee_ack_at IS NULL"
)


class AckRowBusyError(Exception):
    """B20b: the user's row is locked by another transaction and the tick's write won't wait for it. The
    statement failed, so the transaction is aborted."""


async def entry_fee_acknowledged(conn: AsyncConnection, user_id: uuid.UUID) -> bool:
    return bool((await conn.execute(_ENTRY_FEE_ACK_SQL, {"id": user_id})).scalar_one())


async def acknowledge_entry_fee(conn: AsyncConnection, user_id: uuid.UUID, at: datetime) -> bool:
    """True if this set the tick, False if it was already set; `AckRowBusyError` if the row is held."""
    try:
        result = await conn.execute(_ACKNOWLEDGE_ENTRY_FEE_SQL, {"id": user_id, "at": at})
    except DBAPIError as exc:
        if sqlstate_of(exc) == LOCK_TIMEOUT_SQLSTATE:
            raise AckRowBusyError from exc
        raise
    return result.rowcount == 1


async def profile(conn: AsyncConnection, user_id: uuid.UUID, *, for_update: bool = False) -> Row[Any]:
    sql = _PROFILE_FOR_UPDATE_SQL if for_update else _PROFILE_SQL
    return (await conn.execute(sql, {"id": user_id})).one()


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
    if unknown or not changes or any(v is None for v in changes.values()):
        raise ValueError("unknown, empty or null preference change")
    params = dict.fromkeys(PREFERENCE_COLUMNS) | dict(changes)
    await conn.execute(_SET_PREFERENCES_SQL, {**params, "id": user_id})


_HANDLES_SQL: Final = text("SELECT id, handle FROM users WHERE id = ANY(:ids)")
_LOCALE_SQL: Final = text("SELECT locale FROM users WHERE id = :id")
_BID_IDENTITY_SQL: Final = text("SELECT handle, msisdn, show_masked_phone FROM users WHERE id = :id")
_ACTIVE_SQL: Final = text("SELECT id FROM users WHERE id = ANY(:ids) AND status = 'ACTIVE'")
_BID_IDENTITIES_SQL: Final = text(
    "SELECT id, handle, msisdn, show_masked_phone FROM users WHERE id = ANY(:ids)"
)


async def handles(conn: AsyncConnection, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    rows = await conn.execute(_HANDLES_SQL, {"ids": user_ids})
    return {r.id: r.handle for r in rows}


async def locale(conn: AsyncConnection, user_id: uuid.UUID) -> str | None:
    return (await conn.execute(_LOCALE_SQL, {"id": user_id})).scalar_one_or_none()


async def bid_identity(conn: AsyncConnection, user_id: uuid.UUID) -> Row[Any] | None:
    """Handle, number and opt-in for the public bid feed (B06). The MSISDN never leaves this module."""
    return (await conn.execute(_BID_IDENTITY_SQL, {"id": user_id})).first()


async def bid_identities(conn: AsyncConnection, user_ids: list[uuid.UUID]) -> list[Row[Any]]:
    """`bid_identity` for many users at once (B08 snapshots). The MSISDN never leaves this module."""
    return list((await conn.execute(_BID_IDENTITIES_SQL, {"ids": user_ids})).all())


async def active_ids(conn: AsyncConnection, user_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    return {r.id for r in await conn.execute(_ACTIVE_SQL, {"ids": user_ids})}


# ---------------------------------------------------------------- B10: claims and notifications
_CLAIM_IDENTITY_SQL: Final = text("SELECT display_name, msisdn FROM users WHERE id = :id")
_CONTACTS_SQL: Final = text(
    "SELECT id, msisdn, telebirr_open_id, locale, status, consent_version, reminders_enabled, sms_reminders, "
    "new_drop_alerts FROM users WHERE id = ANY(:ids)"
)
_ALERT_AUDIENCE_SQL: Final = text(
    "SELECT id FROM users WHERE status = 'ACTIVE' AND consent_version = :v AND new_drop_alerts "
    "AND (CAST(:after AS uuid) IS NULL OR id > CAST(:after AS uuid)) ORDER BY id LIMIT :limit"
)


async def claim_identity(conn: AsyncConnection, user_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_CLAIM_IDENTITY_SQL, {"id": user_id})).first()


async def contacts(conn: AsyncConnection, user_ids: list[uuid.UUID]) -> list[Row[Any]]:
    return list((await conn.execute(_CONTACTS_SQL, {"ids": user_ids})).all())


async def alert_audience(
    conn: AsyncConnection, *, consent_version: str, after: uuid.UUID | None, limit: int
) -> list[uuid.UUID]:
    rows = await conn.execute(_ALERT_AUDIENCE_SQL, {"v": consent_version, "after": after, "limit": limit})
    return [uuid.UUID(str(r[0])) for r in rows]
