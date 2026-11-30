# B22e plan: 0021's `registrations` index, Me's stats and onboarding, `homeChecklistHidden`, `smsReminders`' default

**auto-approved.** /pm started this task in chain mode (`/task B22e auto`, 30 Nov 2026). Branch `task/B22e`, cut from
`main` at 3b4d352. Contract 0.13.28 → **0.13.29** (a patch). Migration head `0020_drop_time_floor` → **`0021_me_stats`**.

## 0. The owner's answers

- **D1 is answered by the owner** (30 Nov 2026, in /pm's session). /pm asked "Start B22e, keeping the SMS-reminder
  change to new accounts only?" and the owner answered **"Start B22e"**. So D1 = **a column default only**: nothing
  changes for any existing account, and there is no backfill.
- **The owner's standing approval** (27 Nov 2026, "Yeah lets accept there recommendations"): every recommended
  answer below is taken without waiting, the split (§2) included.
- **Testing, at the owner's word** (30 Nov 2026: features and integration first, perf and hardening later):
  - Run: `make check`, the new and changed test files, and the migration tests.
  - Owed (in the report's board changes, not asked about): `make gate` and `make perf AB=main`.
  - The spec's "Before it: the perf on `main`" line is deferred by the owner, and so is its `make perf AB=main`
    criterion (doc conflict 3).

## 1. Scope (after the split)

1. **Migration 0021:**
   - `registrations_user_drop_idx` on `registrations (user_id, drop_id)` (the launch blocker);
   - `users.home_checklist_hidden boolean NOT NULL DEFAULT false`;
   - `users.sms_reminders` default `true`.
2. **`Me.stats {dropsJoined, wins, monthWins}`** and **`Me.onboarding {dropJoined, checklistHidden}`** in `/me`'s
   snapshot.
3. **`homeChecklistHidden`** in `Preferences` and `PreferencesPatch`. It needs the current consent: it is not one of
   B22d's `OPT_OUTS`.
4. **`smsReminders`' default** (the `x-pending` on `Preferences`): the column default, per D1.
5. **Contract 0.13.29:** B22e's 5 marks and the `x-pending` go.
6. **The launch-size `EXPLAIN (ANALYZE, BUFFERS)`**, before and after, in the report.

## 2. Decisions (recommended answers; the owner's standing approval, 27 Nov 2026)

- **P1. Split: `AckTrue` and `gross_spend` go to B22g** (`docs/tasks/B22g/spec.md`, S). This is the project-lead's
  recommendation at scope.
  - B22e's code then stays out of `app/modules/registrations`. Its perf need is only B13d's migration rule.
  - ledger-money leaves the panel: B22e moves no money and reads none.
  - B22g shares `app/modules/users/schemas.py` (`ConsentIn`) with B22e, so it runs after B22e, not alongside.
  - The two BACKLOG §4 "### B22e" rows (`gross_spend`, `AckTrue`) are retagged B22g at the close.
- **P2. The index is built `CONCURRENTLY`, first, in its own autocommit block** (Alembic
  `op.get_context().autocommit_block()`; `migrations/env.py` already runs `transaction_per_migration=True`, as
  Alembic advises for this). Why not a plain `CREATE INDEX`:
  - A plain build holds `registrations` in SHARE mode for the whole build. That blocks every join's INSERT, every
    bid's UPDATE of `bids_used` / `spent_santim` and every refund's UPDATE.
  - While the plain build waits for its lock, each of those queues behind it.
  - `CREATE INDEX CONCURRENTLY` takes SHARE UPDATE EXCLUSIVE, which no join, bid, leave or refund conflicts with
    (they take ROW EXCLUSIVE). Nothing queues behind it.
  - The cost: two passes over the table, and a wait for transactions already running. No join, bid, leave or
    refund waits on it; it does hold off autovacuum, ANALYZE and other DDL on `registrations` while it runs
    (concurrency review NIT-4).
  - **No `lock_timeout` on the build.** Its waits are for older transactions (virtual xid locks), which no join
    or bid waits behind. A timeout would only make it fail half-built.
  - **The re-run plan.** A failed or cancelled build leaves an INVALID index. 0021 runs
    `DROP INDEX CONCURRENTLY IF EXISTS registrations_user_drop_idx` before the build. Alembic's version stays at
    0020 until the whole migration commits, so running `alembic upgrade head` again drops the invalid index and
    builds it again. The build runs only when no valid index of that name exists (concurrency review NIT-1).
  - The `users` part comes **after** the build, in the migration's own transaction. A failure in it leaves the
    built index and version 0020, and the re-run keeps that valid index and retries the `users` part.
  - No migration transaction holds `registrations` and `users` together. That rules out the deadlock the scope found,
    where a join holds one of them while it waits for the other.
- **P3. The `users` part follows 0018: `SET LOCAL lock_timeout = '2s'`, then one `ALTER TABLE users`.**
  - The statement is `ADD COLUMN home_checklist_hidden boolean NOT NULL DEFAULT false, ALTER COLUMN sms_reminders
    SET DEFAULT true`. Both change the catalogue only (a constant default since Postgres 11: no rewrite).
  - ACCESS EXCLUSIVE on `users` is held for milliseconds. Behind a long transaction it fails fast after 2 s (retry
    it), rather than queue every join, bid and login foreign-key check behind it.
  - No new grants: `users` has table-level grants (0001: `drop_app` SELECT, INSERT, UPDATE; `drop_readonly`
    SELECT) and no column grants.
- **P4. Between drops, as 0015, 0016 and 0020.** Both directions start with a check that refuses with 55006
  `object_in_use` while a drop is LIVE or PAUSED, or a SCHEDULED one starts within 5 minutes (concurrency review
  NIT-2). The `users` part runs it again before its ALTER, since the build can take a while.
  - The check takes no lock, so it is best effort: a drop that goes LIVE between the check and the ALTER is not
    caught. Taking `drops` in ACCESS EXCLUSIVE mode, as 0020 does, would stall what the build avoids, and `drops`
    then `users` would take turns badly with `/me` (`users`, then `drops`).
  - The ALTER's 2 s `lock_timeout` bounds any stall of that drop's bids.
  - A join or bid that waits behind the ALTER waits at most those 2 s. If its own lock timeout fires first, it
    answers 503 + `Retry-After` and changes nothing (retry with the same key).
- **P5. No `awards (winner_user_id)` index at launch.**
  - `awards` holds one row per awarded drop, about 100 at launch (assumed). The stats read and B22d's
    `pendingClaim` scan one or two pages of it.
  - An index would put the engine's close (a perf path) into 0021 for no measurable gain.
  - The EXPLAIN run (§6) shows the awards part of the stats read, so the decision can be checked.
  - At the close the §4 row is marked weighed, with a trigger to revisit at about 10,000 awards.
- **P6. `dropsJoined` counts every registration of the caller, ACTIVE or REFUNDED.** A refunded one means you
  joined and the drop was cancelled or postponed. A left registration is deleted, so it isn't counted.
  - A drop whose product has no image is counted too. My drops hides it, but create and publish refuse such a
    product, so it exists only in test data.
  - **`onboarding.dropJoined` = `dropsJoined > 0`**: the same rows from the same index-only count. The spec's
    EXISTS would be a second query for the same answer.
- **P7. `wins` counts every award of the caller, a forfeited prize included** (as `GET /winners`, O23).
  - An award exists only for an AWARDED, FULFILLED or FORFEITED drop, and is never deleted.
  - **`monthWins`** counts those whose `awards.closed_at` falls in [start, end) of the Africa/Addis_Ababa month that
    holds the snapshot's `db_now_ms` (rule 2). Using both bounds means a row stamped after a clock step back is
    never counted as this month's.
  - `awards.closed_at` equals the drop's `closed_at` (the `close_time_wrong` invariant).
- **P8. The month helper is `core.reports.addis_month_bounds_at(ts)`**, beside the existing
  `addis_month_bounds("YYYY-MM")`. Both share one date rule, so there is no second Addis month rule (the scope's
  duplication note). Tested first: unit tests plus a Hypothesis property.
- **P9. The stats SQL lives in `app/modules/users/me_stats.py`.** It is one read-only statement on `registrations`
  and `awards`, as B22b's `my_drops.py` and B22d's `pending_claim` read other modules' tables (plan D1 there). That
  keeps `app/modules/registrations` (the bid path) and `app/modules/awards` (the close) unchanged.
  - It has one round trip, in `/me`'s REPEATABLE READ snapshot, takes no lock and makes no write.
  - It filters on `user_id = :caller` / `winner_user_id = :caller` only, and returns counts only.
- **P10. `smsReminders`' contract text says what the switch governs today.** It covers the drop-start reminder
  and the result and cancel SMS that aren't about money or a win (`core.notices.channels`: a lost drop; a drop
  that ended without a winner; a postpone or cancel with nothing refunded); new-drop alerts follow `newDropAlerts`.
  Sign-up's `smsReminders` says the same. Behaviour is unchanged (doc conflict 2; security MINOR-1, 2, contract
  MINOR-1, 3).
