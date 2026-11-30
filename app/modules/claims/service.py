"""Prize claims by phone call (TDD §0 row 4, §4.1, §8.2; B10 plan §2.1). Owns `prize_claims` and
`claim_contact_attempts`; moves the award (`modules/awards`) and the drop (`modules/drops`) with it.

- **Who.** Only the winner reads or changes a claim; anyone else gets 403 `FORBIDDEN`, decided from an
  unlocked read of the award (its winner never changes), so a non-winner never takes a lock (plan D5).
- **Locks** (rule 3): the drop `FOR UPDATE` → the award `FOR UPDATE` → the claim `FOR UPDATE`, then the DB
  clock. An awarded drop takes no bids, so the drop lock never waits on the bid path. The forfeit job takes
  the same order; the purge takes only ended claims.
- **Rules** are `core.claims`: the winner's events are refused at the deadline, the 2 h rule makes a claim
  UNREACHABLE (queueing the G7 SMS), DELIVERED → award and drop FULFILLED, FORFEITED → FORFEITED.
- **Privacy** (rule 11, criterion 4): the contact phone is returned to its owner and to the OPS / SUPPORT
  routes only. Audit rows, notification rows and logs never hold it, the name or the place.
- **The inbox** (B22f): each change of `Claim.status` writes the winner's CLAIM_UPDATE `{status}` in its own
  transaction (`_follow`, before the key store and the audit row), whoever made it; none for the award itself
  (PRIZE_WAITING) nor for a write that keeps the status.
- **The recipient's name** (O16, B23d): an account with a KYC name claims with it, locked (`NAME_LOCKED` if
  one is sent); an account without one (made by phone) types it at its first claim (`NAME_REQUIRED` without
  one) and may change it while `nameEditable`. A typed name is deleted with the phone by the 90-day purge.
- **The delivery photo** (O24, B23c): the winner's consent (`set_photo_consent`, any time, either way) and the
  call desk's publishable photo (`publicPhotoUrl`, with DELIVERED only) live on the award (0022), written
  through `modules/awards`; neither changes `Claim.status`, so neither passes `_follow` or writes a
  CLAIM_UPDATE. Nothing is published here (B23f).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.claims import (
    AWARD_TRANSITIONS,
    CLAIM_STATUSES,
    CONTACT_RETENTION_MS,
    FINAL_STATUSES,
    Attempt,
    NameRefusal,
    Refusal,
    Step,
    admin_set,
    after_attempt,
    award_status_for,
    callback,
    claim_name,
    confirm,
    details_editable,
    drop_status_for,
    forfeits_at_deadline,
    is_overdue,
    name_editable,
    queue_rank,
)
from app.core.clock import from_ms, to_ms
from app.core.hashchain import iso_ms
from app.modules.audit.interface import write as audit_write
from app.modules.awards.interface import (
    AwardState,
    awards_of,
    get_award,
    lock_award,
    set_fulfilment,
    set_public_photo,
    unclaimed_past_deadline,
)
from app.modules.awards.interface import (
    set_photo_consent as set_award_photo_consent,
)
from app.modules.claims import repo
from app.modules.drops.interface import AwardedDrop, lock_awarded, mark_claim_ended, product_names
from app.modules.flags.interface import FlagKey
from app.modules.flags.interface import require as require_flag
from app.modules.notifications.interface import claim_update_row, queue_claim_notice
from app.modules.users.interface import claim_identity, handles_of
from app.shared.db import LIFECYCLE_LOCK_TIMEOUT_MS, LOCK_TIMEOUT_SQLSTATE, db_now_ms, sqlstate_of, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.photo_urls import same_photo

log = get_logger("claims")

QUEUE_LIMIT: Final = 500
JOB_BATCH: Final = 100
UNREACHABLE_NOTICE_TTL: Final = timedelta(days=3)
WORKER_ACTOR: Final = "WORKER"
# one UUIDv5 per round of calls: the G7 notice is sent once a round (notifications' unique key)
_ROUND_NS: Final = uuid.UUID("6b0c1f6e-5d3a-4c2b-9f7e-0b10c1a1d000")

AdminTarget = Literal["DELIVERY_AGREED", "OUT_FOR_DELIVERY", "DELIVERED", "FORFEITED"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ClaimView:
    """The contract's `Claim`. `recipient_name` and `contact_phone` are personal data: for their owner and the
    call desk only. The flags are worked out on the DB clock when the view is built (plan D9)."""

    drop_id: uuid.UUID
    status: str
    # None for an account made by phone while UNCLAIMED (B16c), and once a typed name was purged (B23d)
    recipient_name: str | None
    name_editable: bool
    details_editable: bool
    confirmed_at: datetime | None
    show_delivery_photo: bool  # B23c: the award's (the winner's photo consent)
    contact_phone: str | None
    attempts: int
    last_attempt_at: datetime | None
    agreed_slot: dict[str, Any] | None
    delivered_at: datetime | None
    claim_deadline: datetime

    def __repr__(self) -> str:  # never the name or the phone (rule 11)
        return f"ClaimView(drop_id={self.drop_id}, status={self.status})"


PERSONAL_FIELDS: Final = ("recipientName", "contactPhone")


def claim_json(view: ClaimView, support_number: str) -> dict[str, Any]:
    """The contract's `Claim`, with the personal fields (for the owner or the call desk only)."""
    slot = view.agreed_slot
    return {
        "dropId": str(view.drop_id),
        "status": view.status,
        "recipientName": view.recipient_name,
        "nameEditable": view.name_editable,
        "detailsEditable": view.details_editable,
        "confirmedAt": None if view.confirmed_at is None else iso_ms(view.confirmed_at),
        "showDeliveryPhoto": view.show_delivery_photo,
        "contactPhone": view.contact_phone,
        "attempts": view.attempts,
        "lastAttemptAt": None if view.last_attempt_at is None else iso_ms(view.last_attempt_at),
        "agreedSlot": None if slot is None else {"at": slot["at"], "place": slot.get("place")},
        "deliveredAt": None if view.delivered_at is None else iso_ms(view.delivered_at),
        "claimDeadline": iso_ms(view.claim_deadline),
        "supportNumber": support_number,
    }


