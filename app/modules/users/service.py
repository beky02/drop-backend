"""Users: telebirr upsert with handle generation and the 18+ gate, profile, consent, preferences.

All functions run inside the caller's transaction and take `now` from the DB clock. Audit rows are not
written here: the services return what to audit and the router writes it **last** (the audit lock is global;
modules/audit README).
"""

from __future__ import annotations

import secrets
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.eligibility import age_gate
from app.core.handles import (
    SUGGESTION_WORDS,
    handle_base,
    make_handle,
    suffix_range,
    suggestion,
    suggestion_number_range,
)
from app.core.limits import addis_date
from app.core.phone import mask_msisdn, normalize_msisdn, own_phone_mask, public_phone_mask
from app.modules.users import repo
from app.shared.db import constraint_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7
from app.shared.ports import TelebirrIdentity

MAX_HANDLE_ATTEMPTS: Final = 25
DISPLAY_NAME_MAX: Final = 200
ACTIVE: Final = "ACTIVE"
MSISDN_UNIQUE: Final = "users_msisdn_uq"  # migration 0014
Verification = Literal["SMS", "TELEBIRR_KYC"]  # `Me.verification` (B22d)


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: uuid.UUID
    handle: str
    consent_version: str | None
    created: bool


@dataclass(frozen=True, slots=True)
class Account:
    """B16: the account holding a phone number (the phone login signs in to it, ADR-018 Decision 1)."""

    id: uuid.UUID
    status: str
    consent_version: str | None


@dataclass(frozen=True, slots=True)
class AuthState:
    status: str
    consent_version: str | None


@dataclass(frozen=True, slots=True)
class Preferences:
    locale: str
    show_masked_phone: bool
    reminders_enabled: bool
    sms_reminders: bool
    new_drop_alerts: bool
    home_checklist_hidden: bool  # B22e: Home's "Get started" closed (`Me.onboarding.checklistHidden`)


@dataclass(frozen=True, slots=True)
class Profile:
    """The user's own view of their account: only ever sent to its owner (`GET /me`)."""

    user_id: uuid.UUID
    handle: str
    display_name: str | None = field(repr=False)  # B16: None for an account made by phone (no KYC name)
    phone_masked: str
    # B22d: the owner's own mask, last 3 digits (O15; `Me.phoneMaskedOwn`): never in a repr, a log or another
    # user's response
    phone_masked_own: str = field(repr=False)
    kyc_level: int
    status: str
    consent_version: str | None
    preferences: Preferences
    entry_fee_acknowledged: bool  # B20b: `users.entry_fee_ack_at` is set (`Me.entryFeeAcknowledged`)
    verification: Verification  # B22d: TELEBIRR_KYC for an account from the telebirr login, else SMS
    handle_changed_at: datetime | None  # B16e: the last rename (None: never renamed)


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """An audit row for the router to write last (`audit.write(**event.as_kwargs())`)."""

    action: str
    entity_id: uuid.UUID
    data: Mapping[str, Any]
    entity: str = "user"


def _clean_name(name: str) -> str:
    return unicodedata.normalize("NFC", " ".join(name.split()))[:DISPLAY_NAME_MAX]