- **P11. A replayed `PATCH /me/preferences`** first sent before 0.13.29 returns its stored 200 without
  `homeChecklistHidden` (the key tables keep the old body: rule 5). The CHANGELOG says so: treat a missing field as
  false, or read `GET /me`. B26b handled its replays the same way.

## 3. Doc conflicts (listed, not picked silently)

1. **`sms_reminders`' default.**
   - `docs/tdd.md:396` says `DEFAULT false`.
   - O14 (`docs/v2-joint-plan.md:102`, "Drop-start SMS reminders, on by default"), the contract's `x-pending` and
     the spec say on.
   - Settled by the owner's D1 answer: the column default changes and nothing else does.
   - `docs/tdd.md:396` is updated to `DEFAULT true` (0021, B22e, O14).
2. **What `smsReminders` governs.**
   - The contract (openapi.yaml:3429–3432) and O14 describe one drop-start reminder.
   - `app/core/notices.py:10–12, 132` (B10, B22c) also sends a lost result, a drop without a winner and a
     refund-free postpone or cancel by SMS under the same switch.
   - So the new default turns on more than the reminder, for accounts made by the telebirr login (phase 2: none in
     production today; dev, test and seed accounts).
   - Recommendation (P10, taken): make the contract text true and change no behaviour. Whether those notices
     should have their own switch is a product question, left as a BACKLOG row for the close.
