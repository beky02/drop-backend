# modules/admin

Admin console endpoints. **Task:** B05 (drops), B07 (pause / resume / cancel), B10 (the claims call desk), B11 (support cases) ·
**Status:** done. Reached only through the admin ingress (`infra/README.md`, ADR-010).

| Route | Roles | What |
|---|---|---|
| `POST /admin/drops` | ADMIN, OPS | `AdminDropCreate` → 201 `DropDetail` (DRAFT). Guardrails: see `modules/drops`. Audited (`drop.created`). |
| `GET /admin/drops` | ADMIN, OPS, FINANCE, COMPLIANCE | `AdminDropRow[]`, newest start first, DRAFTs included. `feesCollectedSantim` = entry + bid fees of ACTIVE registrations; `fundingRatio` = fees / product cost (4 places, from integers; omitted when the cost is 0). |
| `POST /admin/drops/{dropId}/publish` | ADMIN, OPS | `{reason}` (5–500 characters, no phone numbers: it is audited) → 200 `AdminDropRow`. 409 `INVALID_STATE` if not DRAFT, the start has passed or the product has no image. Audited (`drop.published`). |
| `POST /admin/drops/{dropId}/{pause\|resume\|cancel}` | ADMIN, OPS | Two admins (ADR-013): without `approvalId` → 202 `AdminApproval` (PENDING, 15 min); another admin with the `approvalId` → applied in one transaction (`modules/lifecycle`), 200 `AdminDropRow`. 409 `NEEDS_APPROVAL` (own request; the cancel of a drop you created: plan D29), 409 `INVALID_STATE` (wrong state, deadline passed, your request already pending, expired, used or set aside), 422 (bad `approvalId`), 503 + `Retry-After` (5 s lock wait). The requester's reason is public for pause and cancel. Audited (`approval.requested`, then `drop.paused` / `drop.resumed` / `drop.cancelled` naming both admins). |

| `GET /admin/claims` | OPS, SUPPORT | B10 (`claims_router.py`): the call queue (`AdminClaimRow[]`, at most 500). Contact phones: OPS and SUPPORT only (criterion 4) |
| `POST /admin/claims/{dropId}/attempts` | OPS, SUPPORT | Log a call (`modules/claims`). Audited (`claim.attempt_logged`) |
| `PATCH /admin/claims/{dropId}` | OPS | Slot, out for delivery, delivered, forfeited. Audited (`claim.updated` / `claim.forfeited`) |
| `GET /admin/support/cases` | SUPPORT, OPS | B11 (`support_router.py`): cases newest first, 100 a page (`modules/support`). The rows carry users' messages: no other role |

B11 reports (`/admin/reports/*`) live in `modules/reports`.

- Auth: `require_admin_roles(...)` from `modules/auth` (admin token, separate key and audience). Other roles →
  403. A user session never opens these routes.
- Writes use admin-scoped Idempotency-Keys (`admin_idempotency_keys`, keyed by the admin's `sub`). `lock_key`
  serialises same-key retries, so a concurrent retry replays instead of getting 422.
- Order in a write: key lock → replay → the drop's row lock (publish) → the DB clock → change → store → **audit
  last** (global audit lock).
- Products have no API yet (A1): they come from the seed or SQL, with at least one image.
- `GET /admin/drops` rows carry `pendingApprovals` (live pause / resume / cancel requests, oldest first).
- Publish needs `startAt` at least 30 min away (B07 plan D3).
