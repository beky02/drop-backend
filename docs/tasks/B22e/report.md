# B22e report: 0021's `registrations` index, Me's stats and onboarding, `homeChecklistHidden`, `smsReminders`' default

This ran in chain mode (/pm) and was auto-approved.
- **D1 is the owner's answer** (30 Nov 2026, "Start B22e"): a column default only, no backfill.
- Every other plan answer is the recommended one under **the owner's standing approval (27 Nov 2026)**, the split
  included (plan P1: `AckTrue` and `gross_spend` are **B22g**, `docs/tasks/B22g/spec.md`, written here).
- Spec: `docs/tasks/B22e/spec.md`. Plan: `docs/tasks/B22e/plan.md`.
- Contract **0.13.29** (a patch, not breaking). Migration **0021** (head `0021_me_stats`). No golden change, no new
  `ErrorCode`, no WS change.
- **Perf path:** 0021 is on `registrations` (B13d: every perf test). `make perf AB=main` is **owed** (the owner,
  30 Nov 2026).

## 1. What changed

- **Contract 0.13.29** (`contracts/openapi.yaml`, `contracts/CHANGELOG.md`):
  - `Me.stats {dropsJoined, wins, monthWins}` and `Me.onboarding {dropJoined, checklistHidden}` are served and
    required.
  - `Preferences.homeChecklistHidden` is required; `PreferencesPatch.homeChecklistHidden` is accepted.
  - `Preferences`' `x-pending` is gone. `smsReminders`' text, and sign-up's, now say what the switch covers
    today: the reminder, plus the result and cancel SMS that aren't about money or a win (plan P10, doc
    conflict 2).
  - `PATCH /me/preferences`' description and its 403 say that `homeChecklistHidden` needs the consent.
  - The CHANGELOG's replay note: a PATCH stored before 0.13.29 replays without the field (plan P11).
  - All 5 B22e marks are gone (`tools.contract_marks`, `make openapi`: drift OK).