3. **Gates.** The spec says `make gate` + `make perf AB=main`, and the perf on `main` first. The owner, 30 Nov
   2026, says both are owed and not waited for. The owner decided this; recorded in §0.
4. **A stale version** in the spec ("one patch bump (after 0.13.26)"): main is at 0.13.28, so this is 0.13.29.

## 4. Criteria → tests

| # | Criterion | Evidence |
|---|---|---|
| 1 | Every B22e mark in the contract goes, in one patch (0.13.29), and the `x-pending` on `Preferences` goes | `python -m tools.contract_marks` (no B22e); `make openapi` (no drift); every new `/me` and preferences test checks the body against the contract (`check(contract, …)`) |
| 2a | The month bounds | `tests/unit/core/test_reports.py`: `test_month_bounds_at_*` (Addis midnight on the 1st; the instant before and at the start; December → January; agrees with `addis_month_bounds` and `addis_month_key`; naive refused) + `test_month_bounds_at_property` (Hypothesis) |
| 2b | `Me.stats` / `Me.onboarding` for a new account | `tests/integration/test_me_stats_api.py::test_a_new_account_has_no_stats` |
| 2c | … with joins, one refunded (and a left one gone) | `::test_joins_count_a_refunded_one_and_not_a_left_one` |
| 2d | … with wins this Addis month and before it (the month start from the DB clock) | `::test_wins_and_month_wins_across_the_addis_month_start` (a forfeited win counted) |
| 2e | Privacy: the caller's own only | `::test_stats_are_the_callers_own` (another user's joins and wins change nothing; the loser's `wins` is 0) |
| 3 | `homeChecklistHidden` round-trips through `PATCH /me/preferences` (consent needed) and `GET /me` | `tests/integration/test_preferences_api.py::test_home_checklist_hidden_round_trips`, `::test_home_checklist_hidden_needs_consent` (true and false: 403, nothing changed); `tests/unit/test_preferences_patch.py` (`only_turns_off` is False for it) |
| 4a | A telebirr-made account starts with `smsReminders: true` | `test_preferences_api.py::test_a_telebirr_account_starts_with_sms_reminders_on` |
| 4b | Sign-up's switch decides for a phone account | `test_signup_api.py` (the existing `smsReminders: False` case, plus a `True` case) |
| 4c | Existing accounts as D1 says (no backfill) | `tests/integration/test_b22e_migration.py::test_existing_accounts_keep_their_switch` (a row made at 0020 keeps `false`; a new row gets `true`) |
| 5 | `AckTrue` on all routes | **B22g** (split, P1) |
| 6a | The index exists (valid, `(user_id, drop_id)`) | `test_b22e_migration.py::test_the_index_and_columns_at_head` |
| 6b | Up, down, up; the re-run after an INVALID index; the refusal while a drop runs | `::test_up_down_up`, `::test_a_rerun_rebuilds_an_invalid_index`, `::test_refuses_while_a_drop_runs` (both ways); `tests/integration/test_migrations.py` (`EXPECTED_COLUMNS`, the round trips) |
| 6c | `EXPLAIN (ANALYZE, BUFFERS)` of both My drops tabs and the stats read, before and after, launch size | The report's §EXPLAIN (one run on a throwaway Testcontainers Postgres: 10,000 users × 100 drops = 1,000,000 registrations, assumed launch size). Not a gate |
| 6d | `make perf AB=main` neutral on the join and the bid | **Owed** (the owner, 30 Nov 2026). The bid's UPDATEs stay HOT (`user_id` and `drop_id` never change); a free join writes one more index entry, a paid join two (its non-HOT fee-link UPDATE), a leave none; no perf test times a join (concurrency review MINOR-2) |