async def upsert_from_telebirr(
    conn: AsyncConnection,
    identity: TelebirrIdentity,
    now: datetime,
    *,
    randbelow: Callable[[int], int] = secrets.randbelow,
) -> UserRecord:
    """Create or refresh the user behind a telebirr identity (keyed on the open id). Raises before writing:

    - 401 `UNAUTHENTICATED` if telebirr's MSISDN isn't an Ethiopian mobile number;
    - 403 `AGE_RESTRICTED` per `core.eligibility.age_gate` (no row is created for a refused newcomer);
    - 403 `FORBIDDEN` for a SUSPENDED or CLOSED account, or (B16, ADR-018 Decision 1) when telebirr's number
      belongs to another account, e.g. one made by phone: a telebirr login matches on the open id only, never
      on the number, and never takes or overwrites another account's number. Nothing is written.

    New users get a handle `Name_NN` (random NN; the range widens after collisions). KYC fields are
    refreshed on every login; a login never changes the handle (only the user's rename does, B16e).
    """
    try:
        msisdn = normalize_msisdn(identity.msisdn)
    except ValueError:
        raise ProblemError(ErrorCode.UNAUTHENTICATED, 401, "telebirr returned an unusable identity") from None
    if age_gate(identity.dob, identity.kyc_level, addis_date(now)) != "OK":
        raise ProblemError(ErrorCode.AGE_RESTRICTED, 403, "DROP is for adults (18+) only")
    name = _clean_name(identity.name)

    existing = await repo.find_by_open_id_for_update(conn, identity.open_id)
    if existing is None:
        if await repo.find_by_msisdn(conn, msisdn) is not None:
            raise _number_taken()
        base = handle_base(name)
        for attempt in range(MAX_HANDLE_ATTEMPTS):
            low, high = suffix_range(attempt)
            handle = make_handle(base, low + randbelow(high - low + 1))
            user_id = uuid7()
            inserted = await repo.insert_user(
                conn,
                user_id=user_id,
                open_id=identity.open_id,
                handle=handle,
                msisdn=msisdn,
                display_name=name,
                kyc_level=identity.kyc_level,
                dob=identity.dob,
            )
            if inserted:
                return UserRecord(user_id, handle, None, created=True)
            existing = await repo.find_by_open_id_for_update(conn, identity.open_id)
            if existing is not None:  # a concurrent first login won; fall through to the update path
                break
            if await repo.find_by_msisdn(conn, msisdn) is not None:  # an account took the number meanwhile
                raise _number_taken()
        else:  # pragma: no cover - 25 collisions across 2-6 digit ranges
            raise RuntimeError("could not allocate a unique handle")
    if existing.status != ACTIVE:
        raise ProblemError(ErrorCode.FORBIDDEN, 403, "account is not active")
    holder = await repo.find_by_msisdn(conn, msisdn)
    if holder is not None and holder.id != existing.id:
        raise _number_taken()
    try:
        await repo.update_kyc(
            conn,
            existing.id,
            msisdn=msisdn,
            display_name=name,
            kyc_level=identity.kyc_level,
            dob=identity.dob,
        )
    except IntegrityError as exc:  # another account took the number between the check and the update
        if constraint_of(exc) == MSISDN_UNIQUE:
            raise _number_taken() from None
        raise
    return UserRecord(existing.id, existing.handle, existing.consent_version, created=False)


def _number_taken() -> ProblemError:
    """B16 (ADR-018 D1, until the telebirr link is decided after the demo): another account's number."""
    return ProblemError(ErrorCode.FORBIDDEN, 403, "this phone number belongs to another account")


async def account_for_msisdn(conn: AsyncConnection, msisdn: str) -> Account | None:
    """B16: the account holding `msisdn` (E.164), however it was made: the phone login signs in to it."""
    row = await repo.find_by_msisdn(conn, msisdn)
    return None if row is None else Account(row.id, row.status, row.consent_version)


@dataclass(frozen=True, slots=True)
class UserLookup:
    """B16a: what the admin user search shows of the account holding a number (never the number)."""

    id: uuid.UUID
    handle: str
    status: str
    created_at: datetime


async def lookup_by_msisdn(conn: AsyncConnection, msisdn: str) -> UserLookup | None:
    """B16a: the account holding `msisdn` (E.164) for the admin user search, or None."""
    row = await repo.lookup_by_msisdn(conn, msisdn)
    return None if row is None else UserLookup(row.id, row.handle, row.status, row.created_at)


