# ADR-013 — Two-admin approvals for drop commands and ledger adjustments

Nov 21, 2026 · B07 (plan D8, D9, D18) · Status: accepted

## Context
PRD §8: pause and cancel need "two people"; "nobody can both schedule a drop and approve its cancellation";
manual adjustments need "reason + second approver, never above ETB 1,000". TDD §7.3: pause, resume and cancel
need a second approver. The contract (0.3.0) already had `approvalId` on the command body, a 202 "awaiting
approval" and `NEEDS_APPROVAL`, without saying how they fit. The ADR-009 amendment asks for a database guard: an
`ADMIN_ADJUSTMENT` needs an approved record from two different admins, and each approval backs at most one entry.

## Decision
- **One table, `admin_approvals`** (migration 0005), for drop commands (`DROP_PAUSE`, `DROP_RESUME`,
  `DROP_CANCEL`: a drop) and ledger adjustments (`ADMIN_ADJUSTMENT`: a user and a signed amount, at most
  ETB 1,000). Owned by `modules/approvals`.
- **Its write guard** (`guard_admin_approval_write`): a row is inserted PENDING by its requester; the only
  updates are PENDING → APPROVED (by another admin, while `clock_timestamp() < expires_at`) and PENDING → EXPIRED
  (once it is past); nothing else changes; no DELETE (grant and trigger). One PENDING row per (drop, kind).
- **The flow** on `POST /v1/admin/drops/{dropId}/{pause|resume|cancel}`:
  1. Admin A sends the command without `approvalId` → **202 `AdminApproval`** (PENDING, expires after
     `ADMIN_APPROVAL_TTL_S`, 15 min). Nothing about the drop changes. The 202 is stored for idempotent replay.
  2. Admin B sends the same command with that `approvalId` → in one transaction: the drop `FOR UPDATE`, the
     approval `FOR UPDATE`, the checks, PENDING → APPROVED, the command (and, for a cancel, every refund), the
     audit row naming both → **200 `AdminDropRow`**. Any refusal rolls it all back and leaves the request PENDING.
  3. `NEEDS_APPROVAL` (409) answers an admin approving their own request, or approving the cancel of a drop they
     created or published (found in the hash-chained audit log). The scheduler may request a cancel.
  4. `INVALID_STATE` (409): the command doesn't apply (any more), another request is pending, the approval
     expired or was used. 422: an `approvalId` that isn't a UUID, doesn't exist, or is for another drop or
     command.
  5. `AdminDropRow.pendingApprovals` lists the live requests, for the console's Approve button.
- **The requester's reason is public** for pause and cancel (WS `paused` / `cancelled`, `DropResult.
  cancelReason`, stored as `drops.cancel_reason`); the approver's reason is their audit note. Both are refused
  when they hold personal data (the B05 rule: they are in the permanent audit log).
- **Ledger adjustments**: `require_approved_admin_adjustment` (BEFORE INSERT ON `ledger_entries`) refuses an
  `ADMIN_ADJUSTMENT` unless `ref_id` names an APPROVED adjustment approval for the same user and signed amount,
  approved by someone other than its requester; a unique index lets each approval back one entry. Still outside
  the flags (corrections must work with them off). `modules/approvals` has `request_adjustment` /
  `approve_adjustment`; no route uses them yet (no adjustment API in the contract).
- Roles: ADMIN and OPS request and approve drop commands.

## Consequences
- With two admins, the one who scheduled a drop requests its cancel and the other approves.
- An approval request can sit for up to 15 min; after that it must be requested again.
- The guards stop bugs and misuse of the app role's normal paths. A fully compromised app role could still
  write both rows of a forged approval (the app role writes the table): ADR-009 already rejected a separate DB
  role for this; signing approvals at the admin identity proxy would be the next step.
- Rejected: the first call answering 409 `NEEDS_APPROVAL` with the id in the problem body (4xx answers are not
  stored, so a retry would make a second request); a separate approve endpoint (the contract already carries
  `approvalId` on the command).
