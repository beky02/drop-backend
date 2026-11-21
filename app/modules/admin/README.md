# modules/admin

Admin console endpoints. **Task:** B05 (drops) · **Status:** create, list and publish done; pause/resume/cancel
in B07, claims in B10. Reached only through the admin ingress (`infra/README.md`, ADR-010).

| Route | Roles | What |
|---|---|---|
| `POST /admin/drops` | ADMIN, OPS | `AdminDropCreate` → 201 `DropDetail` (DRAFT). Guardrails: see `modules/drops`. Audited (`drop.created`). |
| `GET /admin/drops` | ADMIN, OPS, FINANCE, COMPLIANCE | `AdminDropRow[]`, newest start first, DRAFTs included. `feesCollectedSantim` = entry + bid fees of ACTIVE registrations; `fundingRatio` = fees / product cost (4 places, from integers; omitted when the cost is 0). |
| `POST /admin/drops/{dropId}/publish` | ADMIN, OPS | `{reason}` (5–500 characters, no phone numbers: it is audited) → 200 `AdminDropRow`. 409 `INVALID_STATE` if not DRAFT, the start has passed or the product has no image. Audited (`drop.published`). |
| `POST /admin/drops/{dropId}/{pause\|resume\|cancel}` | — | 422 until B07. |

- Auth: `require_admin_roles(...)` from `modules/auth` (admin token, separate key and audience). Other roles →
  403. A user session never opens these routes.
- Writes use admin-scoped Idempotency-Keys (`admin_idempotency_keys`, keyed by the admin's `sub`). `lock_key`
  serialises same-key retries, so a concurrent retry replays instead of getting 422.
- Order in a write: key lock → replay → the drop's row lock (publish) → the DB clock → change → store → **audit
  last** (global audit lock).
- Products have no API yet (A1): they come from the seed or SQL, with at least one image.
