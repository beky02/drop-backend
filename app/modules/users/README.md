# modules/users

Owns `users`, **including the preference columns** (plan D4: `modules/preferences` is folded in here).
**Task:** B04, B16, B16c, B16d, B16e, B20b, B22b, B22d, B22e, B34b · **Status:** done. Import `app.modules.users.interface` only.

- `upsert_from_telebirr(conn, identity, now)`. It is keyed on `telebirr_open_id`, and it refuses **before writing anything**:
  - 401 `UNAUTHENTICATED`: the MSISDN isn't an Ethiopian mobile number. It is stored E.164 via `core.phone.normalize_msisdn`.
  - 403 `AGE_RESTRICTED`: `core.eligibility.age_gate` fails. A DOB under 18, or no DOB and KYC < 2, on the Addis date of the DB clock. No row is created for a refused newcomer.
  - 403 `FORBIDDEN`: the account is SUSPENDED or CLOSED.

  New users get the handle `Name_NN`, with the base from the **first word** of the KYC name (`core.handles`) and a random NN, and `sms_reminders` on (the column default since 0021, B22e, O14; sign-up sets it from its switch). Insert uses `ON CONFLICT DO NOTHING`. If the open id now exists, a concurrent first login won and its row is used; otherwise the handle collided, so it retries with a wider number. KYC fields are refreshed on every login; a login never changes the handle (only the user's rename does, B16e below).
- `auth_state(conn, user_id)` → status + consent version. Used by `auth.current_user` and refresh.

| Route | Gate | What |
|---|---|---|
| `GET /me` | session | Profile + `phoneMasked` (the owner's own 2-digit mask; never the full number) + preferences + `limits.limits_view` (`freeTokens` is always 0 since B18a) + `entryFeeAcknowledged` (B20b) + `unreadNotifications` (B22a) + B22d's `phoneMaskedOwn`, `verification`, `pendingClaim`, `handleChangeableAt`, in one REPEATABLE READ snapshot |
| `POST /me/consent` | session | `version` must equal `CONSENT_VERSION` (else 422). Writes `consent_version`/`consent_at`. Audited once per version. 204 |
| `PATCH /me/preferences` | consent, or a session for an opt-out (B22d) | Subset update (strict types, no nulls, ≥ 1 field). `showMaskedPhone` changes are audited (TDD §8.2 "consent logged"). A patch that only turns the four switches off needs no consent (below) |
| `PATCH /me/handle` | consent | B16e, the rename (`rename.py`, below): O13's rule, once per 30 days, never while in a LIVE or PAUSED drop → 200 `{handle, handleChangeableAt}`. Audited `user.handle_changed` (the new and the old handle) |
| `GET /me/notifications` | session | B22a, the inbox (`notifications.interface.page`): the caller's notices of the last 90 days, newest first, pages of 50, `unread=true`, `unreadCount`, in one REPEATABLE READ snapshot |
| `POST /me/notifications/read` | consent | B22a: `{ids}` or `{all: true, upTo}` (`notifications.interface.mark_read`); the `/me/*` write limit, then `lock_key_nowait` → replay → mark → store the 204. No audit |
| `GET /me/drops` | session | B22b, My drops (`my_drops.py`): the caller's registrations, `tab=active\|finished`, pages of 20, a cursor tied to its tab, in one REPEATABLE READ snapshot |

Writes run in one tx: the Idempotency-Key's lock without waiting (`idempotency.lock_key_nowait`, B21e: a same-key request still running → 503 `INTERNAL` + `Retry-After` at once, nothing written) → lock the `users` row (`FOR NO KEY UPDATE`, so join/bid inserts that reference the user are never blocked) → Idempotency-Key replay → change → store the response → audit last. The key before the row: a live join with the same key waits for it at its `lock_key`, before the drop, never under it (B21e criterion 3).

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
`handle_changed_at` waits for B16e's rename. `account_for_msisdn` gives the phone login the account holding a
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
- **The rename's key update:** an UPDATE of `handle` is a key update in Postgres (0001's plain `UNIQUE` on
  `handle`; the `lower()` index alone wouldn't be): it takes the row's `FOR UPDATE` lock and holds that user's
  join, bid and session inserts (their foreign-key KEY SHARE) until the commit. 0014's note that the old
  `UNIQUE` "costs nothing" isn't true for a rename (B16e uses it, below).

**B16d:** `lock_account(conn, user_id) -> AuthState | None`: the user's row `FOR NO KEY UPDATE` (never `FOR UPDATE`,
so the user's bid, join and session inserts' KEY SHARE pass), or None for no such user. Support's session revoke
takes it first (`modules/auth` README, B16d).

**B16e, the rename** (`PATCH /me/handle`, `rename.py`; ADR-018 "As built" for B16e, contract 0.13.8). Before
the transaction: the `/me/*` bucket. In it: `lock_key_nowait` → `replay` (a stored 200 wins, whatever the rule says
now: rule 5) → O13's rule (`core.handles.handle_reason`: 422 `HANDLE_INVALID` + `reason`) → then, so that no
drop of the user can go LIVE under a rename and no join slips past it:
1. unlocked, the drops not ended (`drops.interface.not_ended`) and the user's ACTIVE registrations among them
   (`registrations.interface.registered_among`); one LIVE or PAUSED → 409 `HANDLE_LOCKED_LIVE`; then, still
   unlocked (`rename_state`, the DB clock, `handle_holder`), your own handle, the 30 days and another account's
   handle refuse (409): a rename sure to fail never takes a drop lock, so a loop of them can't starve a go-LIVE
   (security review M1);
2. the others (SCHEDULED, the old POSTPONED) `FOR SHARE` in id order (`drops.interface.lock_for_registration`,
   the join's lock; drop first, rule 3), each status re-checked (409 if it went LIVE): a start, cancel or postpone
   of them waits for the rename;
3. `lock_for_rename`: the user's row **`FOR UPDATE`** (the key update's lock, taken before the clock read);
4. `now` (the DB clock); a held drop starting within a minute (`START_MARGIN_MS`, or due and not started) →
   409 `HANDLE_LOCKED_LIVE` (concurrency review MINOR 1: a bid reads its identity before its drop lock, so a
   rename committing as a drop starts would let a bid hash the old handle); exactly the current handle → 409
   `HANDLE_TAKEN`; `core.handles.next_handle_change` (`handle_changed_at` + 30 days, NULL = never renamed) → 409
   `HANDLE_CHANGE_TOO_SOON` + `nextChangeAt`;
5. 1's reads again: an ACTIVE registration in a drop not held in 2 (a join committed between 1 and 3) → 503
   `Retry-After: 1`, nothing changed;
6. `set_handle` (`handle`, `handle_changed_at = now`); a unique violation (`users_handle_lower_uq`,
   `users_handle_key`: another account, any case) → 409 `HANDLE_TAKEN`; two users swapping handles at once may
   deadlock in the unique checks → 503;
7. store the 200 (`handleChangeableAt` = now + 30 days) → audit last. Errors aren't stored under the key.

A change of case only of your own handle counts as the rename (the owner's D2). Past bids keep `bids.handle`
and the public log its hashes (rule 4); `bid_identity` / `public_identities` read the new handle from the
commit on. A freed handle is free for anyone at once (D3, the owner's standing approval: holding freed handles
is a before-launch row in BACKLOG §3, beside reserved names and look-alikes).

How it takes turns (no cycle): a join of the user before its drop's start time waits on the row lock (its
INSERT's KEY SHARE) while holding its own drop `FOR SHARE`, which the rename never asks for (up to the rename's
remaining waits, each ≤ the 2 s `lock_timeout`: rare, the user renaming and joining at once); a join from the
start time on (B20a), holding its drop `FOR UPDATE` or finding it LIVE, takes the row `FOR KEY SHARE NOWAIT`
first and on a miss lets the drop go and tries again (`registrations.repo.join_clock`), so it never waits on a
rename while it holds a running drop; a go-LIVE never waits on a rename (none holds a
drop in the minute before its start, and a rename holds a drop for a few lock waits at most); a bid waits on a
rename only in the 503 window (the renamer's own bid, or its rejected-attempt row, on a drop joined meanwhile),
for the rename's remaining statements; B16d's revoke (`lock_account`, `FOR NO KEY UPDATE`, then the user's `auth_sessions`)
conflicts with `FOR UPDATE` both ways and takes turns: the rename never touches `auth_sessions` and the revoke
never touches `drops`. The user's own login, refresh or sign-in session insert waits for the rename's commit.

The re-read in 5 is final because every ACTIVE registration is made by an INSERT, whose foreign-key check
takes KEY SHARE on the user's row and so waits for the rename's `FOR UPDATE` (concurrency review NIT 7). A
change that makes ACTIVE registrations another way (an `UPDATE registrations SET drop_id`, say, for V2's
"postpone keeps entries") must lock the user's row too, or the rename must read again under another lock.

**B20b** (migration 0018): the entry-fee tick, `users.entry_fee_ack_at`, set once by the join that recorded it, at
its time; `users_entry_fee_ack_guard` refuses any change once set (never NULL again, never another time).
`entry_fee_acknowledged(conn, user_id)`: an unlocked read (True is final). `acknowledge_entry_fee(conn, user_id,
at)`: the join's write, under its drop lock, so it never waits for the user's row: one statement, the row `FOR NO
KEY UPDATE NOWAIT` (the UPDATE's own lock: foreign-key checks' KEY SHARE never conflicts with it) then the UPDATE
`WHERE entry_fee_ack_at IS NULL`; a held row (a login, consent or preferences write, support's session revoke
while it waits for the audit lock, a rename) raises `AckRowBusyError`, and the join retries
(`modules/registrations`). Shown as `Me.entryFeeAcknowledged`. **The tick is the first commit's time, not the
earliest join's:** when two first joins of one user race, the one that commits its tick first sets it, so the
tick can be later than the other's `registered_at` (both registrations are ticked joins; no invariant may assume
"tick ≤ every registration since 0018").

**B22a:** `Me.unreadNotifications` is `notifications.interface.unread_count` in `/me`'s snapshot. The inbox's two
routes live in this router with the other `/me/*` routes (a new router would change `api.py`, the HTTP stack);
their logic, SQL and bodies are `modules/notifications`' (`inbox.py`, `inbox_repo.py`, `schemas.py`).

**B22b, My drops** (`GET /me/drops`, `my_drops.py`; contract 0.13.24, B22b plan §3). A read: a session, no
consent, one REPEATABLE READ snapshot, no lock, no write, no clock read. The SQL reads `registrations`, `drops`,
`products` (and, for a cancel's time, `audit_log`) read-only, as `public_log` and the inbox do, so nothing in
`modules/registrations` (the bid path) changed. Every registration of the caller is a row, ACTIVE or REFUNDED (a
left one is deleted); a drop whose product has no image is hidden, as in every public read.
- **Active:** SCHEDULED, LIVE, PAUSED; LIVE and PAUSED first, then the soonest start, then the id (the stored
  status decides: a LIVE drop past its deadline stays until the engine closes it). **Finished:** the rest but
  DRAFT, newest end first (the reports rule: `closed_at`, a cancel's first `drop.cancelled` audit time, the old
  POSTPONED's `funding_checked_at`), then the id.
- **The cursor:** base64url JSON with the tab's letter and its key (rank, start ms, id / end ms, id), ≤ 200
  characters; anything else (another tab's, malformed, out of range) is 422 `VALIDATION`, decided in the router
  before the snapshot is taken (a junk cursor costs no pool connection).
- **A row:** `mine` from the registration as stored (`spentSantim` is `core.fees.gross_spend`, the one formula with
  `DropResult`'s; `spent_santim` never goes down, so a refunded row keeps its
  figures; `GET /drops/{id}/me` answers zeros then); `nextFeeSantim` only in Active and while ACTIVE;
  `outcome.refundedSantim` = entry + bid fees of a REFUNDED registration (what the cancel or the old postpone gave
  back); `leaderHandle` the leader's current handle (`handles_of`) on LIVE, PAUSED, AWARDED, FULFILLED,
  FORFEITED; `won` and `claimStatus` from `claims.interface.claim_statuses` (the award's winner, the claim's
  status only).
- **Privacy:** only the caller's rows; another player by handle only; no phone, mask, name or claim contact read.
- **Scale:** the read goes by `registrations_user_drop_idx` (`(user_id, drop_id)`, migration 0021, B22e); before it
  every page scanned the table (its key is `(drop_id, user_id)`).

**B22d part 1** (contract 0.13.26; plan `docs/tasks/B22d/plan.md` D1–D5). `Me` adds four fields, read in `/me`'s
snapshot with the rest (`db_now_ms` first; no lock, no write):
- `phoneMaskedOwn` = `core.phone.own_phone_mask` (the first national digit and the last 3, O15), computed into
  `Profile.phone_masked_own` (`repr=False`). `Profile` is the owner's own view and only `GET /me` sends it; what
  others see is `bid_identity` / `public_identities` (2 digits, opt-in), so the own mask has no other way out.
- `verification`: `TELEBIRR_KYC` when the account has a `telebirr_open_id` (made by the telebirr login, which
  copies telebirr's KYC), else `SMS` (sign-up, the code login): every phase-1 account. The profile query reads
  `telebirr_open_id IS NOT NULL`, never the id.
- `pendingClaim`: `claims.interface.pending_claim` (its status only, never a claim's personal field).
- `handleChangeableAt`: `core.handles.next_handle_change(handle_changed_at, now)` (B16e's 30 days), or `now` when
  that is None. The rename's other refusal (in a LIVE or PAUSED drop) isn't in it.
- `stats` and `onboarding` are B22e's (below).
- `openPollChoice` (B34b, contract 0.13.44): `polls.interface.open_poll_choice`, the caller's own
  `{pollId, optionId}` in the poll `GET /polls/current` shows (OPEN and inside its times by `clock_timestamp()`),
  else null: one statement through `polls_one_open` and `poll_votes`' primary key `(poll_id, user_id)`
  (`tests/integration/test_b34b_me_choice.py` pins the plan). Only in the owner's own `/me`.

**The consent-free opt-out** (plan D5; the contract's "withdrawing is never consent-gated"): `PATCH /me/preferences`
takes a session (`CurrentUserDep`), and FastAPI parses the body first (422). Then
`auth.interface.require_consent` (the gate's one check, shared with `consented_user`) runs unless
`PreferencesPatch.only_turns_off()`: every field sent is one of `OPT_OUTS` (`showMaskedPhone`,
`remindersEnabled`, `smsReminders`, `newDropAlerts`) and is `false`. Then the `/me/*` limit (429), then the
transaction as before. `locale` never passes. The meta test lists the route in `CONSENT_BY_BODY`
(`tests/meta/test_write_routes_gated.py`).

**B22e** (contract 0.13.29, migration 0021; plan `docs/tasks/B22e/plan.md` P2–P11):
- `Me.stats {dropsJoined, wins, monthWins}` and `Me.onboarding {dropJoined, checklistHidden}`, read in `/me`'s
  snapshot (`me_stats.py`: one read-only statement, no lock, no write). `dropsJoined` counts the caller's
  registrations, ACTIVE or REFUNDED (a left one is deleted), on `registrations_user_drop_idx` (index-only where the
  visibility map allows); `dropJoined` is
  `dropsJoined > 0`. `wins` counts the caller's awards, every fulfilment status (a forfeited prize too);
  `monthWins` those whose `closed_at` is in [start, end) of the Addis month holding the snapshot's `db_now_ms`
  (`core.reports.addis_month_bounds_at`). The SQL reads `registrations` and `awards` read-only, as `my_drops.py`
  does, so neither the bid path nor the close changed. `awards` has no index by winner (plan P5: about one row per
  awarded drop; revisit at about 10,000). Counts of the caller's own rows only.
- `homeChecklistHidden` (`users.home_checklist_hidden`, 0021) is a preference column (`PREFERENCE_COLUMNS`,
  `Preferences`, `PreferencesPatch`): not one of `OPT_OUTS`, so changing it needs the current consent, like
  `locale`. Not audited. `onboarding.checklistHidden` is the same value.
- `sms_reminders` defaults to `true` (0021): the telebirr login's `insert_user` takes it; sign-up's
  `create_phone_account` sets it from its switch. Existing accounts keep theirs (the owner's D1: no backfill). The
  switch covers the reminder and the result and cancel SMS that aren't about money or a win (a lost drop, one
  without a winner, a refund-free postpone or cancel: `core.notices.channels`); new-drop alerts follow their own.
