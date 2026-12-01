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
- **Its write guard** (`guard_admin_approval_write`): a row is inserted PENDING by its requester, stamped
  with the DB clock and open for at most 24 h; the only updates are PENDING → APPROVED (by another admin, while
  `clock_timestamp() < expires_at`, stamped with the DB clock), PENDING → EXPIRED (once it is past) and PENDING
  → SUPERSEDED (another request for the same command on that drop was approved); nothing else changes; no
  DELETE (grant and trigger). **One PENDING row per (drop, kind, requester)** (security review): one admin, or a
  stolen admin token, can't hold the pause or cancel of a drop for everyone; other admins make their own
  requests. Applying one sets the others for that command aside, so none applies a stale intent later.
- **The flow** on `POST /v1/admin/drops/{dropId}/{pause|resume|cancel}`:
  1. Admin A sends the command without `approvalId` → **202 `AdminApproval`** (PENDING, expires after
     `ADMIN_APPROVAL_TTL_S`, 15 min). Nothing about the drop changes. The 202 is stored for idempotent replay.
  2. Admin B sends the same command with that `approvalId` → in one transaction: the drop `FOR UPDATE`, the
     approval `FOR UPDATE`, the checks, PENDING → APPROVED, the command (and, for a cancel, every refund), the
     audit row naming both → **200 `AdminDropRow`**. Any refusal rolls it all back and leaves the request PENDING.
  3. `NEEDS_APPROVAL` (409) answers an admin approving their own request, or approving the cancel of a drop they
     created (found in the hash-chained audit log; plan D29: PRD §8's "schedule" is the scheduler form, i.e.
     creating the drop). The creator may request a cancel, and the publisher may approve one.
  4. `INVALID_STATE` (409): the command doesn't apply (any more), you already have a request pending for it,
     the approval expired, was used or was set aside. 422: an `approvalId` that isn't a UUID, doesn't exist, or
     is for another drop or command.
  5. `AdminDropRow.pendingApprovals` lists the live requests, for the console's Approve button.