## 5. Files

- **Contract:** `contracts/openapi.yaml` (0.13.29: `Me.stats`, `Me.onboarding` into `Me.required`;
  `Preferences.homeChecklistHidden` into `Preferences.required`; `PreferencesPatch.homeChecklistHidden`; the
  `x-pending` goes; `smsReminders`' text; `PATCH /me/preferences`' description and its 403) and
  `contracts/CHANGELOG.md`.
- **Migration:** `migrations/versions/0021_me_stats.py`.
- **Core:** `app/core/reports.py` (`addis_month_bounds_at`; `addis_month_bounds` shares its rule), README row.
- **Users:**
  - `app/modules/users/me_stats.py` (new: the stats read);
  - `repo.py` (`PREFERENCE_COLUMNS`, the profile and set SQL);
  - `service.py` (`Preferences.home_checklist_hidden`, `_profile`, `_merge`, `notification_contacts`);
  - `schemas.py` (`PreferencesOut`, `PreferencesPatch`, `MeStatsOut`, `MeOnboardingOut`, `MeOut`);
  - `router.py` (`get_me`);
  - `README.md`.
- **Docs:** `docs/tdd.md:396` (doc conflict 1); `docs/tasks/B22g/spec.md` (new).
- **Tests:**
  - `tests/unit/core/test_reports.py`;
  - `tests/unit/test_preferences_patch.py`;
  - `tests/integration/test_me_stats_api.py` (new);
  - `tests/integration/test_preferences_api.py`;
  - `tests/integration/test_signup_api.py`;
  - `tests/integration/test_b22e_migration.py` (new);
  - `tests/integration/test_migrations.py`;
  - fixes in the notification tests if the default reaches them (`test_inbox_notices.py:238`'s comment at
    least).
