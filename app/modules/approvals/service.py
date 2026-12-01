"""Two-admin approvals (B07, ADR-013; PRD §8 "two people"; ADR-009 amendment).

- **Drop commands** (pause, resume, cancel; B25: postpone, with its requested start): admin A's request is a
  PENDING row (`request_command`); admin B approves it with `lock_for_approval` + `check_approval` +
  `mark_approved`, in the transaction that applies the command, so the approval and the change commit
  together (a failed apply leaves the request PENDING). One PENDING request per drop, command and requester,
  so nobody can hold the slot for everyone; applying one sets the others for that command aside
  (SUPERSEDED). A request expires after `ADMIN_APPROVAL_TTL_S` (at most 24 h, also a DB CHECK).
- **Ledger adjustments** (`ADMIN_ADJUSTMENT`): `request_adjustment` + `approve_adjustment` make the APPROVED
  row that migration 0005's ledger trigger requires (same user and signed amount, another admin, one entry
  per approval). No route uses them yet (no adjustment API in the contract; plan D18).

Every function runs in the caller's transaction and never commits. Lock order: the drop row first (the
caller), then the approval row. Rules for who may approve: never the requester (`NEEDS_APPROVAL`); for a
cancel, never the admin who created the drop (the caller checks that with the audit log, D9 and D29); for a
postpone, any other admin (the owner, 1 Dec 2026: the creator rule doesn't apply).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import require_aware, to_ms
from app.core.money import Santim, require_int
from app.modules.approvals import repo
from app.shared.db import sqlstate_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7
from app.shared.redaction import public_text_problem

Kind = Literal["DROP_PAUSE", "DROP_RESUME", "DROP_CANCEL", "DROP_POSTPONE", "ADMIN_ADJUSTMENT"]
Command = Literal["pause", "resume", "cancel", "postpone"]
KIND_OF_COMMAND: Final[dict[str, Kind]] = {
    "pause": "DROP_PAUSE",
    "resume": "DROP_RESUME",
    "cancel": "DROP_CANCEL",
    "postpone": "DROP_POSTPONE",  # B25 (0023): carries the requested start
}
COMMAND_OF_KIND: Final[dict[str, str]] = {k: c for c, k in KIND_OF_COMMAND.items()}
ADJUSTMENT_CAP_SANTIM: Final = 100_000  # PRD §8: manual adjustments never above ETB 1,000 (DB CHECK too)
_CHECK_VIOLATION: Final = "23514"
MIN_TTL: Final = timedelta(seconds=60)
MAX_TTL: Final = timedelta(hours=24)  # migration 0005 CHECKs it too


@dataclass(frozen=True, slots=True)
class Approval:
    id: uuid.UUID
    kind: str
    drop_id: uuid.UUID | None
    user_id: uuid.UUID | None
    amount_santim: Santim | None
    reason: str
    requested_by: uuid.UUID
    requested_at: datetime
    expires_at: datetime
    status: str
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    approval_note: str | None
    start_at: datetime | None = None  # B25: a postpone's requested start (0023: set exactly for postpones)

    @property
    def command(self) -> str | None:
        """pause / resume / cancel / postpone for a drop command, None for an adjustment."""
        return COMMAND_OF_KIND.get(self.kind)


def _approval(row: Any) -> Approval:
    return Approval(
        id=row.id,
        kind=row.kind,
        drop_id=row.drop_id,
        user_id=row.user_id,
        amount_santim=None if row.amount_santim is None else Santim(int(row.amount_santim)),
        reason=row.reason,
        requested_by=row.requested_by,
        requested_at=row.requested_at,
        expires_at=row.expires_at,
        status=row.status,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        approval_note=row.approval_note,
        start_at=row.start_at,
    )


def _check_reason(reason: str, name: str) -> None:
    """5-500 characters, nothing personal (the API checks this too; this covers every other caller)."""
    if not isinstance(reason, str) or not 5 <= len(reason) <= 500:
        raise ValueError(f"{name} must be 5-500 characters")
    problem = public_text_problem(reason)
    if problem is not None:
        raise ValueError(f"{name} must not contain {problem}")


def _check_ttl(ttl: timedelta) -> None:
    if not isinstance(ttl, timedelta) or not MIN_TTL <= ttl <= MAX_TTL:
        raise ValueError("an approval request is open for 60 s to 24 h")


async def request_command(
    conn: AsyncConnection,
    command: str,
    drop_id: uuid.UUID,
    *,
    reason: str,
    requested_by: uuid.UUID,
    now: datetime,
    ttl: timedelta,
    start_at: datetime | None = None,
) -> Approval:
    """A PENDING pause / resume / cancel / postpone request (the caller checked the drop's state, unlocked). A
    request whose time ran out is marked EXPIRED first; the same admin's live one → 409 `INVALID_STATE`. Other
    admins may have their own. A postpone carries its requested `start_at` (millisecond-aligned, as 0023
    CHECKs), and only a postpone does."""
    kind = KIND_OF_COMMAND[command]
    _check_reason(reason, "reason")
    _check_ttl(ttl)
    require_aware(now)
    if (command == "postpone") != (start_at is not None):
        raise ValueError("a postpone request carries its start, and only a postpone does")
    if start_at is not None:
        require_aware(start_at)
    await repo.expire_stale(conn, drop_id, kind, now)
    row = await repo.insert_command(
        conn,
        approval_id=uuid7(),
        kind=kind,
        drop_id=drop_id,
        reason=reason,
        requested_by=requested_by,
        now=now,
        expires_at=now + ttl,
        start_at=start_at,
    )
    if row is None:
        raise ProblemError(
            ErrorCode.INVALID_STATE,
            409,
            f"your {command} request for this drop is already waiting for approval",
        )
    return _approval(row)


async def request_adjustment(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount_santim: int,
    *,
    reason: str,
    requested_by: uuid.UUID,
    now: datetime,
    ttl: timedelta,
) -> Approval:
    """A PENDING `ADMIN_ADJUSTMENT` request for `amount_santim` (signed: > 0 credits, < 0 debits; at most
    ETB 1,000 either way). Book it, once approved, with `ref_type ADMIN` and `ref_id` = the approval id."""
    value = require_int(amount_santim, "amount_santim")
    if value == 0 or abs(value) > ADJUSTMENT_CAP_SANTIM:
        raise ValueError(f"an adjustment is 1..{ADJUSTMENT_CAP_SANTIM} santim either way")
    _check_reason(reason, "reason")
    _check_ttl(ttl)
    require_aware(now)
    row = await repo.insert_adjustment(
        conn,
        approval_id=uuid7(),
        user_id=user_id,
        amount_santim=value,
        reason=reason,
        requested_by=requested_by,
        now=now,
        expires_at=now + ttl,
    )
    return _approval(row)


async def lock_for_approval(conn: AsyncConnection, approval_id: uuid.UUID) -> Approval | None:
    """`FOR UPDATE` on the approval row (after the caller's drop lock)."""
    row = await repo.lock(conn, approval_id)
    return None if row is None else _approval(row)


def _bad_approval_id(detail: str) -> ProblemError:
    return ProblemError(
        ErrorCode.VALIDATION,
        422,
        detail,
        errors=[{"loc": ["body", "approvalId"], "msg": detail, "type": "approval"}],
    )


def check_approval(
    approval: Approval | None,
    *,
    command: str,
    drop_id: uuid.UUID,
    approver: uuid.UUID,
    now: datetime,
) -> Approval:
    """The approval this admin may give now, or the problem to answer: 422 for an approval of another drop or
    command (or none), 409 `INVALID_STATE` when it expired or was used, 409 `NEEDS_APPROVAL` when the
    approver made the request."""
    if approval is None or approval.command != command or approval.drop_id != drop_id:
        raise _bad_approval_id(f"no {command} request with this approvalId for this drop")
    if approval.status == "APPROVED":
        raise ProblemError(ErrorCode.INVALID_STATE, 409, "this approval was already used")
    if approval.status == "SUPERSEDED":
        raise ProblemError(
            ErrorCode.INVALID_STATE, 409, f"another admin's {command} request for this drop was applied"
        )
    if approval.status == "EXPIRED" or to_ms(approval.expires_at) <= to_ms(now):
        raise ProblemError(ErrorCode.INVALID_STATE, 409, "this request has expired; request it again")
    if approval.requested_by == approver:
        raise ProblemError(ErrorCode.NEEDS_APPROVAL, 409, "another admin must approve your request")
    return approval


async def mark_approved(
    conn: AsyncConnection, approval: Approval, *, approver: uuid.UUID, note: str, now: datetime
) -> Approval:
    """PENDING → APPROVED by `approver`, in the transaction that applies what was approved. The 0005 guard
    refuses it once `expires_at` has passed on the DB clock: that answers 409 `INVALID_STATE` too."""
    _check_reason(note, "note")
    try:
        row = await repo.approve(conn, approval.id, approver, note, now)
    except DBAPIError as exc:
        if (
            sqlstate_of(exc) == _CHECK_VIOLATION
        ):  # expired between the check and the update (or the requester)
            raise ProblemError(
                ErrorCode.INVALID_STATE, 409, "this request has expired; request it again"
            ) from None
        raise
    if row is None:  # pragma: no cover - the caller holds the row lock and saw it PENDING
        raise RuntimeError("approval changed under its own lock (caller bug)")
    if approval.drop_id is not None:  # the other admins' requests for this command can't apply later
        await repo.supersede_others(conn, approval.id, approval.drop_id, approval.kind)
    return _approval(row)


async def approve_adjustment(
    conn: AsyncConnection, approval_id: uuid.UUID, *, approver: uuid.UUID, note: str, now: datetime
) -> Approval:
    """Approve a PENDING `ADMIN_ADJUSTMENT` request (another admin, before it expires). The caller books the
    entry in the same transaction."""
    approval = await lock_for_approval(conn, approval_id)
    if approval is None or approval.kind != "ADMIN_ADJUSTMENT":
        raise _bad_approval_id("no adjustment request with this approvalId")
    if approval.status != "PENDING" or to_ms(approval.expires_at) <= to_ms(now):
        raise ProblemError(ErrorCode.INVALID_STATE, 409, "this request has expired or was already used")
    if approval.requested_by == approver:
        raise ProblemError(ErrorCode.NEEDS_APPROVAL, 409, "another admin must approve your request")
    return await mark_approved(conn, approval, approver=approver, note=note, now=now)


async def pending_for_drops(
    conn: AsyncConnection, drop_ids: list[uuid.UUID], now: datetime
) -> dict[uuid.UUID, list[Approval]]:
    """Live PENDING requests per drop (expired ones left out), oldest first; drops with none → []."""
    out: dict[uuid.UUID, list[Approval]] = defaultdict(list)
    if drop_ids:
        for row in await repo.pending_for_drops(conn, drop_ids, now):
            out[row.drop_id].append(_approval(row))
    return {d: out.get(d, []) for d in drop_ids}
