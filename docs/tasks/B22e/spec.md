# B22e — Me's stats and onboarding, the `registrations` index, `homeChecklistHidden`, `smsReminders`' default, `AckTrue`

**Status:** split from B22d at its plan gate (29 Nov 2026, the project-lead's split, the owner's standing approval):
B22d's scope 1 (`stats`, `onboarding`), 2, 3, 6 and 7, after B22d part 1 (contract 0.13.26). Proposed.
**Depends on:** B22d part 1 (merged: `/me`'s four fields, the consent-free patch). Before it: the perf on `main`
(BACKLOG §3) if a perf row is still owed there, since this task runs every perf test.
**Read first:** `docs/tasks/B22d/spec.md` (scopes 1–3, 6, 7 as first written), `docs/tasks/B22d/plan.md` and
`report.md` (part 1), `docs/tasks/B22b/plan.md` D8 and `report.md` §4 (the index, security-privacy MINOR-1),
`contracts/openapi.yaml` (every `x-task: B22e` mark and the B22e `x-pending` on `Preferences`), BACKLOG §4
"### B22e", `app/modules/users` (README: B22b, B22d), `app/modules/users/my_drops.py`,
`app/modules/registrations/schemas.py` (`AckTrue`), `app/core/limits.py` (the Addis month), B13d (migration rule).

## Goal
The Me tab's stats and Home's "Get started" come from the server without scanning `registrations` on every app
open. Home's checklist can be closed. Drop-start SMS reminders are on by default (O14). `isAdult` is strict on every
route.

## Scope
1. **Migration 0021** (a bid-transaction table, `registrations`: B13d runs every perf test):
   - **`registrations (user_id, drop_id)`**, a launch blocker (B22b plan D8, security-privacy MINOR-1). It serves
     `GET /me/drops`' two tabs and the stats. The plan says how the index is built on a live table: a plain
     `CREATE INDEX` holds off joins while it runs; `CREATE INDEX CONCURRENTLY` needs its own autocommit block in
     Alembic and a re-run plan if it leaves an invalid index. Show one `EXPLAIN (ANALYZE, BUFFERS)` of both tabs and
     of the stats read, before and after, on a seeded table of launch size (assumed 10,000 users × 100 drops). The
     bid's UPDATEs of `bids_used` / `spent_santim` stay HOT (`user_id` never changes); the join's INSERT writes one
     more index entry, so `make perf AB=main` shows the join and the bid neutral.
   - **`users.home_checklist_hidden boolean NOT NULL DEFAULT false`**, with the grants the other preference
     columns have.
   - **`users.sms_reminders` default `true`** for accounts not made by sign-up (O14). Sign-up keeps setting it from
     its switch. A backfill of existing accounts changes what existing players receive, so it is **the owner's
     call** (D1 below). The recommendation is the column default only.
   - Weigh an **`awards (winner_user_id)`** index for `stats.wins` and B22d's `pendingClaim` (both scan `awards`
     by winner today: one row per awarded drop). `awards` is written by the engine's close (a perf path), so the
     plan says whether it is worth it at launch size.
2. **`Me.stats {dropsJoined, wins, monthWins}`** in `/me`'s snapshot:
   - `dropsJoined`: the caller's registrations. Say whether a refunded one counts. The recommendation is yes: you
     joined, and the drop was cancelled.
   - `wins`: the caller's awards, a forfeited prize included (as `GET /winners` lists forfeited wins).
   - `monthWins`: the awards whose `closed_at` falls in this Africa/Addis_Ababa month, the month's bounds from the
     snapshot's `db_now_ms`. A new pure `core.limits` month-start helper is tested first (`addis_month_key` exists).
3. **`Me.onboarding {dropJoined, checklistHidden}`** (O42): `dropJoined` = an EXISTS on the caller's registrations
   (the index); `checklistHidden` = `preferences.homeChecklistHidden`.
4. **`homeChecklistHidden`** in `Preferences` and `PreferencesPatch` (`users.repo` `PREFERENCE_COLUMNS`,
   `_SET_PREFERENCES_SQL`, `Profile`). It is **not** in B22d's `OPT_OUTS`: hiding a checklist isn't withdrawing
   anything, so it needs the current consent like `locale` (say so in the contract).
5. **`smsReminders`' default** (the `x-pending` on `Preferences`): the column default plus D1's answer. Accounts made
   by the telebirr login (`insert_user`) take the default.
6. **BACKLOG §4 rows** (moved from "### B22d"):
   - `AckTrue`: move B20b's `AckTrue` (`app/modules/registrations/schemas.py`) to `app/shared/schemas.py`. Use it in
     `/me/consent`, `/auth/signup` and the join, and in place of B22a's `_StrictTrue`
     (`app/modules/notifications/schemas.py`, the read body's `all`). Add a test per route for `1`, `1.0` and
     `"true"` (422).
   - `registrations/service.py` `my_state` and `member_state` use `core.fees.gross_spend` instead of writing the
     gross formula inline.
   - If these two make the task bigger than M, split them off as **B22g** (S, perf on the join).

## Criteria
- Every B22e mark in the contract is removed in one patch bump (after 0.13.26), and the `x-pending` on `Preferences`
  goes.
- `Me.stats` and `Me.onboarding` match the contract for a new account, one with joins (one refunded), and one with
  wins this month and before it (a month boundary in Addis time, from the DB clock).
- `homeChecklistHidden` round-trips through `PATCH /me/preferences` (consent needed) and `GET /me`.
- A telebirr-made account starts with `smsReminders: true`; sign-up's switch decides for a phone account; existing
  accounts are as D1 says.
- `1`, `1.0` and `"true"` are 422 for `isAdult` on all three routes and for the read body's `all`.
- The index exists, and the report shows `EXPLAIN (ANALYZE, BUFFERS)` of both My drops tabs and the stats read,
  before and after, on a launch-size table. `make perf AB=main` is neutral on the join and the bid.

## Decisions for the owner
- **D1 — existing accounts' `smsReminders`:** a column default only (recommended: nothing changes for anyone who
  has an account) or a backfill to `true` for accounts not made by sign-up. A backfill changes what existing
  players receive, so it is the owner's.

## Gates
`make gate`; **`make perf AB=main`** (0021 on `registrations`, a bid-transaction table: every perf test, B13d;
`AckTrue` changes `app/modules/registrations`); security-privacy (stats are the caller's own; `homeChecklistHidden`
isn't an opt-out), contract-keeper, concurrency-clock (`monthWins`' month bounds on the DB clock; the index build on
a live table).