# ---------------------------------------------------------------- B16c: sign-up and handles
async def create_phone_account(
    conn: AsyncConnection,
    *,
    msisdn: str,
    handle: str,
    locale: str,
    sms_reminders: bool,
    consent_version: str,
    now: datetime,
) -> uuid.UUID | None:
    """B16c: the account a sign-up makes for a verified number (E.164), with its consent and its switch, in
    the caller's transaction. `handle` already passed the O13 rule (`core.handles.handle_reason`). Returns the
    new user id, or None when the number already holds an account (the caller's 400). Raises 409
    `HANDLE_TAKEN` when another account holds the handle in any case (either unique index); nothing is
    written then."""
    user_id = uuid7()
    if await repo.insert_phone_account(
        conn,
        user_id=user_id,
        msisdn=msisdn,
        handle=handle,
        locale=locale,
        sms_reminders=sms_reminders,
        consent_version=consent_version,
        now=now,
    ):
        return user_id
    if await repo.find_by_msisdn(conn, msisdn) is not None:
        return None
    raise ProblemError(ErrorCode.HANDLE_TAKEN, 409, "another account has this handle")


async def handle_taken(conn: AsyncConnection, handle: str, *, caller: uuid.UUID | None = None) -> bool:
    """B16c (`GET /handles/check`): an account holds `handle` ignoring case. For a signed-in `caller`, their
    own handle counts as taken only spelled exactly so (a change of case of your own handle is free)."""
    holder = await repo.handle_holder(conn, handle)
    if holder is None:
        return False
    return holder.id != caller or str(holder.handle) == handle


SUGGESTIONS: Final = 3
SUGGESTION_DRAWS: Final = 8  # candidates drawn per round
SUGGESTION_ROUNDS: Final = 10


async def suggest_handles(
    conn: AsyncConnection, *, randbelow: Callable[[int], int] = secrets.randbelow
) -> list[str]:
    """B16c (`GET /handles/suggest`): three different handles that pass O13 and are free ignoring case when
    read. Nothing is held. The number widens after rounds with too few free ones
    (`suggestion_number_range`)."""
    picked: list[str] = []
    seen: set[str] = set()
    for attempt in range(SUGGESTION_ROUNDS):
        low, high = suggestion_number_range(attempt)
        drawn: dict[str, str] = {}
        for _ in range(SUGGESTION_DRAWS):
            handle = suggestion(randbelow(len(SUGGESTION_WORDS)), low + randbelow(high - low + 1))
            if handle.lower() not in seen:
                drawn.setdefault(handle.lower(), handle)
        taken = await repo.taken_among(conn, sorted(drawn))
        for lowered, handle in drawn.items():
            seen.add(lowered)
            if lowered not in taken and len(picked) < SUGGESTIONS:
                picked.append(handle)
        if len(picked) == SUGGESTIONS:
            return picked
    raise RuntimeError("could not find three free handles")  # pragma: no cover - 24 words × 9,000 numbers


async def auth_state(conn: AsyncConnection, user_id: uuid.UUID) -> AuthState | None:
    row = await repo.auth_state(conn, user_id)
    return None if row is None else AuthState(row.status, row.consent_version)


async def lock_account(conn: AsyncConnection, user_id: uuid.UUID) -> AuthState | None:
    """B16d (support's session revoke): the user's row `FOR NO KEY UPDATE`, never `FOR UPDATE`, so the user's
    bid, join and session inserts (their foreign-key KEY SHARE on the row) are never blocked by it; None for
    no such user. Serialises with the user's own `/me/*` writes and a telebirr login's refresh of the row. A
    first join's entry-fee tick (B20b) finds the row busy meanwhile and is retried (then 503)."""
    row = await repo.lock_account(conn, user_id)
    return None if row is None else AuthState(row.status, row.consent_version)


def _profile(row: Any) -> Profile:
    return Profile(
        user_id=row.id,
        handle=row.handle,
        display_name=row.display_name,
        phone_masked=mask_msisdn(row.msisdn),
        phone_masked_own=own_phone_mask(row.msisdn),
        kyc_level=int(row.kyc_level),
        status=row.status,
        consent_version=row.consent_version,
        preferences=Preferences(
            row.locale,
            row.show_masked_phone,
            row.reminders_enabled,
            row.sms_reminders,
            row.new_drop_alerts,
            row.home_checklist_hidden,
        ),
        entry_fee_acknowledged=bool(row.entry_fee_acknowledged),
        verification="TELEBIRR_KYC" if row.telebirr_made else "SMS",
        handle_changed_at=row.handle_changed_at,
    )


