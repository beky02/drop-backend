# modules/claims

Prize claims by phone call (TDD §0 row 4, §4.1, §8.2): E1 confirm details → E2 "we'll call you" → E3 status,
G7 "couldn't reach you". Owns `prize_claims` and `claim_contact_attempts`. **Task:** B10, B23d (the typed name), B22b, B22d ·
**Status:** done.
Import `app.modules.claims.interface` only. Rules are pure in `app/core/claims.py` (plan §2.1).

| Route | Gate | What |
|---|---|---|
| `GET /awards/{dropId}` | session | The winner's `Claim`. While UNCLAIMED: the KYC name (null for a phone account) and the account's own number (E1's prefill) |
| `POST /awards/{dropId}/claim` | consent, `claims` rate limit | `{contactPhone, recipientName?}` (+2519… / +2517…). UNCLAIMED → DETAILS_CONFIRMED (the name copied from KYC, or typed by a phone account: B23d); later: a new phone or typed name until DELIVERY_AGREED; a new phone while UNREACHABLE = "call me again" |
| `POST /awards/{dropId}/callback` | consent, `claims` rate limit | UNREACHABLE / CALLING → CALLBACK_REQUESTED (a new round); no-op while a call is due |
| `PUT /awards/{dropId}/photo-consent` | consent for `show: true` only, `claims` rate limit | B23c (O24): `{show}`, the winner shows or hides the delivery photo on `GET /winners`, any time (UNCLAIMED, past the deadline, forfeited); the same value is a no-op (no audit row); a change audits `claim.photo_consent {show}`; no status change, no CLAIM_UPDATE |
| `GET /admin/claims` | OPS, SUPPORT | The call queue (`modules/admin/claims_router.py`) |
| `POST /admin/claims/{dropId}/attempts` | OPS, SUPPORT | Log a call; the 2 h rule (below) |
| `PATCH /admin/claims/{dropId}` | OPS | DELIVERY_AGREED (slot) · OUT_FOR_DELIVERY · DELIVERED (proof, `idChecked`; B23c: optional `publicPhotoUrl`, a path on `MEDIA_HOST`, never the proof's, stored on the award, audited as `publicPhoto: true`) · FORFEITED (reason). OUT_FOR_DELIVERY needs `PRIZE_FULFILLMENT_ENABLED` (plan D16; 0011's trigger too); recording the delivery of a prize already out does not |

- **Who** (plan D5): anyone but the winner gets 403, also for a drop without an award, from an unlocked read of
  the award (its winner never changes): a non-winner never takes a lock or an idempotency key. The call desk
  routes answer 404 the same way, before any lock, and the drop lock matches only drops with an award, so a
  wrong id never locks a LIVE drop.
- **Locks** (rule 3): Idempotency-Key lock → replay → drop `FOR UPDATE` → award `FOR UPDATE` → claim
  `FOR UPDATE` → `db_now_ms` → change → the inbox row → notification rows → store → audit last. An awarded drop
  takes no bids, so the drop lock never waits on the bid path. Default 2 s lock timeout → 503 + `Retry-After`.
- **The inbox** (B22f): every change of `Claim.status` writes the winner's CLAIM_UPDATE `{status}` (the new
  status only, never a personal field) in the change's transaction, from `_follow` (the one place every change
  of the status passes): the winner's confirm and callback, the call desk's attempts (CALLING, UNREACHABLE), the admin's
  four targets, the 14-day forfeit. None for the award (PRIZE_WAITING) or a write that keeps the status (a new
  number or name, a new slot, a call that changes nothing). Its reference is a fresh UUIDv7 (a claim can go back
  to a status it had); a replayed key never re-runs the change, and the forfeit job re-checks under the locks.
- **Rounds:** confirming details and every callback start a round (`round_started_at`). UNREACHABLE when the
  round has ≥ 2 NO_ANSWERs after its last REACHED, the first and last ≥ 2 h apart; WRONG_NUMBER at once; BUSY
  doesn't count (plan D2). Entering UNREACHABLE queues `CLAIM_UNREACHABLE` (SMS to the account's own number and
  push) once per round (`ref_id` = UUIDv5 of the round).
- **The deadline** (14 days after the close): the winner's events are refused at and after it on the DB clock.
  `forfeit_expired` (worker, every minute) forfeits UNCLAIMED and UNREACHABLE awards only (plan D1); a claim
  waiting for our call is `overdue` in the queue and left to OPS.
- **Ends:** DELIVERED → award FULFILLED, drop FULFILLED; FORFEITED → FORFEITED (the 0005 drop guard). Both set
  `finished_at`. `purge_contacts` (worker, daily) sets the phone to NULL and the slot's `place` to null 90 days
  after `finished_at` (plan D3), and a typed name with them (B23d; a KYC name stays); the row, the proof and the
  attempts stay as evidence. `prize_claims_guard` (0011, redefined by 0017) enforces the transitions and the 90
  days in the database.
