# B23d report — the claim's typed recipient name (O16)

Branch `task/B23d` from main `b6c36a8` (contract 0.13.14, migration head 0016), in worktree `b23d-c3f939`, run in
parallel with B21a (a handshake for every slow run). Contract **0.13.16** (B21a takes 0.13.15 and merges first: the
CHANGELOG heading reads "0.13.x (B23d)" until then). Migration **0017**. Plan auto-approved under **the owner's
standing approval (27 Nov 2026)**; its §3 answers (D1–D13) are the recommended ones. Not pushed, not merged.

## 1. What changed

- **`POST /awards/{dropId}/claim {contactPhone, recipientName?}`** (`app/modules/claims`):
  - An account **without** a KYC name (made by phone) types the name on its first call (`CLAIM_NAME_RULE`; none →
    422 `NAME_REQUIRED`, outside the rule or `null` → 422 `VALIDATION`). Later calls replace it or, left out, keep it
    (D1), while `nameEditable`.
  - An account **with** a KYC name: `recipientName` sent → 422 `NAME_LOCKED` (D2); otherwise copied as before.
  - The state and the deadline are checked first (409 `INVALID_STATE`), then the name.
  - Audit rows carry `nameTyped` (`claim.details_confirmed`) and `nameChanged` (`claim.contact_changed`, now also
    written when only the name changed), never the name. The request hash covers what was sent (`ClaimIn.hashed`,
    `exclude_unset`): a B10 key still replays.
- **`Claim`** gains `nameEditable`, `detailsEditable`, `confirmedAt` in every answer (GET, POST, callback, the call
  desk's attempt and PATCH), worked out on the DB clock (`core.claims.details_editable`, `name_editable`: D9, D11).
  `recipientName` is never the text "None" (the view after a purge).
- **`core.claims`** (pure, tests first): `claim_name`, `NameRefusal`, `details_editable`, `name_editable`.
- **Migration 0017** (`prize_claims` only, plus `claim_contact_attempts` read by the backfill):
  - `name_typed boolean NOT NULL DEFAULT false`, `confirmed_at timestamptz NOT NULL` (backfilled as
    `LEAST(round_started_at, first call)`, with `prize_claims_guard` disabled around that one UPDATE and enabled
    again in the same transaction: D4), `recipient_name` nullable;
  - CHECKs `prize_claims_name_until_purge` (NULL exactly when a typed name was purged) and
    `prize_claims_typed_name_length` (3–60: D6);
  - `guard_prize_claim()` redefined (the same trigger): a claim starts with a name and `confirmed_at` at the DB
    clock; `name_typed` and `confirmed_at` never change; a KYC name never changes; a typed one only before
    DELIVERY_AGREED, and NULL only in the purge's own update. 0011's award guard, `awards_guard` and the fulfilment
    flag trigger are untouched (D5).
  - Downgrade: refuses while a typed name was purged, restores 0011's body verbatim, drops the columns and CHECKs.
- **The purge** sets a typed name to NULL with the phone; a KYC name stays (D7).
- **`app/shared/redaction.py`**: `recipient_name` / `recipientname` are sensitive keys (BACKLOG §4 B23d row).
- **`app/shared/errors.py`**: `NAME_REQUIRED`, `NAME_LOCKED`.
- **Contract 0.13.16**: B23d's six marks and the operation's pending change removed; the three fields required;
  the claim route's text says which call needs the name (D1), `nameEditable` names the deadline (D11); wording in
  `AdminClaimRow.recipientName`, `Config.claimName`, `idChecked`. CHANGELOG entry "0.13.x (B23d)".
- **Docs:** `app/modules/claims/README.md`.