- **Migration 0021** (`migrations/versions/0021_me_stats.py`):
  - **`registrations_user_drop_idx` on `(user_id, drop_id)`**, built `CONCURRENTLY` first, in Alembic's autocommit
    block, only when no valid index of that name exists. It is preceded by `DROP INDEX CONCURRENTLY IF EXISTS`,
    the re-run plan for an INVALID index. No `lock_timeout` on the build.
  - **Then the `users` part** in the migration's transaction, with `lock_timeout` 2 s: `home_checklist_hidden
    boolean NOT NULL DEFAULT false` and `sms_reminders SET DEFAULT true` (one ALTER, catalogue only), and a column
    comment.
  - **Between drops:** an unlocked check (55006) for a LIVE or PAUSED drop, or a SCHEDULED one starting within 5
    minutes, before the build and again before the ALTER, both ways.
  - No backfill (D1). No new grant (table-level grants).
- **`core.reports.addis_month_bounds_at(ts)`**: the Addis month holding an instant. It shares one rule with
  `addis_month_bounds("YYYY-MM")` (plan P8). Tests came first.
- **`app/modules/users`:**
  - `me_stats.py` (new): one read-only statement in `/me`'s snapshot. It counts the caller's registrations (ACTIVE
    or REFUNDED), their awards (every status) and the awards closed in this Addis month, with the bounds from the
    snapshot's `db_now_ms`. `dropJoined` = `dropsJoined > 0`.
  - `homeChecklistHidden` is a preference column (`PREFERENCE_COLUMNS`, the profile and set SQL, `Preferences`,
    `PreferencesOut`, `PreferencesPatch`). It is not one of `OPT_OUTS`.
  - `get_me` adds `stats` and `onboarding`.
  - The README has a B22e section.
- **`docs/tdd.md:396`:** `sms_reminders DEFAULT true` (doc conflict 1).
- **The EXPLAIN evidence:** `docs/tasks/B22e/explain_launch_size.py` and its output `docs/tasks/B22e/explain.md` (§3).
- **Tests:**
  - new: `test_me_stats_api.py` and `test_b22e_migration.py`;
  - changed: `test_preferences_api.py`, `test_signup_api.py`, `test_migrations.py`, `test_reports.py`,
    `test_reports_props.py`, `test_preferences_patch.py`, `test_b17_v2_contract.py` (C37, C41,
    `test_no_b22e_mark_left`);
  - updated to the new default: `test_auth_api.py`, `test_notifications.py` (2 cases), `test_inbox_notices.py` (a
    comment), `test_notification_open_id.py`.

## 2. Criteria ↔ evidence (plan §4)

| # | Criterion | Evidence |
|---|---|---|
| 1 | B22e's marks and `Preferences`' pending go, in one patch (0.13.29) | `tools.contract_marks`: no B22e; `make openapi`: drift OK; `test_b17_v2_contract.py::test_no_b22e_mark_left`, C37, C41; every new `/me` and preferences answer checked against the contract |
| 2a | The month bounds | `test_reports.py::test_month_bounds_at_*` (5) and `test_reports_props.py::test_month_bounds_at_hold_the_instant` (Hypothesis) |
| 2b | A new account | `test_me_stats_api.py::test_a_new_account_has_no_stats` (by phone and by the telebirr login) |
| 2c | Joins, one refunded, one left | `::test_joins_count_a_refunded_one_and_not_a_left_one`, `::test_only_a_left_join_is_no_join` |
| 2d | Wins this Addis month and before it, from the DB clock | `::test_wins_and_month_wins_across_the_addis_month_start` (1 ms before the month's start and at it; a forfeited win counted) |
| 2e | Privacy: the caller's own only | `::test_stats_are_the_callers_own` |
| 3 | `homeChecklistHidden` round-trips; consent needed | `test_preferences_api.py::test_home_checklist_hidden_round_trips` (with a replay), `::test_home_checklist_hidden_needs_consent`, `::test_other_patches_still_need_consent` (3 new cases), `::test_bad_body_is_422_before_the_consent_check` (4 new); `test_preferences_patch.py` |
| 4a | A telebirr-made account starts with `smsReminders: true` | `test_preferences_api.py::test_a_telebirr_account_starts_with_sms_reminders_on`, `test_auth_api.py` |
| 4b | Sign-up's switch decides | `test_signup_api.py::test_signups_switch_decides_sms_reminders` (on) and the existing off case |
| 4c | Existing accounts unchanged (D1) | `test_b22e_migration.py::test_up_down_up_and_no_backfill` |
| 5 | `AckTrue` | **B22g** (split, plan P1) |
| 6a | The index exists | `test_b22e_migration.py::test_the_index_and_columns_at_head` (valid, ready, `(user_id, drop_id)`) |
| 6b | Up/down/up, the re-run, between drops | `::test_up_down_up_and_no_backfill`, `::test_a_rerun_rebuilds_an_invalid_index` (an INVALID index rebuilt; after a failure past the build, the same valid index kept), `::test_refuses_while_a_drop_runs[LIVE, PAUSED, SOON]`; `test_migrations.py` |
| 6c | EXPLAIN before and after, launch size | §3 and `docs/tasks/B22e/explain.md` |
| 6d | `make perf AB=main` neutral on the join and the bid | **Owed** (§5) |

## 3. Runs (at the owner's word, 30 Nov 2026: no `make gate`, `make perf` or `make verify`)

How every run was made:
- With `-o faulthandler_timeout=600`, output to a file.
- No other test run was going. An early `ps … | grep -c pytest` counted 2, but that was this shell's own command
  line, which contained the word; `ps` on its own showed none.
- The Mac was on battery (31% at the start), with 24 GiB free.

The runs:
- **`make check`** on `4814046`'s tree: ruff, ruff format, mypy (strict, changed files), import-linter (6 contracts
  kept). **4,203 passed**, 1 skipped, 2 xfailed (79 s).
- **The migration tests:** `test_b22e_migration.py` **5 passed**. In the run of the reached suites below,
  `test_migrations.py` (the `users` column set, up/down/up from base) passed.
- **The new and changed slow files:**
  - `test_me_stats_api.py`: **5 passed**.
  - `test_preferences_api.py`, `test_signup_api.py` and `test_me_fields_api.py`: **95 passed**.
- **The suites the new default reaches:**
  - `test_notifications.py`, `test_inbox_notices.py`, `test_reminders.py`, `test_auth_api.py` and
    `test_migrations.py`: 92 passed, **3 failed**.
  - The 3 assumed SMS off by default: `test_auth_api.py`'s defaults; `test_notifications.py`'s NO_WINNER and
    refund-free POSTPONED cases, which now also go by SMS (doc conflict 2, as the plan foresaw).
  - Fixed: the defaults updated; the two cases name the switches they mean. Then `test_notifications.py` +
    `test_auth_api.py`: **62 passed**.
  - `test_admin_claims_api.py`, `test_invariants.py`, `test_b10_db_guards.py` and `test_invariants_b11.py` (they
    read notification rows): **142 passed**.
- **The unit and property files:**
  - `test_reports.py` + `test_reports_props.py`: 45 passed.
  - `test_preferences_patch.py`: 19 passed.
  - `test_b17_v2_contract.py` + `test_notification_open_id.py`: passed (in `make check`).
- **`make openapi`:** drift OK. Marks per task: B21h 1, B23b 2, B23c 4, B25 16, B26c 4 (no B22e).
- **`python -m tools.timing_scan`:** no entry for the new or changed tests. No clock read is a bound: the month test
  compares database clock reads, and the awards come from the listed `awarded_drop`.
- **`make gate DRY=1`** (prints only), on `9ed18eb`:
  - 29 changed paths;
  - slow tests: **169 of 174 files, 2,814 of 2,831 tests** (`users/router.py` reaches every rig that calls
    `/v1/me`; 0021 names `drops`, `registrations` and `users`);
  - **perf paths:** `migrations/versions/0021_me_stats.py`. **Perf tests: 19**, every one ("touches drops,
    registrations, users, of the bid transaction").
- **After the review fixes (`2c7b88a`):**
  - `make check`: **4,203 passed**, 1 skipped, 2 xfailed (86 s).
  - `make openapi`: drift OK.
  - mypy on app, tools, tests and the script: 638 files clean.
  - `test_b22e_migration.py`: **6 passed** (the `SOON` case added). Its first run failed on the new case's own
    set-up (a non-ms `registration_opens_at` refused by 0001's CHECK); fixed in the test.
  - With `test_migrations.py`: passed.
  - The migration suites that upgrade to head over kept rows (`test_b22a_migration.py`, `test_b20b_migration.py`,
    `test_b23d_migration.py`, `test_b09g_migration.py`), plus `test_b21f_migration.py`, `test_b26_migration.py`
    and `test_b27b_dev_data.py`: **90 passed**. The new "about to start" refusal trips none.
  - bandit on `users` and `core/reports.py`: clean. `make golden`: no diff.
- **The launch-size EXPLAIN** (`docs/tasks/B22e/explain.md`, a throwaway Testcontainers Postgres 16):
  - Seeded with the triggers off, then `VACUUM ANALYZE`.
  - Timings are on battery under load, so the buffer counts are the measure (top node, warm cache).
  - **The build:** `alembic upgrade 0021_me_stats` took **1.0 s** (launch) and 0.8 s (history) on about 1,000,000
    rows. The index is 47–48 MB (the table's heap is 97 MB).

| Size | Read | Before 0021 | After 0021 |
|---|---|---|---|
| launch: 10,000 users × 100 drops, all in all (1,000,000 rows) | My drops, active | 26 buffers, 0.1–0.4 ms | 26, 0.1–0.2 ms |
| | My drops, finished | 386 buffers, 0.4–1.9 ms | 386, 0.4–0.8 ms |
| | Me's stats | **12,397 buffers** (8,340 hit, 4,057 read), parallel seq scan, **31–68 ms** | **5 buffers**, index-only scan, **0.04–0.08 ms** |
| history: 10,000 users × 1,000 drops, 1 in 10 (1,002,039 rows) | My drops, active | 22 buffers, 0.06–0.3 ms | 22, 0.07–0.2 ms |
| | My drops, finished | **3,135 buffers** (995 key probes), 3.3–12.9 ms | **153 buffers** (the user's 99 rows by the index), 1.1–1.7 ms |
| | Me's stats | 12,386 buffers, parallel seq scan, 20–35 ms | **14 buffers**, index-only scan, 0.06–0.08 ms |

What the table shows:
- **Before 0021**, My drops is driven from `drops`, probing the `(drop_id, user_id)` key once per drop of the tab.
  It isn't a sequential scan, as the BACKLOG row assumed, but its cost grows with every drop ever run (995 probes
  with history).
- **After 0021**, the history case reads the caller's own rows instead.
- **The stats read** without the index is a full parallel scan of `registrations` on every `GET /me` (12,400
  buffers); with it, 5–14 buffers.
- `awards` (67 and 742 rows) is one or two pages by sequential scan, so no index (plan P5).

## 4. Reviews

On `9ed18eb`, the panel as in plan §7: security-privacy, contract-keeper, concurrency-clock. ledger-money is off it
(plan P1: no money read or moved). **No BLOCKER or MAJOR from any.** Fixed in `2c7b88a`; no reviewer re-read the fixes.

| Reviewer | B / M / m / n | Fixed | Left |
|---|---|---|---|
| security-privacy | 0 / 0 / 3 / 5 | MINOR-1 (sign-up's `smsReminders` text = `Preferences`'; the CHANGELOG's copy ask for the A4 and Settings switches); MINOR-2 (NO_WINNER in the text, the CHANGELOG and the plan); NIT-1 ("index-only where the visibility map allows"); NIT-2 (the script's docstring: evidence as of B22e, private names); NIT-4 (`tdd.md`: the index and the column) | MINOR-3 is an FYI to the owner (§6, §8) plus a BACKLOG row tied to the phase-2 telebirr login (§7); NIT-3 (the heavy guard): not added, buffers are the measure and a run takes under a minute (the docstring says so); NIT-5 (old replays): accepted, as in B26b |
| contract-keeper | 0 / 0 / 4 / 4 | MINOR 1 (NO_WINNER in; new-drop alerts follow `newDropAlerts`); 2 ("since 0.11.0 (B10)"); 3 (sign-up's text); 4 (Sync: mocks need the new fields; Deploy order: an older API sends no `stats`, `onboarding` or `homeChecklistHidden`, and answers 422 to a patch carrying it); NITs 5 ("since 0.13.29 on by default … (the telebirr login)"), 6 (the 403's wrap), 7 ("a server-only refactor"), 8 (the `GET /me` summary) | none |
| concurrency-clock | 0 / 0 / 2 / 5 | MINOR-1 (the docstring says how to recover a downgrade that failed after dropping the index: finish it, or build the index by hand); MINOR-2 (the write cost corrected in the migration, plan and report: a free join 1 entry, a paid join 2, a leave none; no perf test times a join, so it is reasoned, not measured, §5, §7); NIT-1 (a re-run keeps a valid index: no second build; tested by the index's oid); NIT-2 (refuses while a SCHEDULED drop starts within 5 minutes too; a `SOON` test case both ways); NIT-3 ("no *migration* transaction"); NIT-4 (what the build holds off; watch `pg_stat_progress_create_index`) | NIT-5 (`notification_contacts` fills `home_checklist_hidden=False` without reading it): kept, as the same function already does for `show_masked_phone` ("not read here"); optional invariant that the index exists at head: a §7 row |

What the reviewers confirmed:
- **Concurrency:**
  - The ordering, the deadlock reasoning and the re-run plan are sound, read against the installed Alembic
    (`autocommit_block` commits the per-migration transaction; the version is bumped in the transaction after
    it).
  - The unlocked guard is right: locking `drops` would risk a `drops` → `users` vs `/me` `users` → `drops`
    deadlock.
  - Both month bounds come from the snapshot's first statement; no `datetime.now()`; UTC+3 is right.
  - The month test won't flake.
- **Security:** the stats are the caller's own; `homeChecklistHidden` can't widen the consent-free opt-out; the
  EXPLAIN script touches only its container.
- **Contract:** the code and the contract agree, and the change is not breaking.

## 5. Gates not run, owed

- **`make gate`** (the owner, 30 Nov 2026), on AC power, alone, with `make dev` stopped. The selection is in §3: 169
  of 174 slow files.
- **`make perf AB=main`** (B13d: 0021 is a migration on `registrations`, so every perf test, 19). It must show:
  - `test_bid_perf`: the bid's p95 transaction time and drop-row hold in line with `main`; its UPDATEs of
    `bids_used` / `spent_santim` stay HOT, since neither indexed column changes (ideally the HOT share of updates
    on `registrations` recorded);
  - `test_engine_close_latency`: unchanged (`awards` has no new index);
  - `test_join_wallet_wait`: the drop-hold bound still met;
  - the rest in line with `main`.
  - **The gap** (concurrency review MINOR-2): no perf test times a join. A paid join writes 2 more index entries,
    a free one 1, so the join's cost is reasoned, not measured. A §7 row asks for a paid-join burst timing. The
    perf tables are small and stay cached, so the difference will look smaller than at launch size.
- **`make verify`:** at the owner's word only.

## 6. Deviations and follow-ups

- **Split** (plan P1): `AckTrue` and `gross_spend` are B22g (S, after B22e: both touch
  `app/modules/users/schemas.py`).
- **`onboarding.dropJoined` is `dropsJoined > 0`** (plan P6), not a separate EXISTS: the same rows, one query.
- **The EXPLAIN adds a "history" size** beside the spec's launch size. At 100 drops, My drops was already cheap
  without the index; with history the index is what keeps it flat.
- **Doc conflict 2, left as a product question:** `smsReminders` also governs a lost result, a drop without a
  winner and a refund-free postpone or cancel by SMS (`core.notices.channels`, B10/B22c). The new default turns those on for telebirr-made
  accounts (phase 2; none in production). The contract now says so; behaviour is unchanged. A BACKLOG row asks
  whether those notices should have their own switch (§7).
- **`awards (winner_user_id)`:** weighed and not built (plan P5). A size trigger at about 10,000 awards (§7).
- **`docs/tdd.md`:** the `sms_reminders` default, the new column and the index. The same block's `locale DEFAULT
  'am'` has been stale since 0014 (`en`): left, noted.
- **FYI for the owner** (security review MINOR-3): your D1 answer was about the reminder. The same switch also
  sends a lost drop, a drop without a winner and a refund-free postpone or cancel by SMS (service notices, not
  marketing: new-drop alerts keep their own switch, off by default). So the new default turns those on too, for
  accounts made by the telebirr login only (phase 2; no production account changes, and sign-up sets the switch
  itself). Nothing to decide now: a BACKLOG row makes "one switch or two, and the consent copy" a precondition of
  the phase-2 telebirr login (§7).

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B22e` (read-only, 30 Nov 2026). `<merge>` is the merge commit; main before it is
`3b4d352`. Nothing was edited.