async def get_profile(conn: AsyncConnection, user_id: uuid.UUID) -> Profile:
    return _profile(await repo.profile(conn, user_id))


AckRowBusyError = repo.AckRowBusyError


async def entry_fee_acknowledged(conn: AsyncConnection, user_id: uuid.UUID) -> bool:
    """B20b: has the account acknowledged that entry fees aren't refunded? Unlocked: True is final (0018's
    guard: the tick never changes once set); False can be stale by a concurrent join's tick (the join then
    asks again)."""
    return await repo.entry_fee_acknowledged(conn, user_id)


async def acknowledge_entry_fee(conn: AsyncConnection, user_id: uuid.UUID, at: datetime) -> bool:
    """B20b: record the tick at `at` (the join's decision time) unless it is set; True if this set it.
    Never waits for the user's row: `AckRowBusyError` if another transaction holds it (the join's caller
    retries)."""
    return await repo.acknowledge_entry_fee(conn, user_id, at)


async def lock_user(conn: AsyncConnection, user_id: uuid.UUID) -> Profile:
    """`users FOR NO KEY UPDATE`: serialises a user's own consent / preference writes (and their idempotency)
    without blocking foreign-key checks from join/bid inserts."""
    return _profile(await repo.profile(conn, user_id, for_update=True))


async def record_consent(conn: AsyncConnection, current: Profile, version: str) -> AuditEvent | None:
    """Accept `version` (already checked against the server's current one). No-op if already accepted."""
    if current.consent_version == version:
        return None
    await repo.set_consent(conn, current.user_id, version)
    return AuditEvent("user.consent_accepted", current.user_id, {"version": version, "isAdult": True})


async def update_preferences(
    conn: AsyncConnection, current: Profile, changes: Mapping[str, object]
) -> tuple[Preferences, AuditEvent | None]:
    """Apply `changes` (preference column → value). `show_masked_phone` changes are audited (TDD §8.2)."""
    await repo.set_preferences(conn, current.user_id, changes)
    merged = _merge(current.preferences, changes)
    event = None
    if (
        "show_masked_phone" in changes
        and changes["show_masked_phone"] != current.preferences.show_masked_phone
    ):
        event = AuditEvent(
            "user.show_masked_phone_changed",
            current.user_id,
            {"showMaskedPhone": bool(changes["show_masked_phone"])},
        )
    return merged, event


def _merge(prefs: Preferences, changes: Mapping[str, object]) -> Preferences:
    values: dict[str, Any] = {
        "locale": prefs.locale,
        "show_masked_phone": prefs.show_masked_phone,
        "reminders_enabled": prefs.reminders_enabled,
        "sms_reminders": prefs.sms_reminders,
        "new_drop_alerts": prefs.new_drop_alerts,
        "home_checklist_hidden": prefs.home_checklist_hidden,
    }
    values.update(changes)
    return Preferences(**values)


