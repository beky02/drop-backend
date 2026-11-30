# B22d — Me's other fields, the consent-free preferences patch, and the inbox's CLAIM_UPDATE and DEMO_CREDIT rows

**Status:** split from B22b at its plan gate (29 Nov 2026, the owner's standing approval to take the recommended
split); B22b's scope after its part 1 (`GET /me/drops` with request 021, contract 0.13.24). **Split again at its
plan gate** (29 Nov 2026, the project-lead's split, the owner's standing approval): **part 1, built here**, is
scope 1's `phoneMaskedOwn`, `verification`, `pendingClaim` and `handleChangeableAt`, plus scope 4 (the consent-free
patch), in contract 0.13.26 (plan and report in this folder). **B22e** (`docs/tasks/B22e/spec.md`) takes scope 1's
`stats` and `onboarding` and scopes 2, 3, 6 and 7 (migration 0021, every perf test). **B22f**
(`docs/tasks/B22f/spec.md`) takes scope 5.
Done: part 1 merged into main `1cfb168` (29 Nov 2026); B22f merged `a9e0d75` (30 Nov 2026); the rest is B22e.
**Depends on:** B22b (part 1, merged; the contract's B22b marks that remain were retagged to B22d in 0.13.24), B22a
(the inbox writer), B16e (`handle_changed_at`, the rename's 30 days).
**Read first:** `docs/tasks/B22b/spec.md` (the scope as first written), `docs/tasks/B22b/plan.md` and `report.md`,
`docs/tasks/B22a/report.md` (writing a new inbox type), `docs/v2-joint-plan.md` Appendix A8, `contracts/openapi.yaml`
(every `x-task: B22d` mark and B22d `x-pending`), BACKLOG §4 "### B22d", `app/modules/users`,
`app/modules/claims`, `app/modules/notifications/inbox.py`, CLAUDE.md rule 11.

## Goal
The Me tab works from the server: every `Me` field the contract lists, the Home checklist switch, a preferences
patch that only turns things off without the current consent, and the two inbox notices still missing.

## Scope
1. **Me's fields** (the `x-task: B22d` marks on `Me`), in `/me`'s one REPEATABLE READ snapshot:
   - `phoneMaskedOwn` (the owner's own number, last 3 digits: O15; only ever to its owner);
   - `verification` (`SMS` for a phone login; `TELEBIRR_KYC` from phase 2: say which accounts are which today);
   - `stats {dropsJoined, wins, monthWins}` (this Africa/Addis_Ababa month on the database clock; say whether a
     refunded registration counts as joined);
   - `onboarding {dropJoined, checklistHidden}` (O42; `checklistHidden` = `preferences.homeChecklistHidden`);
   - `pendingClaim` (the oldest prize waiting for the winner's action, `Claim.status` not ended, or null: the
     claim's status only, never its personal fields);
   - `handleChangeableAt` (`core.handles.next_handle_change`, as `PATCH /me/handle`'s answer: in the past = now).
2. **`homeChecklistHidden`** in `Preferences` and `PreferencesPatch` (a `users` column: the migration, its default
   false and its grants).
3. **`smsReminders` on by default for accounts not made by sign-up** (O14, the B22d `x-pending` on `Preferences`);
   sign-up keeps setting it from its switch. Say what happens to existing accounts (a migration default only, or a
   backfill: the owner's call if it changes what existing players receive).
4. **The preferences patch that only turns notices and the mask off works without the current consent** (the B22d
   `x-pending` on `PATCH /me/preferences` and the root's): `showMaskedPhone`, `smsReminders`, `remindersEnabled`,
   `newDropAlerts` to false (and nothing else in the body) passes with a session whose consent is out of date; any
   other patch keeps 403 `CONSENT_REQUIRED`. Audit as today.
5. **The inbox's CLAIM_UPDATE** (a claim's status changes; `params.status`) and **DEMO_CREDIT** (demo money added;
   `params.amountSantim`, `drop_id` NULL) rows, through B22a's writer (`inbox_repo.insert`), written last in the
   transaction that commits the change (B22a hand-over: `createdAt` is the insert's clock); their
   `x-unimplemented-values` go. Say which claim transitions write a row (the admin's and the 14-day job's too).
6. **The `registrations (user_id)` index** (B22b plan D8; B22b security-privacy MINOR-1, **before B22d's Me stats
   ship and before launch**). `registrations` has only its `(drop_id, user_id)` key and Postgres 16 has no skip
   scan, so B22b's `GET /me/drops` scans the table on every page (the Finished tab's cost grows with all history,
   not with the caller), and scope 1's `stats` / `onboarding.dropJoined` would put the same lookup on `GET /me`,
   on every app open. Add `registrations (user_id, drop_id)` in this task's migration (a bid-transaction table:
   every perf test, B13d). Say how it is built on a live table (a plain `CREATE INDEX` holds off joins while it
   runs; `CREATE INDEX CONCURRENTLY` needs its own autocommit block in Alembic) and show one
   `EXPLAIN (ANALYZE, BUFFERS)` of both tabs and of the stats read, before and after, on a seeded table of launch
   size (assumed: 10,000 users × 100 drops). The bid's UPDATEs of `bids_used` / `spent_santim` stay HOT (`user_id`
   never changes); the join's INSERT writes one more index entry. If the index slips past launch, give
   `GET /me/drops` an in-flight cap as `public_log_in_flight` does (`app/shared/config.py`).
7. **BACKLOG §4 "### B22d"** (moved from "### B22b" row 2): `isAdult` as `AckTrue`. Move B20b's `AckTrue`
   (`app/modules/registrations/schemas.py`) to `app/shared/schemas.py`, use it in `/me/consent`, `/auth/signup`, the
   join and in place of B22a's `_StrictTrue` (`app/modules/notifications/schemas.py`, the read body's `all`), with a
   test per route for `1`, `1.0` and `"true"`.

## Criteria (for the plan to finish)
- Every B22d mark in the contract is removed in one patch bump; the `x-pending`s on `Preferences`,
  `PATCH /me/preferences` and the root's go; `Notification.type`'s `x-unimplemented-values` keep only DROP_POSTPONED
  (B25).
- `Me` matches the contract for an account made by phone and one made by telebirr (test data), with and without a
  pending claim; `phoneMaskedOwn` never appears in another user's response or in a log.
- A consent-free patch that only turns things off passes; any other is 403 `CONSENT_REQUIRED`, nothing written.
- A claim's status change and a demo credit each write one inbox row, in the same transaction, idempotent on retry.
- `1`, `1.0` and `"true"` are 422 for `isAdult` on all three routes and for the read body's `all`.
- The `registrations (user_id, drop_id)` index exists; `EXPLAIN (ANALYZE, BUFFERS)` of `GET /me/drops`' two tabs
  and of the stats read, before and after, on a launch-size table, in the report; `make perf AB=main` neutral on the
  join and the bid.

## Gates
`make gate`; **`make perf AB=main`** (moving `AckTrue` changes `app/modules/registrations`, a perf path; a `users`
migration and the `registrations` index are on bid-transaction tables: every perf test, B13d); security-privacy (Me's own mask, `pendingClaim`, the
consent-free patch), contract-keeper; ledger-money if DEMO_CREDIT's row reads the credit's ledger entry.