**Merge message:**
`Merge task/B22e: 0021's registrations index and Me's stats (registrations_user_drop_idx on (user_id, drop_id), built CONCURRENTLY between drops, with a re-run plan for an INVALID index; the launch-size EXPLAIN: Me's stats 12,397 -> 5 buffers, My drops' history 3,135 -> 153; Me.stats {dropsJoined, wins, monthWins} and Me.onboarding {dropJoined, checklistHidden} in /me's one snapshot, the Addis month by core.reports.addis_month_bounds_at on the database clock; Preferences.homeChecklistHidden, consent-gated; users.sms_reminders DEFAULT true for accounts not made by sign-up, no backfill (D1); the awards index weighed, not built); contract 0.13.29 (patch, not breaking), migration 0021 (head 0021_me_stats), no golden; review fixes (security-privacy MINOR-1, 2, NITs 1, 2, 4; contract-keeper MINOR 1-4, NITs 5-8; concurrency-clock MINOR-1, 2, NITs 1-4); B22g's spec (AckTrue, gross_spend) (make gate and make perf AB=main owed at the owner's word, 30 Nov 2026)`

**BACKLOG.md**

- **§1, a new B22e row** (after the B26b row):
  ```
  - [ ] **B22e** — reviews on `9ed18eb`: security-privacy 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT; contract-keeper 0,
    0, 4, 4; concurrency-clock 0, 0, 2, 5; ledger-money not on the panel (plan P1: no money read or moved;
    `AckTrue` and `gross_spend` split off as B22g).
    - **Fix:** `2c7b88a`: security MINOR-1 (sign-up's `smsReminders` text = `Preferences`'; the CHANGELOG's copy
      ask), MINOR-2 (NO_WINNER in the text, the CHANGELOG and the plan), NITs 1, 2, 4; contract MINOR 1–4
      (NO_WINNER and new-drop alerts; "since 0.11.0 (B10)"; sign-up's text; Sync and Deploy order), NITs 5–8;
      concurrency MINOR-1 (how to recover a downgrade that failed after dropping the index), MINOR-2 (the join's
      write cost corrected: a free join 1 entry, a paid join 2, a leave none), NITs 1–4 (a re-run keeps a valid
      index, tested by its oid; the SOON refusal both ways; wording; watching the build). No reviewer re-read the
      fixes.
    - **Runs:** see B22e's report §3 (`make check` 4,203 passed on `4814046` and on `2c7b88a`, 1 skipped, 2
      xfailed; `test_b22e_migration.py` 5, then 6 after the fixes (the SOON case's set-up fixed in the test); the
      new and changed slow files 5 + 95; the suites the new default reaches 92 passed and 3 failed (tests assuming
      SMS off; updated, then 62 passed), 142 more; the kept-rows migration suites 90 after the fixes; mypy 638
      files clean; bandit clean; `make golden` no diff; drift OK; `timing_scan`: no new clock read; the
      launch-size EXPLAIN (`docs/tasks/B22e/explain.md`); `make gate DRY=1` on `9ed18eb`: 169 of 174 slow files,
      19 perf tests). On battery; no timing judged.
    - Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
    - **Left:** security MINOR-3 (an FYI to the owner: `smsReminders`' wider scope, §4 No task yet, before the
      telebirr login), NIT-3 (no heavy-run guard on the EXPLAIN script), NIT-5 (old replays without the field:
      accepted, as in B26b); concurrency NIT-5 (`notification_contacts` fills `home_checklist_hidden` without
      reading it: kept), the optional index invariant (§4 B12c), the paid-join timing (MINOR-2's gap, §4 No task
      yet)
  ```