async def handles_of(conn: AsyncConnection, user_ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    """Public handles by user id (B05: winner handles). Reads no PII."""
    ids = sorted({u for u in user_ids if u is not None})
    return await repo.handles(conn, ids) if ids else {}


async def locale_of(conn: AsyncConnection, user_id: uuid.UUID) -> str:
    """The user's locale (`am` if the row is gone). Reads no PII."""
    return await repo.locale(conn, user_id) or "am"


@dataclass(frozen=True, slots=True)
class BidIdentity:
    """What other users see of a bidder (B06): the public handle and, only if they opted in, the masked
    number (`+251 9•• ••• •NN`), else None ("number hidden"). A handle never changes while its user is
    registered in a LIVE or PAUSED drop (B16e's rename refuses then), so a live room's names hold."""

    handle: str
    phone_mask: str | None


async def bid_identity(conn: AsyncConnection, user_id: uuid.UUID) -> BidIdentity:
    row = await repo.bid_identity(conn, user_id)
    if row is None:
        raise LookupError("no such user")
    return BidIdentity(row.handle, public_phone_mask(row.msisdn, show_masked_phone=row.show_masked_phone))


async def public_identities(
    conn: AsyncConnection, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, BidIdentity]:
    """`bid_identity` for many users (B08: a live snapshot's bidders and leader), read with the caller's
    snapshot: each mask follows the user's **current** opt-in. Unknown ids are left out."""
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    return {
        r.id: BidIdentity(r.handle, public_phone_mask(r.msisdn, show_masked_phone=r.show_masked_phone))
        for r in await repo.bid_identities(conn, ids)
    }


async def active_user_ids(conn: AsyncConnection, user_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The ACTIVE users among `user_ids` (B08: the gateway's session recheck). Reads no PII."""
    ids = sorted(set(user_ids))
    return await repo.active_ids(conn, ids) if ids else set()


# ---------------------------------------------------------------- B10: claims and notifications
@dataclass(frozen=True, slots=True)
class ClaimIdentity:
    """The winner's telebirr KYC name and own number (B10: E1's prefill and the claim's recipient name). Only
    for the user themself, or the call desk: never shown to other users (TDD §8.2). `display_name` is None for
    an account made by phone (B16c): it has no KYC name, and the claim asks for one (B23)."""

    display_name: str | None = field(repr=False)
    msisdn: str = field(repr=False)


async def claim_identity(conn: AsyncConnection, user_id: uuid.UUID) -> ClaimIdentity:
    row = await repo.claim_identity(conn, user_id)
    if row is None:
        raise LookupError("no such user")
    return ClaimIdentity(None if row.display_name is None else str(row.display_name), str(row.msisdn))


@dataclass(frozen=True, slots=True)
class NotifyContact:
    """Where and how to reach a user (B10 sender). `msisdn` and `open_id` go straight to the SMS / push port
    and are never stored or logged. `consented`: accepted the version the caller asked about. `open_id` is
    None for an account made by phone (B16c): no telebirr push reaches it."""

    user_id: uuid.UUID
    msisdn: str = field(repr=False)
    open_id: str | None = field(repr=False)
    locale: str
    active: bool
    consented: bool
    preferences: Preferences


async def notification_contacts(
    conn: AsyncConnection, user_ids: Iterable[uuid.UUID], *, consent_version: str
) -> dict[uuid.UUID, NotifyContact]:
    """The users' numbers, open ids, locales and switches, read now (an opt-out or a locale change made after
    a notice was queued is respected). Unknown ids are left out. The only way an MSISDN leaves this module
    besides the owner's own claim (B10)."""
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    return {
        r.id: NotifyContact(
            r.id,
            str(r.msisdn),
            None if r.telebirr_open_id is None else str(r.telebirr_open_id),
            str(r.locale),
            r.status == "ACTIVE",
            r.consent_version == consent_version,
            Preferences(
                locale=str(r.locale),
                show_masked_phone=False,  # not read here: never needed to notify
                reminders_enabled=bool(r.reminders_enabled),
                sms_reminders=bool(r.sms_reminders),
                new_drop_alerts=bool(r.new_drop_alerts),
                home_checklist_hidden=False,  # not read here: never needed to notify
            ),
        )
        for r in await repo.contacts(conn, ids)
    }


async def alert_audience(
    conn: AsyncConnection, *, consent_version: str, after: uuid.UUID | None = None, limit: int = 500
) -> list[uuid.UUID]:
    """ACTIVE users who accepted `consent_version` and turned new-drop alerts on, by id after `after`."""
    return await repo.alert_audience(conn, consent_version=consent_version, after=after, limit=limit)
