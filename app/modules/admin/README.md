# modules/admin

Admin console endpoints. **Task:** B05 (drops), B07 (pause / resume / cancel), B10 (the claims call desk), B11 (support cases), B16a (users: search, demo money), B25 (postpone), B29 (products), B34a (polls) ·
**Status:** done. Reached only through the admin ingress (`infra/README.md`, ADR-010).

| Route | Roles | What |
|---|---|---|
| `POST /admin/drops` | ADMIN, OPS | `AdminDropCreate` → 201 `DropDetail` (DRAFT). B26c (0.13.36, B25c folded): every phase has its `kind`; `maxDurationS` and `minRegistrations` are refused (exact body). Guardrails: see `modules/drops`. Audited (`drop.created`: ids, times, santim, `phases` and `phaseKinds`). B36: the answer carries the product's content and `joinedLastHour` 0; a replay puts `specs` back in the admin's order and gives an answer stored before 0.13.45 `joinedLastHour` 0 (`stored_drop_answer`). |
| `GET /admin/drops` | ADMIN, OPS, FINANCE, COMPLIANCE | `AdminDropRow[]`, newest start first, DRAFTs included. `feesCollectedSantim` = entry + bid fees of ACTIVE registrations; `fundingRatio` = fees / product cost (4 places, from integers; omitted when the cost is 0). No `minRegistrations` (B26c, with B25c). |
| `POST /admin/drops/{dropId}/publish` | ADMIN, OPS | `{reason}` (5–500 characters, no phone numbers: it is audited) → 200 `AdminDropRow`. 409 `INVALID_STATE` if not DRAFT, the start has passed or is less than the start lead away (B25e: `MIN_START_LEAD_S`), or the product has no image; 422 `VALIDATION` if a guardrail fails again (B26c: a DRAFT of 6–8 phases, a bad stored set of kinds). Audited (`drop.published`). |
| `POST /admin/drops/{dropId}/{pause\|resume\|cancel}` | ADMIN, OPS | Two admins (ADR-013): without `approvalId` → 202 `AdminApproval` (PENDING, 15 min); another admin with the `approvalId` → applied in one transaction (`modules/lifecycle`), 200 `AdminDropRow`. 409 `NEEDS_APPROVAL` (own request; the cancel of a drop you created: plan D29), 409 `INVALID_STATE` (wrong state, deadline passed, your request already pending, expired, used or set aside), 422 (bad `approvalId`), 503 + `Retry-After` (5 s lock wait). The requester's reason is public for pause and cancel. Audited (`approval.requested`, then `drop.paused` / `drop.resumed` / `drop.cancelled` naming both admins). |
| `POST /admin/products` | ADMIN, OPS | B29 (`products_router.py`, included by `router.py`): `AdminProductCreate` + Idempotency-Key → 201 `AdminProduct`. Bounds and public-text rules in the schema (`AdminProductCreateIn`: no phone numbers, emails, links in what users see); https image URLs (0015's pattern), their hosts in `PRODUCT_IMAGE_HOSTS` where set (required in production; `modules/drops`). Key lock → replay → insert → store → audit `product.created` last (enums, santim, counts; no text). Never changed or removed (plan D1). B33: `kind` (PRODUCT default, or KIT) and `items` (a KIT 2–12, a PRODUCT none → 422 at `[body, items]`; names as the product name's rules); the audit line adds `kind` and `itemCount`, never an item's name. B36: the prize content (`description`, `keyFacts`, `highlights` PRODUCT only, `businessIdeas` KIT only, `imagesSmall`; items' `note`, `valueSantim` all or none adding up to `referencePriceSantim`, `imageSmall`): 422 at the field; the new pictures under `PRODUCT_IMAGE_HOSTS`; `specs` kept in the order sent; the audit line adds five counts, no text; `hashed_body` leaves the new defaults out and `stored_answer` fills them in, so a retry across the deploy replays; a replay's `specs` are put back in the admin's order (`drops.specs_in_admin_order`: the stored jsonb keeps none); the new texts need a letter or a digit (`shows_a_word`), and a non-empty `imagesSmall` needs `imageSmall` |
| `GET /admin/products` | ADMIN, OPS, FINANCE, COMPLIANCE | B29: the 500 newest `AdminProduct`s, newest first, with `dropCount` |
| `POST /admin/polls` | ADMIN, OPS | B34a (`polls_router.py`, included by `router.py`): `AdminPollCreate` (`title`, `opensAt`, `endsAt`, 2–6 `options` with distinct labels ignoring case; title and labels are `Name`s) + Idempotency-Key → 201 `AdminPoll` (DRAFT). `opensAt < endsAt <= opensAt + 90 days` (schema), `endsAt` after the database clock (`modules/polls`): 422 at `[body, endsAt]`. Key lock → replay → insert → store → audit `poll.created` last (the option count and the times; no text) |
| `POST /admin/polls/{pollId}/open` | ADMIN, OPS | B34a: no body, Idempotency-Key → 200 `AdminPoll`. Key lock → replay → the poll `FOR UPDATE` → the DB clock → a DRAFT before its end (else 409 `INVALID_STATE`) → close any OPEN poll past its end (audited `poll.closed`, `ended` true) → no other live OPEN poll (else 409; a race meets `polls_one_open`: 409) → OPEN → store → audit `poll.opened` |
| `POST /admin/polls/{pollId}/close` | ADMIN, OPS | B34a: no body, Idempotency-Key → 200 `AdminPoll`. An OPEN poll (early, or past its end) or a DRAFT (set aside) → CLOSED; CLOSED → 409. Audited `poll.closed` (`closedAt`, `totalVotes`, `fromStatus`, `ended`) |
| `GET /admin/polls` | ADMIN, OPS | B34a: the 20 newest `AdminPoll`s with their totals per option; the status by the database clock (an OPEN poll past its end reads CLOSED, closed at its end) |