def stored_json(body: dict[str, Any]) -> dict[str, Any]:
    """The copy an Idempotency-Key keeps (B10 security review H1/H2): the key tables are append-only and the
    90-day purge can't reach them, so the name, the phone and the place are left out. `with_personal` puts
    them back from the claim as it is now when the key is replayed (after the purge: no phone either)."""
    out = {**body, "recipientName": None, "contactPhone": None}
    if isinstance(out.get("agreedSlot"), dict):
        out["agreedSlot"] = {**out["agreedSlot"], "place": None}
    return out


def with_personal(stored: Any, view: ClaimView) -> dict[str, Any]:
    """A replayed `Claim`: the stored body, with the personal fields read now. A body stored before B23d has
    none of `Claim`'s three later fields: they are filled from the claim as it is now (contract-keeper
    MINOR 2), so a replay is always a whole `Claim`. `showDeliveryPhoto` is always read now (B23c security
    review M4): a retried withdrawal never says "hidden" while a later request showed it."""
    body = dict(stored) if isinstance(stored, dict) else json.loads(stored)
    body.setdefault("nameEditable", view.name_editable)
    body.setdefault("detailsEditable", view.details_editable)
    body.setdefault("confirmedAt", None if view.confirmed_at is None else iso_ms(view.confirmed_at))
    body["showDeliveryPhoto"] = view.show_delivery_photo
    body["recipientName"], body["contactPhone"] = view.recipient_name, view.contact_phone
    if isinstance(body.get("agreedSlot"), dict):
        place = None if view.agreed_slot is None else view.agreed_slot.get("place")
        body["agreedSlot"] = {**body["agreedSlot"], "place": place}
    return body


@dataclass(frozen=True, slots=True)
class AuditEntry:
    action: str
    data: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Change:
    """A claim write's result: the new view, and the audit row to write last (None when nothing changed)."""

    view: ClaimView
    audit: AuditEntry | None


@dataclass(frozen=True, slots=True)
class _Locked:
    drop: AwardedDrop
    award: AwardState
    # the prize_claims row (personal data: never printed), or None while UNCLAIMED / forfeited unclaimed
    claim: Any = field(repr=False)

    @property
    def status(self) -> str:
        return claim_status(None if self.claim is None else self.claim.status, self.award.fulfilment_status)