- **§1 pointer fixes:**
  - B20b row: "`isAdult`'s `Literal[True]` (pre-existing, §4 B22e)" → "(pre-existing, §4 B22g)".
  - B22b row, "**Fix:**": "(the index into B22d's scope, a launch blocker, §4 B22e since B22d's split)" → "(the
    index into B22d's scope, a launch blocker; done in B22e's 0021, `<merge>`)".
  - B22b row, "**Left:**": "`registrations/service.py` (§4 B22e)" → "(§4 B22g)".
  - B22d row, "**Left:**": "`pendingClaim`'s scan of `awards` by winner (§4 B22e)" → "(weighed in B22e, not built:
    §4 No task yet, revisit at about 10,000 awards)".
- **§2 pointer fix:** in the 0.13.26 row, "**Not yet:** `Me.stats`, `Me.onboarding`, `homeChecklistHidden`,
  `smsReminders`' default (B22e)" → append "(served in 0.13.29, the row below)", as the B22f note does.
- **§2, a new row** (after the 0.13.28 row; the copy ask is drop-frontend's work, so it goes here, not in §4):
  ```
  - [ ] drop-frontend syncs contract 0.13.29 (B22e, merged `<merge>`, after B26b's 0.13.28). Not breaking: only
    output and one optional patch field are added; no operation, `ErrorCode`, WS or golden change; migration 0021.
    **Mini-app:** `Me` gains two required objects, your own only: `stats {dropsJoined, wins, monthWins}`
    (`dropsJoined` counts each drop joined, a refunded one included, a left one not; `wins` the prizes won, a
    forfeited one included, as `GET /winners`; `monthWins` those whose drop closed in this Addis calendar month,
    UTC+3, on the server's clock: 0 again at Addis midnight on the 1st) and `onboarding {dropJoined,
    checklistHidden}` (Home's 2-step "Get started": `stats.dropsJoined > 0`; `preferences.homeChecklistHidden`).
    `Preferences.homeChecklistHidden` (required, false for a new account) and `PreferencesPatch.homeChecklistHidden`:
    `PATCH /me/preferences {homeChecklistHidden: true}` closes the checklist, false shows it again; **it needs the
    current consent** (not an opt-out: 403 `CONSENT_REQUIRED` without it, nothing changed). A replay of a patch
    first sent before 0.13.29 returns its stored 200 without the field: treat it as false, or read `GET /me`.
    **`smsReminders`:** sign-up's switch still decides for a phone account; an account made otherwise (the telebirr
    login, phase 2; in dev/test the mock's and `make seed`'s accounts) starts with it on; existing accounts keep
    theirs (no backfill). It covers the T−15 reminder and the result and cancel notices that aren't about money or
    a win (a lost drop, no winner, postponed or cancelled with nothing to refund), as since 0.11.0; money and win
    notices go by SMS whatever it says; new-drop alerts follow `newDropAlerts`. **Copy ask:** the A4 sign-up switch
    and Settings' switch say what it covers ("SMS notices: reminders, results, schedule changes" or similar), not
    "reminders" only (B22e security-privacy MINOR-1). **Types and mocks:** `Me.stats`, `Me.onboarding` required;
    `homeChecklistHidden: boolean` required on `Preferences`, optional on `PreferencesPatch`; every mock, fixture
    and sample `Me` needs `stats` and `onboarding`, every `Preferences` `homeChecklistHidden`. Marks table: the five
    B22e rows go. **Retires** (once the server answers 0.13.29): the mocks for the three fields and a local-only
    "checklist closed" flag. Admin: none. Requests answered: none (O14, O42, declared in 0.13.0). **Deploy:**
    migrate first, between drops, then the API; until every API runs 0.13.29, `/me` can come without the new fields
    and a patch carrying `homeChecklistHidden` sent to an older process is 422 `VALIDATION`: keep the local
    fallback until then. Told by /pm, ⟨date told⟩ — B22e report §1, CHANGELOG 0.13.29 — before the Me tab's
    stats, Home's checklist or Settings read the server (assumed)
  ```
- **§3, two new rows** (after the B26b perf row):
  ```
  - [ ] **B22e** (merged `<merge>`): `make gate` owed at the owner's word (30 Nov 2026).
    - **Selection:** `make gate DRY=1` on `9ed18eb`'s tree (29 changed paths): 169 of 174 slow files, 2,814 of
      2,831 slow tests. Wide because `app/modules/users/router.py` reaches every rig that calls `/v1/me`, and 0021
      names `drops`, `registrations` and `users`. Perf path: `migrations/versions/0021_me_stats.py` (the row below).
      Not re-printed after `2c7b88a`.
    - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>`
      (which also covers the rows from B21d's to B26b's and B27c's).
    - **Ran instead:** see B22e's §1 row.
    - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22e report §3, §5 — before
      the demo (assumed, as B26b's)
  - [ ] **B22e** (merged `<merge>`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026): 0021 is a
    migration on `registrations`, a bid-transaction table (B13d: every perf test, 19). It must show:
    - `test_bid_perf` (`test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported`): the bid's p95
      transaction time and drop-row hold in line with main; its UPDATEs of `bids_used` / `spent_santim` stay HOT
      (neither indexed column changes; ideally the HOT share of `registrations` updates recorded);
    - `test_engine_close_latency`: unchanged (`awards` has no new index);
    - `test_join_wallet_wait`: the drop-hold bound still met;
    - `test_bid_p99_under_a_join_burst`'s `join_ms` on each side (300 paid joins of 1,000 santim, written to
      `build/bid_join_burst.json` and gathered into `build/perf.json`; outcomes asserted, no time bound; its bid
      guard failed on 28 Nov, §4 No task yet): the nearest number to a paid join's cost (concurrency MINOR-2);
    - the rest in line with main. The perf tables are small and cached, so the join's extra index entries will
      look smaller than at launch size.
    - **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main after `<merge>` measures B22e too, and a
      neutral result closes this row. Otherwise `make perf AB=3b4d352` (`<merge>^1`, B22e alone). AC power,
      `make dev` stopped, alone, after the gate — B22e report §5 — before the demo (assumed, as B26b's)
  ```
- **§3, an optional third row** (the lead's addition; it follows B21f's 0020 row and B26a's 0016 row, after the
  B21f row):
  ```
  - [ ] **B22e, at its first staging deploy:** 0021 refuses (55006) while a drop is LIVE or PAUSED or a SCHEDULED
    one starts within 5 minutes, both ways. Apply it between drops, then the API (it reads the new column). To
    undo: roll the code back first, then 0021, between drops; a downgrade that failed after dropping the index is
    finished, or the index built by hand (0021's docstring). Watch the build in `pg_stat_progress_create_index`;
    an INVALID index from a cancelled build is rebuilt by re-running the upgrade. Into `docs/runbooks/` with the
    owner's runbook review (B12 criterion 3) — CHANGELOG 0.13.29's deploy order, concurrency-clock MINOR-1, NIT 4
    — before B22e reaches staging
  ```
- **§3 pointer fixes:**
  - B22b row: "(plan D8; the index is §4 B22e)" → "(plan D8; the index: B22e's 0021, `<merge>`)".
  - B22d row: "(no index: §4 B22e)" → "(no index: weighed in B22e, not built, §4 No task yet)".
- **§4: replace `### B22e` in place with `### B22g`** (after `### B21j`, before `### B23b`). The index row goes
  (B22e did it); the awards row moves to No task yet (below); the two remaining rows move here:
  ```
  ### B22g

  - [ ] `registrations/service.py` `my_state` and `member_state` still write the gross formula inline
    (`entry + spent_santim`); use `core.fees.gross_spend` (My drops, `DropResult` and `Winner` use it) — B22b
    ledger-money NIT 4 (in part), report §4; moved from "### B22d" at B22d's split and from "### B22e" at B22e's
    (plan P1) — B22g scope 2
  - [ ] `POST /me/consent`'s and `POST /auth/signup`'s `isAdult` are `Literal[True]` (`app/modules/users/schemas.py`,
    `app/modules/auth/schemas.py`), which takes `1` and `1.0` where the contract says a wrong JSON type is 422. Move
    B20b's `AckTrue` (`app/modules/registrations/schemas.py`) to `app/shared/schemas.py` and use it in all three
    and in place of B22a's `_StrictTrue` (`app/modules/notifications/schemas.py`, the read body's `all`), with a
    test per route for `1`, `1.0` and `"true"`; review: contract-keeper, security-privacy (the 18+ tick) — B20b's
    tests (pre-existing), report §7; moved from "### B22b", "### B22d" and "### B22e" at their splits — B22g
    scope 1
  ```
- **§4 `### B12c`, a new row** (optional; B12c already holds the invariant rows):
  ```
  - [ ] Optional: an invariant (or start-up check) that `registrations_user_drop_idx` exists and is valid and ready
    at head (`pg_index.indisvalid`, `indisready`). 0021 only moves the version once the index is valid, but a later
    failed `REINDEX CONCURRENTLY` or a hand repair can leave an INVALID index that Postgres never reads, so
    `GET /me` and `GET /me/drops` silently fall back to the scans 0021 removed — B22e concurrency-clock review
    (left, report §4) — B12c, with its invariants
  ```
- **§4 `### No task yet`, four new rows:**
  ```
  - [ ] `awards` has no index by `winner_user_id`: `pendingClaim` (`claims.interface.pending_claim`, B22d) and Me's
    `stats.wins` / `monthWins` (`app/modules/users/me_stats.py`, B22e) scan it by winner on every `GET /me`.
    Weighed in B22e and not built (plan P5): about 100 rows at launch (assumed), one or two pages; the EXPLAIN read
    67 and 742 rows by sequential scan (`docs/tasks/B22e/explain.md`); an index puts the engine's close (a perf
    path) into a migration for no measurable gain. Build `awards (winner_user_id, closed_at)` when `awards` nears
    about 10,000 rows (`make perf AB=main`, `test_engine_close_latency`) — B22d plan D3, B22e plan P5, report §6 —
    trigger: about 10,000 awards (count them before the pilot and before launch, assumed check points)
  - [ ] No perf test bounds a join's own time. 0021 adds one index entry to a free join and two to a paid one (its
    INSERT, then the non-HOT fee-link UPDATE of `entry_ledger_entry_id`): reasoned, not measured. The nearest number
    is `test_bid_p99_under_a_join_burst`'s `join_ms` (300 paid joins in 1 s; outcomes asserted, no time bound; its
    bid guard fails, the row above). Add a paid-join burst timing with its own bound (join p95, the drop-row hold),
    on a `registrations` table near launch size if it seeds cheaply, and A/B it — B22e concurrency-clock MINOR-2,
    report §5 — with the join-burst row above (same file, `tests/concurrency/test_bid_perf.py`) or B12c, before
    launch (assumed)
  - [ ] `smsReminders` governs more than the reminder: a lost drop, a drop without a winner and a refund-free
    postpone or cancel also go by SMS only with it on (`core.notices.channels`, B10/B22c; written into the contract
    in 0.13.29). 0021's default `true` turns them on for every telebirr-made account (phase 2; none in production;
    sign-up sets the switch itself). The owner decides one switch or two (reminders vs result and cancel notices),
    and the consent copy for it — B22e security-privacy MINOR-3 (an FYI to the owner, report §6), doc conflict 2 —
    a precondition of the phase-2 telebirr login task (no ID yet), the owner's call at its plan gate
  - [ ] `docs/tdd.md:394` still says `locale … DEFAULT 'am'`; `0014_phone_login.py` set `'en'` (O8). A one-word doc
    fix in the block B22e updated — B22e report §6 — the next task that edits `docs/tdd.md`'s `users` block (docs
    only: any session)
  ```
- **Optional:** in the No task yet rename row (B16e N4), "(B22e's `registrations (user_id, drop_id)` index serves
  that read)" → "(0021's `registrations_user_drop_idx`, B22e `<merge>`, serves that read)".

**README.md "## Next up"** (the whole section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 30 Nov 2026, main `<merge>` (contract 0.13.29, migration head 0021; next 0022). M1 left: B16b (the sender
ID). M2: B26c (V14). M3: B22g, B23b, B23c, B25 (V14). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B22g](B22g/spec.md) — `AckTrue` on the four `true` fields (consent, sign-up, join, read-all) and
  `gross_spend` in `my_state` / `member_state` (S, ~45 min + gates, assumed). B22e's remainder, in its slot of the
  owner's order; it and B23b both change `app/modules/registrations` (a perf path), so it goes first.
- **Then (the owner's order, 30 Nov 2026: features and integration first, perf and hardening later):**
  [B23b](B23b/spec.md) — bid receipts; [B23c](B23c/spec.md) (022 asked at its plan); [B25](B25/spec.md) (its
  admin-create change after B26c's). One at a time: each bumps the contract. [B21j](B21j/spec.md) later, with perf.
- **Not to pick yet:** [B26c](B26c/spec.md) — the board lists it ready, but it is timed with drop-frontend's V14
  admin console (on hold): start it when V14 is scheduled.
- **Alongside, own session:** none. B22g and B23b share `app/modules/registrations`; every ready feature bumps the
  contract; B16b waits on the sender ID; B12a–c are hardening (later, the owner's order).
- **Your asks:** one quiet slot, deferred (30 Nov 2026): `make gate DIFF=c6e974d..<merge>`, then `make perf
  AB=788b43c` (now also B22e's, with the joins' `join_ms`); B21j's D1 or its top-up held; verify's wrong-try
  recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env` (add `ADMIN_JWT_PUBLIC_KEY_PATH` from `.env.example`).
  FYI, nothing to decide now: `smsReminders`' wider scope (§4, before the telebirr login).
- **Owed before launch:** §3 — demo: gates B21d…B22e and B27c, perf B20b…B20d, B26b and B22e, full verify, rule
  2/11, PRD, B27b's `make dev`, B27c's wss room; staging: deploys, 0017, 0020, 0021, break count; paid production:
  B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.29 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.29 told, the last three 30 Nov 2026); F12e's wss room on the `DEV_TLS=1` stack → drop-frontend;
  V5 → B21's deploy; V14 → B26c, B25's admin create; sender ID → B16b; 022 → B23c.
```
"0.13.29 told 30 Nov 2026" assumes /pm tells drop-frontend on the merge day. Without the optional staging row, drop
"0021" from "Owed". Optional, the owner's edit only: the Parked section's B22 line → "…, B22f (merged a9e0d75), B22e
(merged `<merge>`) and B22g".

**Where B22g goes:** first, then B23b. The owner's order put B22e first and B22g is its split-out remainder; it is S,
with no contract bump (unless a description changes) and no migration; it can't run beside B23b (both change
`app/modules/registrations`, a perf path: `my_state` and `registrations/schemas.py`), and first means B23b's owed perf
A/B sits on a pure rename. B23b then B22g also works, at the cost of a small rebase on `my_state`.

**Follow-up specs:** none beyond B22g's (written by this task).

**Note for /pm (the dev database):**
- After the merge, apply 0021 to the dev database between drops: `make dev` migrates to head first (B27b), so
  restarting it runs 0021.
- 0021 refuses (55006) while a drop is LIVE or PAUSED, or a SCHEDULED one starts within 5 minutes, and a refusal
  stops `make dev` from starting. So before the restart, `make seed-drop`'s LIVE drop must have closed (or been
  cancelled), and its SCHEDULED twin must have run and closed, or still be more than 5 minutes out.
- Tell drop-frontend's PM before the restart if their smoke is on the stack.
- The build is `CONCURRENTLY` and takes about 1 s at a million rows (report §3): instant on dev.

**The lead's drift notes:** B22e's spec title still names `AckTrue` (moved to B22g; cosmetic, a close never edits
the task's own spec). "No perf test times a join" is half true: `test_bid_p99_under_a_join_burst` records `join_ms`
for 300 paid joins but bounds none, so the §3 perf row asks for it to be quoted.

## Next up

**B22g** (S, ~45 min + gates): `AckTrue` on the four `true` fields and `gross_spend` in `my_state` / `member_state`;
then B23b, B23c, B25 (the owner's order, 30 Nov 2026). B26c waits for V14.