- **The requester's reason is public** for pause and cancel (WS `paused` / `cancelled`, `DropResult.
  cancelReason`, stored as `drops.cancel_reason`); the approver's reason is their audit note. Both are refused
  when they hold personal data (the B05 rule: they are in the permanent audit log).
- **Ledger adjustments**: `require_approved_admin_adjustment` (BEFORE INSERT ON `ledger_entries`) refuses an
  `ADMIN_ADJUSTMENT` unless `ref_id` names an APPROVED adjustment approval for the same user and signed amount,
  approved by someone other than its requester, booked before the approval's `expires_at`; a unique index lets
  each approval back one entry; the nightly `admin_adjustment_unapproved` invariant checks every entry against
  its approval. Still outside the flags (corrections must work with them off). `modules/approvals` has `request_adjustment` /
  `approve_adjustment`; no route uses them yet (no adjustment API in the contract).
- Roles: ADMIN and OPS request and approve drop commands.

## Consequences
- Two admins can always cancel a drop: its creator requests, the other approves, whoever published it. (D9
  first barred the publisher too, which left no way to cancel a drop when two admins split creating and
  publishing; D29 narrowed it to the creator.)
- A reason is public or permanent, so every reason goes through one check (`redaction.public_text_problem`, in
  the API, `approvals` and the cancel writer): NFKC, then no digit runs of 7+ whatever separates them, emails
  (also "(at)"), links, or control and format characters.
- An approval request can sit for up to 15 min; after that it must be requested again.
- The guards stop bugs and misuse of the app role's normal paths. A fully compromised app role could still
  write both rows of a forged approval (the app role writes the table): ADR-009 already rejected a separate DB
  role for this; signing approvals at the admin identity proxy would be the next step.
- Rejected: the first call answering 409 `NEEDS_APPROVAL` with the id in the problem body (4xx answers are not
  stored, so a retry would make a second request); a separate approve endpoint (the contract already carries
  `approvalId` on the command).

## Amendment · 26 Nov 2026 (B17a, contract 0.13.0): postpone is a two-admin command · built by B25
After B17's reviews the owner decided (25 Nov 2026) that postponing a drop (ADR-020, O6) needs two different admins,
as pause, resume and cancel do. Contract 0.13.0 holds it (`POST /admin/drops/{dropId}/postpone`, `AdminApproval`).
- **A path of its own**, not a fifth `{action}`, because its body differs (B17 plan §8): `{startAt, reason,
  approvalId?}` (0.13.0). Roles ADMIN and OPS.
- **The flow above, with the start in the request:** admin A sends `{startAt, reason}` → **202** with a PENDING
  `AdminApproval` whose `action` is `postpone` and whose `startAt` is the requested start; nothing changes yet.
  Admin B sends the same `startAt`, a `reason` of their own (their audit note, under the same check) and that
  `approvalId` → in one transaction, as in step 2, with the checks run again then on the database clock (the start
  must still be later than the current one and meet admin create's schedule rules), the drop moves to that start →
  **200 `AdminDropRow`**. Another `startAt` than the request's → 422; approving your own request → 409
  `NEEDS_APPROVAL`. The approver applies the start that was asked for, never another.
- **The request rules hold:** one PENDING request per (drop, kind, requester); expiry after `ADMIN_APPROVAL_TTL_S`;
  SUPERSEDED once another one is applied; 409 `INVALID_STATE` for a drop that isn't SCHEDULED or has started, a
  request of yours already pending, or an approval that expired, was used or was set aside. `AdminApproval` says
  pending postpones are among `AdminDropRow.pendingApprovals`; that field's own description still names pause,
  resume and cancel only, and B25's patch widens it.
- **The reason** is required (5–500 characters), goes into the hash-chained audit log and is refused when it holds
  personal data (the same check), but, unlike a pause's or a cancel's, **it isn't shown to users**: the postpone
  message says the new date.
- **No money moves:** entries carry over (ADR-020), so the transaction holds no refunds.
- **A new migration (B25):** the `kind` CHECK of `admin_approvals` is closed and its write guard names the columns
  that never change (0005), so the new kind and the requested start go in, and the start joins those columns: the
  binding holds in the database, not only in code. Until B25 the path isn't served: today's `/{action}` route
  answers it 422 or 401.
- **Open for B25's gate** (the owner, 26 Nov 2026, B17a plan D3): whether the creator rule (D29, cancel's) applies
  to postpone, and whether postpone gets a cap (how often, how far ahead) or a refund window. With neither, two
  admins can postpone a drop again and again while its entry fees stay held (ADR-020).

## As built (B25, 1 Dec 2026, contract 0.13.32, migration 0023)
- **The owner's answers at B25's gate** (1 Dec 2026): **"No cap"** (no cap on how often or how far ahead, no refund
  window: two admins can postpone a drop again and again while its entry fees stay held, as accepted); the
  creator rule **doesn't apply** ("No, any 2nd admin"): any admin other than the requester approves a postpone,
  the drop's creator included. D29 stays cancel's.
- **0023:** `admin_approvals.kind` takes `DROP_POSTPONE`; `start_at` (millisecond-aligned) is set exactly for it
  (`admin_approvals_start_only_postpone`) and joins the guard's unchanged columns (`guard_admin_approval_write()`
  replaced, otherwise 0005's word for word), so the approval row's start is bound in the database. The drop's
  move itself is tied to that approval in code (under the drop and approval locks, the route passes the stored
  start): no trigger links `drops.start_at` to an APPROVED `DROP_POSTPONE` (plan D10: tests move starts in SQL),
  the same limit as a compromised app role's above.
- **The route** (`admin/router.py`, registered before `/{action}`): `lock_key_nowait` first on the request and
  the approval; the request is checked unlocked on the DB clock (SCHEDULED, start not come, the new start later
  and meeting admin create's schedule rules) and stored PENDING with its start; the approval locks the drop,
  then the approval, reads the raw DB clock (not `bid_now`: a SCHEDULED drop has no floor), checks the approval,
  then that the body's `startAt` is the request's (422 `approval.start_at` else), then the drop and the start
  again (409 / 422, the request stays PENDING), marks it APPROVED (the others SUPERSEDED), moves the start, writes
  every registrant's notices and the outbox `postponed`, and audits `drop.rescheduled` last (both admins, both
  reasons, the starts and the counts). Neither reason is shown to users.