- **The recipient's name** (B23d, O16; migration 0017): an account with a telebirr KYC name claims with it,
  copied and locked (`recipientName` sent → 422 `NAME_LOCKED`). An account without one (made by phone) types it
  at its first claim (`CLAIM_NAME_RULE`; none → 422 `NAME_REQUIRED`) and may replace it, or leave it out to keep
  it, while `nameEditable` (= `detailsEditable`, which is `core.claims`' "the winner's events are open", and the
  name typed). The body's rules come first (422 VALIDATION), then the state and the deadline (409), then the
  name. `prize_claims.name_typed` says which;
  `confirmed_at` is the first confirmation's DB clock. 0017's guard: a KYC name never changes, a typed one only
  before DELIVERY_AGREED, and it goes (NULL) only with the purge.
- **Idempotency** (security review H1/H2): the stored response leaves the name, the phone and the place out
  (`stored_json`): the key tables are append-only and the purge can't reach them. A replay returns the stored
  answer with those fields read now (`with_personal`), so after the purge it has no phone either.
- **Clock:** the DB clock after the locks, never before the round's start or its last call (`_claim_now`).
- **Privacy** (rule 11, criterion 4): the contact phone goes only to its owner and the OPS / SUPPORT routes.
  Audit rows carry statuses, outcomes and the forfeit reason (no personal data, checked), never the phone, the
  name or the place (B23d: `nameTyped` / `nameChanged` are booleans). `recipient_name` is a redacted log key.
  `drop_readonly` reads only a claim's status columns (not `name_typed` or `confirmed_at` either), not an
  attempt's note, and neither the stored responses nor the request hashes of the key tables. Notes and reasons that hold a phone number (also
  spelled with Ethiopic numerals or O / I / l for digits), an email or a link are refused (422). The queue
  read isn't audited (agents poll it; every audited write takes the global audit lock): a log line records
  who read how many rows.
- Every status change is audited (`claim.details_confirmed`, `claim.contact_changed`, `claim.callback_requested`,
  `claim.attempt_logged`, `claim.updated`, `claim.forfeited`, `claim.contact_purged`; entity `claim`, the drop
  id). The jobs audit as `WORKER`.

**B23c (the delivery photo, O24):** the winner's consent and the call desk's publishable photo live on the award
(0022, `modules/awards`). The consent route takes a session, not the blanket gate: `show: true` calls
`require_consent`, `show: false` (a withdrawal) never does (`tests/meta/test_write_routes_gated.py`'s
`CONSENT_BY_BODY`); then the claim's order (rate limit, the unlocked 403, `lock_key_nowait`, replay, drop →
award → claim). `publicPhotoUrl`: only with DELIVERED and never the proof's URL however spelled (`same_photo`)
in the schema; a path on DROP's media host (`MEDIA_HOST`, exactly; printable ASCII, no user info, query or
fragment) in `public_photo_problem`, which the admin router runs before any transaction (422). Its request hash
leaves it out when not sent (`ClaimPatchIn.hashed`). `Claim.showDeliveryPhoto` is stored with a key (not
personal); a replay of a body stored before 0.13.30 gets it read now. Nothing is published (B23f).

**B22b:** `claim_status(stored, fulfilment_status)` is `Claim.status`'s one rule (the claim row's, else FORFEITED
or UNCLAIMED from the award), used by the claim's own view and locks; `claim_statuses(conn, winner, drop_ids)`
gives My drops (`users/my_drops.py`) the status of each drop `winner` won, reading the award and the claim's
`status` only, never a personal column.

**B22d:** `pending_claim(conn, winner) -> PendingClaim | None` is `Me.pendingClaim`: `winner`'s oldest award
(`closed_at`, then the drop id) whose `Claim.status` hasn't ended (not DELIVERED or FORFEITED), with the drop's
code and the product's name. One statement in the caller's snapshot, unlocked: the award open (UNCLAIMED or
CLAIMED, `AWARD_TRANSITIONS`' non-final ones: the award follows its claim) and the claim row's status not final,
then `claim_status` for the status. It reads the award, `prize_claims.status`, `drops.code` and `products.name`
only, never a personal column. `awards` has no index by `winner_user_id` (one row per awarded drop): a scan, fine
at launch size; B22e weighs one with `stats.wins`. An UNCLAIMED or UNREACHABLE award past its deadline stays
pending, with its status, until `forfeit_expired` (every minute) ends it, as `GET /awards/{dropId}` shows it.
