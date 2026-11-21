# modules/approvals

Two-admin approval records (ADR-013, PRD §8). Owns `admin_approvals`. **Task:** B07 · **Status:** done. Import
`app.modules.approvals.interface` only.

- **Drop commands** (pause, resume, cancel): `request_command` (PENDING, expires after `ADMIN_APPROVAL_TTL_S`;
  an expired PENDING row for the same drop and command is marked EXPIRED first; a live one → 409
  `INVALID_STATE`), then in the approving transaction `lock_for_approval` → `check_approval` (422 for another
  drop / command / none; 409 `INVALID_STATE` when expired or used; 409 `NEEDS_APPROVAL` for the requester) →
  `mark_approved` (the 0005 guard refuses it after `expires_at` on the DB clock: 409 too). `pending_for_drops`
  for `AdminDropRow.pendingApprovals`.
- **Ledger adjustments** (`ADMIN_ADJUSTMENT`): `request_adjustment` (signed amount, ≠ 0, at most ETB 1,000 either
  way) and `approve_adjustment`. Book the entry with `ref_type ADMIN`, `ref_id` = the approval id, in the approving
  transaction: the 0005 trigger refuses anything else, and each approval backs one entry. No route yet.
- The table guard (migration 0005): insert PENDING with no approver; PENDING → APPROVED (another admin, before
  `expires_at`) or EXPIRED (after it); nothing else changes; no DELETE; one PENDING row per (drop, kind).
- Lock order: the caller's drop row first, then the approval row.
- Admin ids are the admin token's `sub` (ADR-010); reasons are checked for personal data by the admin schema
  before they get here.
