# modules/claims

Prize claims by phone call (TDD §0 row 4, §4.1, §8.2): E1 confirm details → E2 "we'll call you" → E3 status,
G7 "couldn't reach you". Owns `prize_claims` and `claim_contact_attempts`. **Task:** B10 · **Status:** done.
Import `app.modules.claims.interface` only. Rules are pure in `app/core/claims.py` (plan §2.1).

| Route | Gate | What |
|---|---|---|
| `GET /awards/{dropId}` | session | The winner's `Claim`. While UNCLAIMED: the KYC name and the account's own number (E1's prefill) |
| `POST /awards/{dropId}/claim` | consent, `claims` rate limit | `{contactPhone}` (+2519… / +2517…). UNCLAIMED → DETAILS_CONFIRMED (name copied from KYC); later: a new phone until DELIVERY_AGREED; a new phone while UNREACHABLE = "call me again" |
| `POST /awards/{dropId}/callback` | consent, `claims` rate limit | UNREACHABLE / CALLING → CALLBACK_REQUESTED (a new round); no-op while a call is due |
| `GET /admin/claims` | OPS, SUPPORT | The call queue (`modules/admin/claims_router.py`) |
| `POST /admin/claims/{dropId}/attempts` | OPS, SUPPORT | Log a call; the 2 h rule (below) |
| `PATCH /admin/claims/{dropId}` | OPS | DELIVERY_AGREED (slot) · OUT_FOR_DELIVERY · DELIVERED (proof, `idChecked`) · FORFEITED (reason). Shipping needs `PRIZE_FULFILLMENT_ENABLED` (plan D16) |

- **Who** (plan D5): anyone but the winner gets 403, also for a drop without an award, from an unlocked read of
  the award (its winner never changes): a non-winner never takes a lock or an idempotency key.
- **Locks** (rule 3): Idempotency-Key lock → replay → drop `FOR UPDATE` → award `FOR UPDATE` → claim
  `FOR UPDATE` → `db_now_ms` → change → notification rows → store → audit last. An awarded drop takes no bids,
  so the drop lock never waits on the bid path. Default 2 s lock timeout → 503 + `Retry-After`.
- **Rounds:** confirming details and every callback start a round (`round_started_at`). UNREACHABLE when the
  round has ≥ 2 NO_ANSWERs after its last REACHED, the first and last ≥ 2 h apart; WRONG_NUMBER at once; BUSY
  doesn't count (plan D2). Entering UNREACHABLE queues `CLAIM_UNREACHABLE` (SMS to the account's own number and
  push) once per round (`ref_id` = UUIDv5 of the round).
- **The deadline** (14 days after the close): the winner's events are refused at and after it on the DB clock.
  `forfeit_expired` (worker, every minute) forfeits UNCLAIMED and UNREACHABLE awards only (plan D1); a claim
  waiting for our call is `overdue` in the queue and left to OPS.
- **Ends:** DELIVERED → award FULFILLED, drop FULFILLED; FORFEITED → FORFEITED (the 0005 drop guard). Both set
  `finished_at`. `purge_contacts` (worker, daily) sets the phone to NULL and the slot's `place` to null 90 days
  after `finished_at` (plan D3); the row, the proof and the attempts stay as evidence. 0011's
  `prize_claims_guard` enforces the transitions and the 90 days in the database.
- **Privacy** (rule 11, criterion 4): the contact phone goes only to its owner and the OPS / SUPPORT routes.
  Audit rows carry statuses, outcomes and the forfeit reason (no personal data, checked), never the phone, the
  name or the place. `drop_readonly` can't read `contact_phone` or `agreed_slot`. Notes and reasons that hold a
  phone number, an email or a link are refused (422).
- Every status change is audited (`claim.details_confirmed`, `claim.contact_changed`, `claim.callback_requested`,
  `claim.attempt_logged`, `claim.updated`, `claim.forfeited`, `claim.contact_purged`; entity `claim`, the drop
  id). The jobs audit as `WORKER`.
