# modules/users

Owns `users`, **including the preference columns** (plan D4: `modules/preferences` is folded in here).
**Task:** B04, B16, B16c, B16d · **Status:** done (the rename: B16e). Import `app.modules.users.interface` only.

- `upsert_from_telebirr(conn, identity, now)`. It is keyed on `telebirr_open_id`, and it refuses **before writing anything**:
  - 401 `UNAUTHENTICATED`: the MSISDN isn't an Ethiopian mobile number. It is stored E.164 via `core.phone.normalize_msisdn`.
  - 403 `AGE_RESTRICTED`: `core.eligibility.age_gate` fails. A DOB under 18, or no DOB and KYC < 2, on the Addis date of the DB clock. No row is created for a refused newcomer.
  - 403 `FORBIDDEN`: the account is SUSPENDED or CLOSED.

  New users get the handle `Name_NN`, with the base from the **first word** of the KYC name (`core.handles`) and a random NN. Insert uses `ON CONFLICT DO NOTHING`. If the open id now exists, a concurrent first login won and its row is used; otherwise the handle collided, so it retries with a wider number. KYC fields are refreshed on every login; the handle never changes.
- `auth_state(conn, user_id)` → status + consent version. Used by `auth.current_user` and refresh.

| Route | Gate | What |
|---|---|---|
| `GET /me` | session | Profile + `phoneMasked` (the owner's own mask; never the full number) + preferences + `limits.limits_view` (`freeTokens` is always 0 since B18a), in one REPEATABLE READ snapshot |
| `POST /me/consent` | session | `version` must equal `CONSENT_VERSION` (else 422). Writes `consent_version`/`consent_at`. Audited once per version. 204 |
| `PATCH /me/preferences` | consent | Subset update (strict types, no nulls, ≥ 1 field). `showMaskedPhone` changes are audited (TDD §8.2 "consent logged") |

Writes run in one tx: lock the `users` row (`FOR NO KEY UPDATE`, so join/bid inserts that reference the user are never blocked) → Idempotency-Key replay → change → store the response → audit last.

**B06:** `bid_identity(conn, user_id) -> BidIdentity(handle, phone_mask)`: what other users see of a bidder.
`phone_mask` (`+251 9•• ••• •NN`) only if `show_masked_phone` is on, else None; the MSISDN never leaves this
module. `/me/*` writes share one per-user rate limit (ADR-011).

**B08:** `public_identities(conn, user_ids) -> {user_id: BidIdentity}`: `bid_identity` for many users at once
(a live snapshot's bidders and leader), with each user's **current** opt-in; unknown ids left out. The live
gateway serves a cached snapshot for at most `GATEWAY_SNAPSHOT_CACHE_MS` (1 s), so an opt-out reaches new
snapshots within a second. `active_user_ids(conn, user_ids)`: the ACTIVE ones (the gateway's session recheck).
Neither returns an MSISDN.

**B10:** `claim_identity(conn, user_id) -> ClaimIdentity(display_name, msisdn)`: the winner's KYC name (copied
into the claim, read-only) and own number (E1's prefill), for the owner only. `notification_contacts(conn, ids,
consent_version=)`: the number, open id, locale, switches, status and consent at send time; with
`claim_identity` the only ways an MSISDN leaves this module, and both go straight to their one use (the owner's
own response, the SMS / push port). `alert_audience(...)`: keyset of ACTIVE, consented users with
`new_drop_alerts`.

**B16** (ADR-018 Decision 1, migration 0014): the account is the phone number. `users.msisdn` is unique
(`users_msisdn_uq`), `telebirr_open_id` and `display_name` are nullable (an account made by phone has neither),
handles are unique ignoring case (`users_handle_lower_uq`), `locale` defaults to `en` (O8), and
`handle_changed_at` waits for B16d's rename. `account_for_msisdn` gives the phone login the account holding a
number; B16a's `lookup_by_msisdn` gives the admin user search its id, handle, status and creation time (no
number, name or birth date). `upsert_from_telebirr` matches on the open id only, never on the number, and answers 403 `FORBIDDEN`
(nothing written) when telebirr's number belongs to another account, new or changed. `display_name` can be NULL
from here on (B16c handles it, below).
`users_msisdn_uq` makes `msisdn` a key column: an `update_kyc` that changes a number takes a `FOR UPDATE` row
lock, which holds that user's bid, join and session inserts (their foreign-key checks) until the login commits
(rare; phase 2's telebirr login).

**B16c, sign-up and handles** (ADR-018 "As built" for B16c):
- `create_phone_account(conn, msisdn=, handle=, locale=, sms_reminders=, consent_version=, now=)`: the account a
  sign-up makes (no open id, no name, KYC 0, the consent at `now`, `handle_changed_at` NULL: the first rename
  may come at once, the owner's D2), in auth's sign-up transaction. `INSERT … ON CONFLICT DO NOTHING`: the
  number holding an account → None (auth's 400); the handle taken in any case (`users_handle_lower_uq` or 0001's
  plain `UNIQUE`) → 409 `HANDLE_TAKEN`.
- `handle_taken(conn, handle, caller=)` and `suggest_handles(conn)`: `GET /handles/check` and `/handles/suggest`
  (served by this router, `tags: [auth]`). The O13 rule is `core.handles.handle_reason`; taken is any other
  account's handle in any case, or exactly the caller's own. Suggestions draw `Word_NN` (`core.handles`) and keep
  three free ones (one `lower(handle) = ANY(…)` read a round). Nothing is held.
- `claim_identity` answers `display_name` None for an account made by phone (it has no KYC name; B23 asks the
  winner), and `notification_contacts` `open_id` None (no telebirr push reaches it): before B16c both wrote the
  text "None".
- **For B16e's rename** (B16d's split, the owner, 27 Nov 2026): an UPDATE of `handle` is a key update in Postgres (0001's plain `UNIQUE` on `handle`; the
  `lower()` index alone wouldn't be): it takes the row's `FOR UPDATE` lock and holds that user's join, bid and
  session inserts (their foreign-key KEY SHARE) until the commit. 0014's note that the old `UNIQUE` "costs
  nothing" isn't true for a rename.

**B16d:** `lock_account(conn, user_id) -> AuthState | None`: the user's row `FOR NO KEY UPDATE` (never `FOR UPDATE`,
so the user's bid, join and session inserts' KEY SHARE pass), or None for no such user. Support's session revoke
takes it first (`modules/auth` README, B16d).