- **No change:** `app/modules/registrations`, `app/modules/awards`, `app/entrypoints/*`, golden files, the WS
  schema.

## 6. The launch-size EXPLAIN (evidence, not a gate)

- **Where:** a throwaway Testcontainers Postgres 16, never the owner's dev database.
- **Before:**
  1. Migrate it to 0020.
  2. Seed as the superuser, with the triggers off: 10,000 users, 100 products and drops (4 SCHEDULED, 1 LIVE, 95
     finished, a few CANCELLED with their audit rows), 1,000,000 registrations, an award per awarded drop.
  3. `ANALYZE`.
  4. Run `EXPLAIN (ANALYZE, BUFFERS)` of My drops' two first pages (the route's own `_PAGE` statements) and of
     `me_stats`' statement, for one user.
- **After:** `alembic upgrade 0021_me_stats` (the build's time recorded), `ANALYZE`, the same three plans.
- **Where it lives:** the script is `docs/tasks/B22e/explain_launch_size.py`, kept with the report so it can be
  run again (`uv run python docs/tasks/B22e/explain_launch_size.py`). Its output goes into the report.

## 7. Gates and panel

- **Run now** (with `-o faulthandler_timeout=600`, output to a file):
  - `make check`;
  - `tests/unit/core/test_reports.py` and `tests/unit/test_preferences_patch.py`;
  - `tests/integration/{test_me_stats_api,test_preferences_api,test_signup_api,test_b22e_migration,test_migrations,test_me_fields_api}.py`;
  - because the default reaches them: `test_notifications.py`, `test_inbox_notices.py`, `test_reminders.py`,
    `test_auth_api.py`;
  - `make openapi` and `python -m tools.contract_marks`;
  - `python -m tools.timing_scan` (no new timed read expected: the tests compare database clock reads, as B22d's
    did).
- **Owed** (report §7): `make gate`; `make perf AB=main` (B13d: 0021 is on `registrations`, so every perf test).
- **Reviewers**, after the code and before the report, never alongside a test run:
  - **security-privacy:** stats are the caller's own; `homeChecklistHidden` is not an opt-out; the reminder
    default and what it turns on (doc conflict 2);
  - **contract-keeper:** 0.13.29, the marks, the two `required` lists, the replay note, CHANGELOG;
  - **concurrency-clock:** 0021 on a bid-transaction table (the concurrent build, the re-run, the between-drops
    check, the `users` ALTER's lock); `monthWins`' Addis bounds on the DB clock.
- **ledger-money:** off the panel (P1: no money is read or moved).

## 8. Risks

- **The concurrent build has no precedent in the repo.**
  - Three things are new together: Alembic's autocommit block under asyncpg, `CREATE INDEX CONCURRENTLY` as a
    prepared statement, and the re-run.
  - The migration tests run all three: up, down and up; an INVALID index made by hand, then upgraded.
- **Test fallout from the default:**
  - Accounts made by `insert_user`, `tests/_db.insert_user`, `make_bidders` and `tools/seed.py` now start with SMS
    on.
  - Notification tests that assert exact SMS sets without setting the switch may change. They are run (§7) and
    fixed by setting the switch where a test means "off".
- **A real month boundary during a test:** the wins test seeds relative to the bounds of a DB clock read and checks
  the answer's month against reads before and after. If they straddle a month start, it reads again (an order, not
  a bound: B13a).
- **Perf, unmeasured until the owed run.** The bid stays HOT; a free join writes one more index entry, a paid join
  two, a leave none (corrected by concurrency review MINOR-2).
  The report says so.