| `GET /admin/claims` | OPS, SUPPORT | B10 (`claims_router.py`): the call queue (`AdminClaimRow[]`, at most 500). Contact phones: OPS and SUPPORT only (criterion 4) |
| `POST /admin/claims/{dropId}/attempts` | OPS, SUPPORT | Log a call (`modules/claims`). Audited (`claim.attempt_logged`) |
| `PATCH /admin/claims/{dropId}` | OPS | Slot, out for delivery, delivered, forfeited. Audited (`claim.updated` / `claim.forfeited`) |
| `GET /admin/support/cases` | SUPPORT, OPS | B11 (`support_router.py`): cases newest first, 100 a page (`modules/support`). The rows carry users' messages: no other role |
| `POST /admin/users/search` | OPS, FINANCE | B16a (`users_router.py`): `{phone, reason}`, the number in the body only, any form the login takes (422 `PHONE_INVALID`) → 200 `{user}` (id, handle, status, created, balance) or `user: null`. Per admin (`RATE_LIMIT_ADMIN_SEARCH_*`, 429). Audited `user.searched` (the reason, the match's id or none, never the number). No Idempotency-Key |
| `POST /admin/users/{userId}/test-credit` | OPS, FINANCE | B16a: `{amountSantim 100..100000, reason}` + Idempotency-Key → 200 `{entryId, balanceAfterSantim}`, a `TEST_CREDIT` through `wallet.demo_credit` (a fresh server ledger key). 409 `FLAG_OFF` where demo money isn't allowed (`Settings.demo_money`, or the database's guard), 409 `BALANCE_CAP` (nothing stored), 404. One admin; audited `user.test_credited` last. While it holds the user's wallet (a few ms, at most the 2 s `lock_timeout`), that user's bids answer 503 at once and joins after 50 ms: don't credit an account during its LIVE drop (B16a concurrency-clock NIT 1) |
| `POST /admin/users/{userId}/sessions/revoke` | SUPPORT, OPS | B16d (`users_router.py`, `SupportDesk`): `{reason}` + Idempotency-Key → 204. The admin's key → `users.lock_account` (**`FOR NO KEY UPDATE`**, never `FOR UPDATE`: the user's bids, joins and phone sign-ins pass; a telebirr login and the `/me/*` writes take turns with it) → `auth.revoke_user_sessions` (the user's sessions locked, then the DB clock, then every session not revoked yet → `ADMIN`) → store → audited `user.sessions_revoked` (the reason, the count) last. 404 (nothing stored), 204 with nothing to revoke. Sockets close 4401 at the gateway's next session check; a sign-in that completes while the revoke finishes, or after it, may keep its session (revoke again) |

B11 reports (`/admin/reports/*`) live in `modules/reports`.

- Auth: `require_admin_roles(...)` from `modules/auth` (admin token, separate key and audience). Other roles →
  403. A user session never opens these routes.
- Writes use admin-scoped Idempotency-Keys (`admin_idempotency_keys`, keyed by the admin's `sub`), the key's lock
  taken first and never waited for (`lock_key_nowait`, B21e): a same-key retry while the first runs answers 503
  `INTERNAL` + `Retry-After` at once; after it, it replays the stored answer (never a 422).
- Order in a write: key lock → replay → the drop's row lock (publish) → the DB clock → change → store → **audit
  last** (global audit lock).
- Products come from `POST /admin/products` (B29), the seed or `tools/staging_drops.py`; a drop needs one with at
  least one image.
- `GET /admin/drops` rows carry `pendingApprovals` (live pause / resume / cancel / postpone requests, oldest
  first; a postpone's with its `startAt`) and `postponedFromStartAt` (B25).
- **`POST /admin/drops/{dropId}/postpone`** (B25, ADR-013's amendment; registered before `/{action}`): roles
  ADMIN, OPS; two admins. Request: `lock_key_nowait` → replay → the unlocked peek (SCHEDULED, start not come, the
  new start's rules) → PENDING `DROP_POSTPONE` with `start_at` → 202 → audit `approval.requested`. Approval:
  `lock_key_nowait` → replay → drop `FOR UPDATE` → approval `FOR UPDATE` → the DB clock → `check_approval` → the
  same `startAt` (else 422) → no creator rule (the owner, 1 Dec 2026) → `mark_approved` → `lifecycle.postpone` →
  `notifications.postpone_notices` (every ACTIVE registrant: SMS by settings + DROP_POSTPONED) → 200 → audit
  `drop.rescheduled` last (both admins, both reasons, the starts, the counts). No money moves.
- Publish needs `startAt` at least the server's start lead away (`MIN_START_LEAD_S`, `Settings.min_start_lead_ms`:
  15 minutes by default and never less in production; a test environment down to 1 minute, staging's admin
  service 1 minute; B25a, B25e; 30 minutes before B25a, B07 plan D3). Create and the postpone's request and
  approval take the same lead (`modules/drops`).