# ---------------------------------------------------------------- reading
def claim_status(stored: str | None, fulfilment_status: str) -> str:
    """`Claim.status`: the `prize_claims` row's once there is one; before it, FORFEITED if the award was
    forfeited unclaimed, else UNCLAIMED. The one rule of the claim's own view, its locks and B22b's My
    drops."""
    if stored is not None:
        return str(stored)
    return "FORFEITED" if fulfilment_status == "FORFEITED" else "UNCLAIMED"


async def claim_statuses(
    conn: AsyncConnection, winner: uuid.UUID, drop_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """B22b (My drops' `outcome`): `Claim.status` of each of `drop_ids` whose award `winner` won; drops
    they didn't win (or with no award) are left out. Reads the award and the claim's `status` only, never a
    personal column. Unlocked, in the caller's snapshot."""
    if not drop_ids:
        return {}
    rows = await repo.won_statuses(conn, winner, sorted(set(drop_ids)))
    return {r.drop_id: claim_status(r.claim_status, r.fulfilment_status) for r in rows}


@dataclass(frozen=True, slots=True)
class PendingClaim:
    """B22d (`Me.pendingClaim`): a prize whose claim hasn't ended, by its status only (no personal field)."""

    drop_id: uuid.UUID
    code: str
    product_name: str
    status: str
    claim_deadline: datetime


# The award statuses a claim can still leave (UNCLAIMED, CLAIMED): FULFILLED and FORFEITED are final, and the
# award follows the claim (`award_status_for`, in the claim's own transaction; 0011's guard)
_OPEN_AWARDS: Final = sorted(s for s, after in AWARD_TRANSITIONS.items() if after)
# The claims waiting on the winner (UNCLAIMED: confirm the details; UNREACHABLE: "call me back", G7): the ones
# the 14-day job forfeits at their deadline (contract-keeper MINOR 3: they come before those waiting on DROP)
_YOURS: Final = sorted(s for s in CLAIM_STATUSES if forfeits_at_deadline(s))


async def pending_claim(conn: AsyncConnection, winner: uuid.UUID) -> PendingClaim | None:
    """B22d (`Me.pendingClaim`): of `winner`'s awards whose `Claim.status` hasn't ended (not DELIVERED or
    FORFEITED), one waiting on the winner (`_YOURS`: UNCLAIMED, UNREACHABLE) if any, else one waiting on
    DROP; the oldest of them (`closed_at`, then the drop id); None if there is none. `Claim.status` is
    `claim_status`, the one rule (the claim's own view, My drops). Reads the award, the claim's `status`, the
    drop's code and the product's name only, never a personal column. Unlocked, in the caller's snapshot."""
    row = await repo.pending(
        conn, winner, open_awards=_OPEN_AWARDS, final=sorted(FINAL_STATUSES), yours=_YOURS
    )
    if row is None:
        return None
    # never final: the SQL keeps a stored status that isn't, and an open award without a claim is UNCLAIMED
    status = claim_status(row.claim_status, row.fulfilment_status)
    return PendingClaim(row.drop_id, str(row.code), str(row.product_name), status, row.claim_deadline)


def _forbidden() -> ProblemError:
    return ProblemError(ErrorCode.FORBIDDEN, 403, "only the winner of this drop can see or claim its prize")


async def winner_award(conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID) -> AwardState:
    """The award if `user_id` won it, else 403 (also when the drop has no award or doesn't exist).
    Unlocked."""
    award = await get_award(conn, drop_id)
    if award is None or award.winner_user_id != user_id:
        raise _forbidden()
    return award


async def _view(conn: AsyncConnection, award: AwardState, claim: Any, now: datetime) -> ClaimView:
    """The claim as the contract's `Claim`, its flags on `now` (the DB clock)."""
    stats = await repo.attempt_stats(conn, [award.drop_id])
    count, last = stats.get(award.drop_id, (0, None))
    if claim is not None:
        status, typed, name = str(claim.status), bool(claim.name_typed), claim.recipient_name
        phone, slot = claim.contact_phone, _slot(claim.agreed_slot)
        delivered, confirmed = claim.delivered_at, claim.confirmed_at
    else:
        who = await claim_identity(conn, award.winner_user_id)
        status = claim_status(None, award.fulfilment_status)
        forfeited = status == "FORFEITED"
        typed, name = who.display_name is None, who.display_name  # a phone account types it (O16)
        phone = None if forfeited else who.msisdn  # E1's prefill: the owner's own number (plan D6)
        slot, delivered, confirmed = None, None, None
    window = {"now_ms": _ms(now), "deadline_ms": _ms(award.claim_deadline)}
    return ClaimView(
        drop_id=award.drop_id,
        status=status,
        recipient_name=None if name is None else str(name),  # never the text "None" (B16c, B23d)
        name_editable=name_editable(status, typed=typed, **window),
        details_editable=details_editable(status, **window),
        confirmed_at=confirmed,
        show_delivery_photo=award.show_delivery_photo,
        contact_phone=phone,
        attempts=count,
        last_attempt_at=last,
        agreed_slot=slot,
        delivered_at=delivered,
        claim_deadline=award.claim_deadline,
    )


def _slot(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = json.loads(raw)
    return dict(raw)


async def view_for_winner(conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID) -> ClaimView:
    """`GET /awards/{dropId}`, in the caller's snapshot."""
    award = await winner_award(conn, user_id, drop_id)
    return await _view(conn, award, await repo.get(conn, drop_id), await db_now_ms(conn))


async def current_view(conn: AsyncConnection, drop_id: uuid.UUID) -> ClaimView:
    """The claim as it is now (a call desk replay; the caller's role was checked)."""
    award = await get_award(conn, drop_id)
    if award is None:
        raise _no_award()
    return await _view(conn, award, await repo.get(conn, drop_id), await db_now_ms(conn))


# ---------------------------------------------------------------- locking and refusing
async def _lock(conn: AsyncConnection, drop_id: uuid.UUID) -> _Locked | None:
    """Lock order: drop → award → claim (rule 3). None when the drop has no award."""
    drop = await lock_awarded(conn, drop_id)
    if drop is None:
        return None
    award = await lock_award(conn, drop_id)
    if award is None:
        return None
    return _Locked(drop, award, await repo.lock(conn, drop_id))


def _refused(refusal: Refusal, status: str) -> ProblemError:
    if refusal.reason == "DEADLINE_PASSED":
        return ProblemError(ErrorCode.INVALID_STATE, 409, "the claim deadline has passed")
    if refusal.reason == "NOT_REACHED":
        return ProblemError(
            ErrorCode.INVALID_STATE,
            409,
            "nobody was reached in this round of calls: log a REACHED call first",
        )
    return ProblemError(ErrorCode.INVALID_STATE, 409, f"not possible while the claim is {status}")


def _ms(value: datetime) -> int:
    return to_ms(value)


async def _claim_now(conn: AsyncConnection, locked: _Locked) -> datetime:
    """The DB clock after the locks (rule 2), never before the claim's round or its last call: a step back of
    the database clock can't put a call before its round or move a round back (concurrency review L1)."""
    now = await db_now_ms(conn)
    if locked.claim is None:
        return now
    stats = await repo.attempt_stats(conn, [locked.award.drop_id])
    last = stats.get(locked.award.drop_id, (0, None))[1]
    return max(t for t in (now, locked.claim.round_started_at, last) if t is not None)


async def _round(conn: AsyncConnection, locked: _Locked) -> list[Attempt]:
    if locked.claim is None:
        return []
    rows = await repo.attempts_since(conn, locked.award.drop_id, locked.claim.round_started_at)
    return [Attempt(_ms(r.attempted_at), r.outcome) for r in rows]


async def _write(
    conn: AsyncConnection,
    locked: _Locked,
    step: Step,
    now: datetime,
    *,
    name: str | None = None,
    phone: str | None = None,
    slot: dict[str, Any] | None = None,
    proof: dict[str, Any] | None = None,
) -> None:
    """Store a step on an existing claim row and move the award and the drop with it."""
    claim = locked.claim
    final = step.status in ("DELIVERED", "FORFEITED")
    await repo.update(
        conn,
        locked.award.drop_id,
        status=step.status,
        name=claim.recipient_name if name is None else name,
        phone=claim.contact_phone if phone is None else phone,
        round_started_at=now if step.new_round else claim.round_started_at,
        agreed_slot=_slot(claim.agreed_slot) if slot is None else slot,
        delivered_at=now if step.status == "DELIVERED" else claim.delivered_at,
        proof=_slot(claim.proof) if proof is None else proof,
        finished_at=now if final and step.changed else claim.finished_at,
        now=now,
    )
    await _follow(conn, locked, step.status)


async def _follow(conn: AsyncConnection, locked: _Locked, claim_status: str) -> None:
    """The award's and the drop's status follow the claim's (plan D13). Every change of `Claim.status` passes
    here (`repo.insert` and `repo.update` are called only before it; the 90-day purge changes no status), so
    here a change from the status read under the locks writes the winner's CLAIM_UPDATE (B22f), before the key
    store and the audit row: the status only, never a personal field."""
    await set_fulfilment(conn, locked.award, award_status_for(claim_status))
    drop_status = drop_status_for(claim_status)
    if drop_status in ("FULFILLED", "FORFEITED") and locked.drop.status == "AWARDED":
        await mark_claim_ended(conn, locked.drop.id, drop_status)  # type: ignore[arg-type]
    if claim_status != locked.status:
        await claim_update_row(conn, locked.award.winner_user_id, locked.award.drop_id, claim_status)


async def _reload(conn: AsyncConnection, locked: _Locked, now: datetime) -> ClaimView:
    award = await get_award(conn, locked.award.drop_id)
    if award is None:  # pragma: no cover - locked
        raise RuntimeError("the award vanished")
    return await _view(conn, award, await repo.get(conn, award.drop_id), now)


# ---------------------------------------------------------------- the winner
def _name_refused(refusal: NameRefusal) -> ProblemError:
    if refusal.reason == "NAME_REQUIRED":
        detail = "this account has no telebirr KYC name: send the recipient's name (recipientName)"
        return ProblemError(ErrorCode.NAME_REQUIRED, 422, detail)
    detail = "the recipient name is this account's telebirr KYC name and can't be sent or changed"
    return ProblemError(ErrorCode.NAME_LOCKED, 422, detail)


async def confirm_details(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    drop_id: uuid.UUID,
    contact_phone: str,
    recipient_name: str | None = None,
) -> Change:
    """`POST /awards/{dropId}/claim`: E1 → DETAILS_CONFIRMED, or a new contact phone or typed name. The state
    and the deadline are checked first (409), then the name (B23d: 422 NAME_REQUIRED / NAME_LOCKED). The
    audit rows say whether the name was typed or changed, never the name."""
    locked = await _lock(conn, drop_id)
    if locked is None or locked.award.winner_user_id != user_id:  # pragma: no cover - checked unlocked first
        raise _forbidden()
    now = await _claim_now(conn, locked)
    before = locked.status
    step = confirm(before, now_ms=_ms(now), deadline_ms=_ms(locked.award.claim_deadline))
    if isinstance(step, Refusal):
        raise _refused(step, before)
    if locked.claim is None:
        who = await claim_identity(conn, user_id)
        typed = who.display_name is None  # an account made by phone has no KYC name (B16c): it types one
        name = claim_name(typed=typed, current=who.display_name, sent=recipient_name)
        if isinstance(name, NameRefusal):
            raise _name_refused(name)
        await repo.insert(conn, drop_id, name, contact_phone, now, typed=typed)
        await _follow(conn, locked, step.status)
        own = contact_phone == who.msisdn
        data = {"from": before, "to": step.status, "ownNumber": own, "nameTyped": typed}
        return Change(await _reload(conn, locked, now), AuditEntry("claim.details_confirmed", data))
    current = locked.claim.recipient_name
    name = claim_name(typed=bool(locked.claim.name_typed), current=current, sent=recipient_name)
    if isinstance(name, NameRefusal):
        raise _name_refused(name)
    phone_changed, name_changed = contact_phone != locked.claim.contact_phone, name != current
    if not phone_changed and not name_changed and not step.changed:
        return Change(await _reload(conn, locked, now), None)
    await _write(conn, locked, step, now, name=name, phone=contact_phone)
    data = {"from": before, "to": step.status, "phoneChanged": phone_changed, "nameChanged": name_changed}
    return Change(await _reload(conn, locked, now), AuditEntry("claim.contact_changed", data))


async def request_callback(conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID) -> Change:
    """`POST /awards/{dropId}/callback` (G7 "call me again")."""
    locked = await _lock(conn, drop_id)
    if locked is None or locked.award.winner_user_id != user_id:  # pragma: no cover - checked unlocked first
        raise _forbidden()
    now = await _claim_now(conn, locked)
    before = locked.status
    step = callback(before, now_ms=_ms(now), deadline_ms=_ms(locked.award.claim_deadline))
    if isinstance(step, Refusal):
        raise _refused(step, before)
    if not step.changed:
        return Change(await _reload(conn, locked, now), None)
    await _write(conn, locked, step, now)
    audit = AuditEntry("claim.callback_requested", {"from": before, "to": step.status})
    return Change(await _reload(conn, locked, now), audit)


async def set_photo_consent(
    conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID, show: bool
) -> Change:
    """`PUT /awards/{dropId}/photo-consent` (O24, B23c): the winner shows or hides the delivery photo on
    `GET /winners`, at any time (UNCLAIMED, past the deadline, forfeited: a forfeited win never has a photo).
    The claim flow's locks (drop → award → claim), then the award's column; no status change, so no
    CLAIM_UPDATE. The value it already has changes nothing and writes no audit row; a change writes
    `claim.photo_consent` `{show}`."""
    locked = await _lock(conn, drop_id)
    if locked is None or locked.award.winner_user_id != user_id:  # pragma: no cover - checked unlocked first
        raise _forbidden()
    now = await _claim_now(conn, locked)
    if show == locked.award.show_delivery_photo:
        return Change(await _reload(conn, locked, now), None)
    await set_award_photo_consent(conn, locked.award, show)
    return Change(await _reload(conn, locked, now), AuditEntry("claim.photo_consent", {"show": show}))


# ---------------------------------------------------------------- the call desk
def _no_award() -> ProblemError:
    return ProblemError(ErrorCode.NOT_FOUND, 404, "this drop has no award")


async def log_attempt(
    conn: AsyncConnection,
    admin_id: uuid.UUID,
    drop_id: uuid.UUID,
    outcome: str,
    note: str | None,
    *,
    push_available: bool,
) -> Change:
    """`POST /admin/claims/{dropId}/attempts`. Entering UNREACHABLE queues the G7 notice to the winner."""
    if await get_award(conn, drop_id) is None:  # unlocked first: a wrong id never locks a live drop
        raise _no_award()
    locked = await _lock(conn, drop_id)
    if locked is None:  # pragma: no cover - awards are never deleted
        raise _no_award()
    now = await _claim_now(conn, locked)
    before = locked.status
    attempt = Attempt(_ms(now), outcome)  # type: ignore[arg-type]
    step = after_attempt(before, [*await _round(conn, locked), attempt])
    if isinstance(step, Refusal):
        raise _refused(step, before)
    await repo.insert_attempt(conn, uuid7(), drop_id, admin_id, now, outcome, note)
    if step.changed:
        await _write(conn, locked, step, now)
    if step.unreachable_entered:
        round_start = now if step.new_round else locked.claim.round_started_at
        await queue_claim_notice(
            conn,
            user_id=locked.award.winner_user_id,
            drop_id=drop_id,
            ref_id=uuid.uuid5(_ROUND_NS, f"{drop_id}:{_ms(round_start)}"),
            product=locked.drop.product_name,
            now=now,
            expires_at=now + UNREACHABLE_NOTICE_TTL,
            push_available=push_available,
        )
    audit = AuditEntry("claim.attempt_logged", {"outcome": outcome, "from": before, "to": step.status})
    return Change(await _reload(conn, locked, now), audit)


@dataclass(frozen=True, slots=True)
class AdminUpdate:
    """`PATCH /admin/claims/{dropId}`; the schema checked which fields come with which status."""

    status: AdminTarget
    slot_at: datetime | None = None
    place: str | None = None
    photo_url: str | None = None
    public_photo_url: str | None = None  # B23c: only with DELIVERED (the schema), checked against MEDIA_HOST
    reason: str | None = None

    def __repr__(self) -> str:  # never the place (an address)
        return f"AdminUpdate(status={self.status})"


async def admin_update(
    conn: AsyncConnection, admin_id: uuid.UUID, drop_id: uuid.UUID, cmd: AdminUpdate
) -> Change:
    """`PATCH /admin/claims/{dropId}` (OPS). Shipping (OUT_FOR_DELIVERY) needs `PRIZE_FULFILLMENT_ENABLED`
    (plan D16; 0011's trigger refuses it too); recording the delivery of a prize already out does not."""
    if await get_award(conn, drop_id) is None:  # unlocked first: a wrong id never locks a live drop
        raise _no_award()
    locked = await _lock(conn, drop_id)
    if locked is None:  # pragma: no cover - awards are never deleted
        raise _no_award()
    if cmd.status == "OUT_FOR_DELIVERY":
        await require_flag(conn, FlagKey.PRIZE_FULFILLMENT_ENABLED)
    now = await _claim_now(conn, locked)
    before = locked.status
    step = admin_set(before, cmd.status, await _round(conn, locked))
    if isinstance(step, Refusal):
        raise _refused(step, before)
    data: dict[str, Any] = {"from": before, "to": step.status}
    if cmd.status == "FORFEITED":
        await _forfeit(conn, locked, now)
        data["reason"] = cmd.reason
        return Change(await _reload(conn, locked, now), AuditEntry("claim.forfeited", data))
    slot = None
    if cmd.status == "DELIVERY_AGREED" and cmd.slot_at is not None:
        slot = {"at": iso_ms(cmd.slot_at), "place": cmd.place}
        data["slotAt"] = slot["at"]
    proof = None
    if cmd.status == "DELIVERED":
        proof = {"photoUrl": cmd.photo_url, "idChecked": True, "agentId": str(admin_id)}
        data["idChecked"] = True
    if cmd.public_photo_url is not None:
        await _never_a_proof(conn, cmd.public_photo_url)
    await _write(conn, locked, step, now, slot=slot, proof=proof)
    if cmd.public_photo_url is not None:  # B23c: on the award `_write` just made FULFILLED; never audited
        await set_public_photo(conn, locked.award, cmd.public_photo_url)
        data["publicPhoto"] = True
    return Change(await _reload(conn, locked, now), AuditEntry("claim.updated", data))


async def _never_a_proof(conn: AsyncConnection, public_photo_url: str) -> None:
    """B23c (security review M1): the public photo names no claim's ID-check photo, of this drop or any
    other, however spelled (`same_photo`); this request's own proof was refused by the schema. 422 VALIDATION,
    nothing written. B23f re-checks by content when it publishes."""
    if any(same_photo(public_photo_url, proof) for proof in await repo.proof_photo_urls(conn)):
        error = {
            "loc": ["body", "publicPhotoUrl"],
            "msg": "publicPhotoUrl must not be an ID-check photo (a claim's proof.photoUrl)",
            "type": "value_error",
        }
        raise ProblemError(ErrorCode.VALIDATION, 422, "Request validation failed", errors=[error])


async def _forfeit(conn: AsyncConnection, locked: _Locked, now: datetime) -> None:
    if locked.claim is not None:
        await _write(conn, locked, Step("FORFEITED", False, True), now)
    else:
        await _follow(conn, locked, "FORFEITED")


@dataclass(frozen=True, slots=True)
class QueueRow:
    drop_id: uuid.UUID
    product_name: str
    winner_handle: str
    recipient_name: str | None  # an open claim always has one; None only after a typed name's purge
    contact_phone: str | None
    status: str
    attempts: int
    last_attempt_at: datetime | None
    claim_deadline: datetime
    overdue: bool

    def __repr__(self) -> str:
        return f"QueueRow(drop_id={self.drop_id}, status={self.status})"


async def call_queue(conn: AsyncConnection, now: datetime) -> list[QueueRow]:
    """`GET /admin/claims` (OPS, SUPPORT): open claims, callbacks first, earliest deadline first, at most
    500."""
    claims = await repo.open_claims(conn)
    ids = [c.drop_id for c in claims]
    awards = await awards_of(conn, ids)
    stats = await repo.attempt_stats(conn, ids)
    names = await product_names(conn, ids)
    handles = await handles_of(conn, [a.winner_user_id for a in awards.values()])
    rows: list[QueueRow] = []
    for c in claims:
        award = awards.get(c.drop_id)
        if award is None:  # pragma: no cover - FK
            continue
        count, last = stats.get(c.drop_id, (0, None))
        rows.append(
            QueueRow(
                c.drop_id,
                names.get(c.drop_id, ""),
                handles.get(award.winner_user_id, ""),
                None if c.recipient_name is None else str(c.recipient_name),
                c.contact_phone,
                str(c.status),
                count,
                last,
                award.claim_deadline,
                is_overdue(str(c.status), now_ms=_ms(now), deadline_ms=_ms(award.claim_deadline)),
            )
        )
    rows.sort(key=lambda r: (queue_rank(r.status), r.claim_deadline, str(r.drop_id)))
    return rows[:QUEUE_LIMIT]


def queue_json(row: QueueRow) -> dict[str, Any]:
    return {
        "dropId": str(row.drop_id),
        "productName": row.product_name,
        "winnerHandle": row.winner_handle,
        "recipientName": row.recipient_name,
        "contactPhone": row.contact_phone,
        "status": row.status,
        "attempts": row.attempts,
        "lastAttemptAt": None if row.last_attempt_at is None else iso_ms(row.last_attempt_at),
        "claimDeadline": iso_ms(row.claim_deadline),
        "overdue": row.overdue,
    }


# ---------------------------------------------------------------- the worker's jobs
async def forfeit_expired(engine: AsyncEngine) -> int:
    """The 14-day job (plan D1): awards past their deadline that are UNCLAIMED or UNREACHABLE → FORFEITED. One
    transaction per drop, in the claim flow's lock order; the deadline and the status are checked again under
    the locks on the DB clock. Audited as the WORKER."""
    async with tx(engine) as conn:
        now = await db_now_ms(conn)
        candidates = await unclaimed_past_deadline(conn, now, limit=JOB_BATCH)
        unreachable = await repo.unreachable_drop_ids(conn, limit=10 * JOB_BATCH)
        due = await awards_of(conn, unreachable)
        candidates += [d for d, a in due.items() if a.claim_deadline <= now][:JOB_BATCH]
    forfeited = 0
    for drop_id in candidates:
        try:
            forfeited += await _forfeit_one(engine, drop_id)
        except DBAPIError as exc:  # one busy claim waits for the next run; the rest go on (ledger review L5)
            if sqlstate_of(exc) != LOCK_TIMEOUT_SQLSTATE:
                raise
            log.warning("claims.forfeit_busy", drop_id=str(drop_id))
    if forfeited:
        log.info("claims.forfeited", forfeited=forfeited)
    return forfeited


async def _forfeit_one(engine: AsyncEngine, drop_id: uuid.UUID) -> int:
    """One drop, in its own transaction and the claim flow's lock order; the deadline and the status are
    checked again under the locks on the DB clock."""
    async with tx(engine, lock_timeout_ms=LIFECYCLE_LOCK_TIMEOUT_MS) as conn:
        locked = await _lock(conn, drop_id)
        if locked is None:  # pragma: no cover - awards are never deleted
            return 0
        now = await db_now_ms(conn)
        before = locked.status
        if now < locked.award.claim_deadline or not forfeits_at_deadline(before):
            return 0  # a claim or a callback got in first
        await _forfeit(conn, locked, now)
        await audit_write(
            conn,
            actor_type=WORKER_ACTOR,
            actor_id=None,
            action="claim.forfeited",
            entity="claim",
            entity_id=drop_id,
            data={"from": before, "to": "FORFEITED", "reason": "claim deadline passed"},
        )
        return 1


async def purge_contacts(engine: AsyncEngine, *, limit: int = 500) -> int:
    """The 90-day purge (TDD §8.2, plan D3): ended claims lose the contact phone and the slot's place. One
    transaction, one audit row per claim (no phone in it)."""
    async with tx(engine) as conn:
        now = await db_now_ms(conn)
        ids = await repo.lock_purge_due(conn, from_ms(_ms(now) - CONTACT_RETENTION_MS), limit)
        if not ids:
            return 0
        await repo.purge(conn, ids, now)
        for drop_id in ids:
            await audit_write(
                conn,
                actor_type=WORKER_ACTOR,
                actor_id=None,
                action="claim.contact_purged",
                entity="claim",
                entity_id=drop_id,
                data={"after": "90 days"},
            )
    log.info("claims.contacts_purged", purged=len(ids))
    return len(ids)
