# modules/free_tokens

Free bid tokens (PRD §7.3). **Task:** B04 (grant, count) · B06 (use in a bid) · B07 (restore on cancel).
Owns `free_tokens`. Import `app.modules.free_tokens.interface` only.

- `grant_daily_batch(conn, now, after=, limit=)`:
  - While `FREE_TOKENS_ENABLED` is OFF it grants nothing (app-enforced; tokens are not money, so there is no DB trigger, ADR-009).
  - Eligible users: `ACTIVE`, consented, and not on a break or excluded (plan D8).
  - Each eligible user gets one token per **Addis day**, if they hold fewer than 3 usable ones. `expires_at = granted_at + 30 d`.
  - `UNIQUE (user_id, grant_day)` makes re-runs no-ops.
  - Keyset batches by user id: the worker's `grant_free_tokens` job loops until `last_user_id` is None.
- `count_usable(conn, user_id, now)`: unused, not voided, not expired (`/me.freeTokens`, later `/wallet`).
- Worker: `grant_free_tokens` runs hourly at :05 and at startup, so new users get today's token within the hour and a missed run catches up.
- Later tokens (B07 restores) leave `grant_day` NULL, so they don't block the daily grant.
- **B06:** `use_one(conn, user_id, bid_id, now)` marks the usable token that expires first as used by the bid
  (`FOR UPDATE SKIP LOCKED`, after the registration lock). None → the bid pays from the balance. The caller
  checks `FREE_TOKENS_ENABLED` uncached first; migration 0004's trigger refuses a FREE_TOKEN bid while the flag
  is OFF (ADR-009 amendment). `count_usable_now(conn, user_id)` counts on the DB clock (the bidder's `you`).
  A token bid books no ledger entry and doesn't count toward the spend limits.
- **B07:** `restore_for_bid(conn, user_id, bid_id, now)` gives back the token a cancelled drop's FREE_TOKEN bid
  used: a new token valid 30 days (`grant_day` NULL), once per bid (`restores_bid_id` unique; migration 0005 checks
  it is the bidder's token bid in a CANCELLED drop). It ignores the 3-held cap and `FREE_TOKENS_ENABLED` (plan
  D5): it gives back what the user had; while the flag is OFF it simply can't be used.
