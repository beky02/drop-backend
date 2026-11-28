# B20b report — the entry-fee tick, acknowledged once per account

Branch `task/B20b` from main `d1e74db` (contract 0.13.17 → **0.13.18**; migration head 0017 → **0018**), in its own
worktree alongside B21d part A. Plan: `docs/tasks/B20b/plan.md` (auto-approved; every plan-gate answer the
recommended one, under **the owner's standing approval (27 Nov 2026)**). Spec: `docs/tasks/B20b/spec.md` (line 15
now says migration 0018). Scope brief: the project-lead (`scope B20b`): ready, M, no split.

## 1. What changed
- **Migration 0018** (`migrations/versions/0018_entry_fee_ack.py`): `users.entry_fee_ack_at timestamptz NULL`
  (catalogue only), and `guard_entry_fee_ack()` / trigger `users_entry_fee_ack_guard`: once set, the time never
  changes and never goes back to NULL (a `WHEN` keeps every other `users` update off plpgsql). Hardened as every
  guard (the migrator's, a fixed `search_path`, no EXECUTE for PUBLIC). `lock_timeout` 2 s, `users` alone (closes
  BACKLOG's B16d NIT 8 row). No backfill (D4). Downgrade drops all three.
- **The join** (`app/modules/registrations/{router,schemas,service}.py`):
  - the optional body `JoinIn {acknowledgeNonRefundable: Literal[True]}` (exact, strict); an empty body is no body,
    a JSON `null` is refused like `{}`; **not hashed** for the Idempotency-Key (D1);
  - the account's tick read unlocked before the drop lock (`users.interface.entry_fee_acknowledged`: a set tick
    never changes). Not ticked and no body: sure to fail, so answered there, without the drop lock (ledger-money
    MINOR): `assert_can_play` at the peek's clock (EXCLUDED, ON_BREAK first), then 409 `ENTRY_FEE_ACK_REQUIRED`,
    **a free entry's too** (D2);
  - not ticked with the body: after the INSERT, `users.interface.acknowledge_entry_fee(…, registered_at)` (one
    statement: the user's row `FOR NO KEY UPDATE NOWAIT`, then the UPDATE `WHERE entry_fee_ack_at IS NULL`), so the
    tick equals the registration's `registered_at` and rolls back with any later refusal (D3). A held row (the
    user's login, consent, preferences, support's revoke, a rename) is a busy try: rolled back, retried twice
    (B20a's loop, each retry a hit of the join limit), then 503 + `Retry-After` (D8), before the start too.
  - Order as built: replay, ALREADY_JOINED, FLAG_OFF, JOIN_CLOSED, EXCLUDED, ON_BREAK, ENTRY_FEE_ACK_REQUIRED,
    INSUFFICIENT_FUNDS, LIMIT_REACHED_*. ALREADY_JOINED and replays record nothing (D6).
- **Users** (`app/modules/users/{repo,service,interface,schemas,router}.py`): the read, the write
  (`AckRowBusyError`), `Profile.entry_fee_acknowledged`, `Me.entryFeeAcknowledged`. `app/shared/errors.py`:
  `ErrorCode.ENTRY_FEE_ACK_REQUIRED`.
- **The seed** (`tools/seed.py`, also `make seed-drop`): a seeded registration ticks its account at its own
  `registered_at` (D5).
- **Contract 0.13.18** (`contracts/openapi.yaml`, CHANGELOG with Frontend notes): the three B20b marks removed,
  `Me.entryFeeAcknowledged` required, the join's text (the tick, free entries, only a registering join records it,
  the exact body, a busy account row's 503 before the start), the root's new Idempotency-Key exception (the join's
  body) and optional-body wording. Deploy order (contract-keeper M2): a 0.13.17 API ignores the body, so the
  synced mini-app may ship first; between the API's deploy and drop-frontend's sync, un-ticked accounts can't join.
- **Tests' helpers** tick their accounts by default (`ApiRig.consented_session(acknowledged=True)`,
  `make_bidders(acknowledged=True)`), so the existing joins keep their meaning; `snapshot_counts["users"]` now
  shows a stray tick; `test_b09j_bodies.py`'s empty-body walk skips the operations with an optional body
  (`OPTIONAL_BODY`, checked against the generated schema).
- **Docs**: ADR-003's amendment (the tick), ADR-019 "As built (B20b)", TDD §5.5 (the tick's two steps), PRD's
  Joining row (one sentence, **the owner's wording to approve**), the users and registrations READMEs, the support
  revoke's and `lock_account`'s comments.

## 2. Criteria ↔ evidence
The spec had no criteria; plan §3 wrote them.
| # | Criterion | Evidence |
|---|---|---|
| 1 | 0018 up, down, up | `tests/integration/test_b20b_migration.py::test_upgrade_adds_the_column_and_downgrade_removes_it` (the column's type and nullability, the trigger enabled, no backfill, the guard for the migrator too, all gone on downgrade, up again un-ticked) |
| 2 | The guard; hardened | `test_b20b_migration.py::test_a_tick_is_set_once`, `::test_a_tick_never_changes[later,earlier]`, `::test_a_tick_never_goes_back_to_null`, `::test_other_user_updates_pass_the_guard`, `::test_the_guard_is_hardened` |
| 3 | Un-ticked without the body → 409, nothing written, free too, without the drop lock | `tests/integration/test_join_tick.py::test_an_unticked_join_is_refused[scheduled,live × paid,free]`, `::test_an_unticked_join_never_queues_on_a_held_drop`, `::test_an_empty_body_is_no_body`; `tests/contract/test_b05_responses_match_contract.py` (the 409 against the contract) |
| 4 | With the body → 201, the tick = `registered_at`, Me true, the next join needs no body; a second tick changes nothing | `test_join_tick.py::test_the_tick_is_recorded_with_the_join[scheduled,live]` (and the invariants clean), `::test_a_second_tick_changes_nothing`, `::test_the_tick_write_keeps_a_tick_already_there`, `::test_a_join_that_read_a_stale_no_keeps_the_tick` |
| 5 | The order | `::test_earlier_codes_beat_the_tick[FLAG_OFF,JOIN_CLOSED,EXCLUDED,ON_BREAK]` (with and without the body), `::test_the_tick_beats_insufficient_funds`, `::test_the_tick_beats_a_limit`, `::test_already_joined_answers_before_the_tick` |
| 6 | A refused ticked join stores no tick; its retry → 201 | `::test_the_tick_beats_insufficient_funds` (INSUFFICIENT_FUNDS with the body, no tick; funded, the same key → 201 ticked), `::test_the_tick_beats_a_limit` |
| 7 | D1: a replay ignores the body | `::test_a_replay_ignores_the_body` (the same 201 with and without, nothing written) |
| 8 | D10: the exact body | `::test_the_body_is_exact[10 cases]`, `::test_malformed_json_is_refused_before_the_session`, `::test_an_empty_body_is_no_body`; `test_b05_responses_match_contract.py::test_join_body_matches_contract` (the contract's schema decides, 12 bodies); `tests/contract/test_b09j_bodies.py::test_optional_bodies_are_known` |
| 9 | D8: a busy row → retried, 503, nothing written; freed → 201; never a wait | `::test_a_busy_user_row_is_retried_then_503[scheduled,live]` (and a ticked account joins meanwhile), `::test_a_busy_tick_lets_the_drop_go_before_each_retry[scheduled,live]` (the drop free before both retries), `::test_the_tick_write_never_waits_for_a_held_row` (NOWAIT's own error under a minute's lock_timeout), `::test_the_tick_write_passes_a_key_share`, `::test_two_first_joins_at_once_tick_once` (D7) |
| 10 | `Me.entryFeeAcknowledged` | `::test_the_tick_is_recorded_with_the_join`, `::test_me_shows_the_tick_for_a_telebirr_account`, `test_b05_responses_match_contract.py` (`GET /me` against the contract after the tick) |
| 11 | Contract 0.13.18, no B20b mark, no drift | `tests/contract/test_b17_v2_contract.py` C20 `_here`, `::test_no_b20b_mark_left`; `make openapi`: "contract drift: OK", no B20b in the marks per task |
| 12 | The seed ticks at the registration's time; the dev data passes the invariants | `tests/integration/test_b27b_dev_data.py` (existing) |

## 3. Runs
At the owner's word (27 Nov 2026): `make check`, the migration's up/down test and the new and changed test files;
`make gate` and `make perf AB=main` owed (§5). No test ran during the owner's owed-run block (B21a's `make verify`
and `make perf`, ~21:04–22:10, at /pm's and B21a's word); slow runs then one at a time with B21d (it ran first),
each with `-o faulthandler_timeout=600`, output to a file. The machine was **on battery** (63 %) with drop-frontend's
`pnpm verify` running alongside batch 2: no timing was judged from these runs.
- **`make check`** (`0bef157`, before the reviews): 3,845 passed, 1 skipped, 5 xfailed. After the review fixes it
  caught one thing: `test_b13_gate.py::test_timing_outside_perf_is_listed` (the NOWAIT test's minute-long
  `lock_timeout`, listed as `data` in `9c1a542`). On the merged branch (`a3323c8` + main `788b43c` = `1aa1c80`):
  **3,864 passed**, 1 skipped, 5 xfailed; ruff, mypy, import-linter (6 kept) clean.
- **Slow, batch 1** on `b5a7aec` (the new and changed files: `test_b20b_migration.py`, `test_join_tick.py`,
  `test_b05_responses_match_contract.py`, `test_b09j_bodies.py`, `test_b04_responses_match_contract.py`): 93 tests,
  **2 failed**, both a real bug: `Literal[True]` took `1` and `1.0` (`test_the_body_is_exact[one]`,
  `test_join_body_matches_contract`) → fixed in `a3323c8` (a strict boolean that must be true). Again on `1aa1c80`:
  **93 passed** in 87 s.
- **Slow, batch 2** on `1aa1c80` (the files the change reaches: `test_join_api.py`, `test_join_live.py`,
  `test_join_live_races.py`, `test_join_concurrency.py`, `test_join_wallet_wait.py`, `test_b27b_dev_data.py`,
  `test_b23d_migration.py`, `test_migrations.py`, `test_no_pii_in_logs.py`, `test_consent_gate.py`,
  `test_admin_sessions_revoke.py`, `test_b06_responses_match_contract.py`, `test_gateway_live.py`; not `perf`): 201
  tests in 309 s, **199 passed, 2 failed**: `test_migrations.py`'s column list lacked `entry_fee_ack_at` → fixed in
  `a3d021d`; `test_migrations.py` again: **9 passed**.
- **`make openapi`**: "contract drift: OK"; the marks per task have no B20b row. **`python -m tools.timing_scan`**:
  nothing unlisted.
- **`make gate DRY=1`** (`a3d021d`, what the owed gate selects): 32 changed paths; slow tests **154 of 160 files,
  2,543 of 2,564 tests** (0018 touches `users`: every module naming it); perf paths `registrations/{router,schemas,
  service}.py` and 0018 ("touches users, of the bid transaction: every perf test"): **19 perf tests**.

## 4. Reviews
The plan's panel, read-only, no test runs (a full `make verify` held the machine): ledger-money and contract-keeper
on `0bef157`, concurrency-clock on `0bef157` (read with `cd16ff5`). **No BLOCKER or MAJOR open.**
- **ledger-money** — 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT; the order, nothing stored on a refusal, the unchanged
  spend, idempotency with the body unhashed, the invariants and rules 1–5 checked clean. Fixed in `cd16ff5`.
  - MINOR: an un-ticked join without the body, sure to fail, took a live drop `FOR UPDATE` first → **fixed**:
    answered before the drop lock (`test_an_unticked_join_never_queues_on_a_held_drop`).
  - NITs: 0018's guard without `REVOKE EXECUTE … FROM PUBLIC` → **fixed** (`test_the_guard_is_hardened`);
    `snapshot_counts` blind to a tick → **fixed**; the seed's tick not the registration's time → **fixed**; the plan's
    test names → **fixed**.
- **contract-keeper** — 0 BLOCKER, 2 MAJOR, 2 MINOR, 6 NIT; the statuses, schema, ErrorCode, version, WS (none),
  drift, the order, the body handling, the replay and the client's fit checked clean; nothing breaking beyond
  0.13.0's approved items. Fixed in `63c3327`.
  - M1 `test_b09j_bodies.py::test_field_errors_after_the_session[empty]` would fail on the join (an empty body is
    no body there) → **fixed** (`OPTIONAL_BODY`, `test_optional_bodies_are_known`).
  - M2 the CHANGELOG's deploy order was backwards (a 0.13.17 API ignores the body) → **fixed** (and plan §9).
  - m1 the breaking item unnamed, the pre-0.13.18 accounts under "Server" → **fixed**; m2 the 503 text missed the busy
    account row before the start → **fixed**.
  - NITs: the mark's label (`… body`), "any refused join records nothing", the root's optional-body wording, a
    contract-driven body test (`test_join_body_matches_contract`), the mock's two differences in the Frontend
    notes, the plan's lock order → all **fixed**.
- **concurrency-clock** — 0 BLOCKER, 0 MAJOR, 2 MINOR, 7 NIT; no deadlock or unbounded wait in either mode, the
  NOWAIT CTE under READ COMMITTED, the unlocked read, the clock, 0018's locks and B13a (nothing to mark) checked
  clean. Fixed in `b5a7aec` unless said.
  - MINOR 1 no test pinned NOWAIT, the KEY SHARE pass, the kept tick, or the drop let go before each retry →
    **fixed** (four tests, §2 rows 4 and 9).
  - MINOR 2 = ledger-money's REVOKE NIT → fixed in `cd16ff5`.
  - NITs: 1 the plan's lock order → fixed (`63c3327`); 2 stale comments (the revoke, `lock_account`, the users README)
    → **fixed**; 3 the tick is the first commit's time, not the earliest join's → **fixed** (said in the users README
    and ADR-019); 4 the 409 under the drop lock = ledger-money's MINOR → fixed; 5 the seed's time → fixed; 6 BACKLOG's
    NIT 8 row → closed in §6; 7 the limit test's month boundary → **fixed** (both months' counters).
  - Pre-existing, not B20b: a ticked live join's `store()` can wait up to 2 s under the drop lock if the client
    reuses the join's Idempotency-Key on a concurrent `/me/consent` or `/me/preferences` (they write the key
    under `lock_user`, not `lock_key`, then wait for the audit lock) → **left**, §6's new row.

## 5. Gates not run, owed
- **`make perf AB=main`** (required: `app/modules/registrations` is a bid-path perf path, and 0018 is on `users`, a
  bid-transaction table, B13d): **owed** (the owner, 27 Nov 2026; /pm, 28 Nov 2026: perf stays owed while `make dev`
  serves drop-frontend). The base is main before B20b's merge; the 19 perf tests above. Expected: for a ticked
  account (every perf test's: `make_bidders` ticks by default) a join gains **one unlocked primary-key read of
  `users` before the drop lock** and nothing under it; the tick's write runs once per account. An un-ticked join
  without the body now answers before the drop lock (fewer holders than before B20b, when it would have joined).
  **`test_bid_perf.py::test_bid_p99_under_a_join_burst`** (/pm's question; it failed its guard on main's first
  run, 2,636 ms p99 against 1,000 ms, BACKLOG §4): its 300 joiners are ticked, so B20b adds that one read per join
  outside the drop lock and doesn't change what the burst holds the drop for; not measured here.
- **`make gate`**: owed with the others (§3's selection; this branch alone after the merge: `make gate
  DIFF=<main before the merge>..<the merge>`). The rest of the 154 slow files weren't run here: the helpers' default
  tick keeps their joins' meaning, but only `make gate` shows it for all of them.
- **`make verify`**: not run (the owner's word).

## 6. Board changes for the merge
For /pm, from the project-lead's read-only close (28 Nov 2026). This branch edits neither `docs/tasks/README.md` nor
`BACKLOG.md` (both as on main `86a8c57`, B21d's close applied). `<B20b merge>` is the merge commit. B21g is in
flight in its own worktree (`task/B21g`, nothing committed yet) and brings its own §6; whichever merges second
applies its edits on top.

**Merge message:** `Merge task/B20b: the entry-fee tick, acknowledged once per account (migration 0018,
users.entry_fee_ack_at; contract 0.13.18: an un-ticked first join is 409 ENTRY_FEE_ACK_REQUIRED, free entries too);
make gate and make perf AB=main owed at the owner's word`

**BACKLOG §1, append after the B21d row:**
- [ ] **B20b** — reviews on `0bef157` (concurrency-clock read with `cd16ff5`): ledger-money 0 BLOCKER, 0 MAJOR, 1
  MINOR, 4 NIT; contract-keeper 0, 2 MAJOR, 2 MINOR, 6 NIT; concurrency-clock 0, 0, 2 MINOR, 7 NIT;
  security-privacy not run (one boolean, never logged: plan §7). Fixes `cd16ff5` (ledger-money's, concurrency
  MINOR 2), `63c3327` (contract-keeper's, concurrency NIT 1), `b5a7aec` (concurrency-clock's): every finding fixed,
  concurrency NIT 6 being the NIT 8 row closed below. Ledger-money's MINOR changed behaviour: an un-ticked join
  without the body is answered before the drop lock, never queued behind a held drop. No reviewer re-read the
  fixes. The tests then found `Literal[True]` taking `1` and `1.0` (`a3323c8`: a strict boolean that must be
  true), the NOWAIT test's `lock_timeout` unlisted (`9c1a542`, B13a) and `test_migrations.py`'s column list
  (`a3d021d`). On `1aa1c80` (main `788b43c` merged in): `make check` 3,864 passed; the five new and changed slow
  files 93 passed; 13 more slow files 199 of 201, both failures `test_migrations.py`'s list (9 passed on
  `a3d021d`); `make openapi` drift OK, `timing_scan` clean; merged `<B20b merge>`; `make gate` and perf owed (§3).
  No BLOCKER or MAJOR open. Left: a key reused on `/me/consent` or `/me/preferences` during a live join
  (pre-existing, §4 B21c); `isAdult`'s `Literal[True]` (pre-existing, §4 B22)

**BACKLOG §2, append after the 0.13.17 row:**
- [ ] drop-frontend syncs contract 0.13.18 (B20b, merged `<B20b merge>`, after B21b's 0.13.17): the generated marks
  table loses the three B20b rows (`POST /drops/{dropId}/registrations body`, `ErrorCode.ENTRY_FEE_ACK_REQUIRED`,
  `Me.entryFeeAcknowledged`), so live mode sends `{acknowledgeNonRefundable: true}` (`sendsAck`). Until then a
  0.13.18 server answers every un-ticked account's join 409 `ENTRY_FEE_ACK_REQUIRED`, free entries too, and the
  tick can't be sent: every account from before it and every new sign-up (only the accounts `make seed` / `make
  seed-drop` registered are ticked), against `make dev` from the merge on. `Me.entryFeeAcknowledged` is required.
  The body is exact (`{}`, `false`, `null`, another field → 422 after the session, before a 404) and not part of
  the Idempotency-Key's request; a busy account row is a 503 + `Retry-After` before the start too. Its mock
  differs twice: its replay fingerprints the body, and it answers 404 before the body's 422 (the server does
  neither). Deploy: 0018, then the API; the synced mini-app may ship first (a 0.13.17 API ignores the body). No
  contract request answered. Told by /pm, <date> — B20b report §7, CHANGELOG 0.13.18 — before its next
  real-backend smoke against `make dev` (an un-ticked account can't join until then)

**BACKLOG §3, append after the B21d row:**
- [ ] B20b (merged `<B20b merge>`): `make gate` owed at the owner's word (27 Nov 2026; /pm, 28 Nov 2026). `make
  gate DRY=1` on `a3d021d`: 32 changed paths, 154 of 160 slow files, 2,543 of 2,564 slow tests (0018 on `users`,
  B13d: every module naming it), 19 perf tests (the perf row below). One run covers B21d's row too: `make gate
  DIFF=c6e974d..<B20b merge>` (main before B21d's merge to B20b's), ~30+ min, AC power, `make dev` stopped, alone;
  B20b alone: `make gate DIFF=<B20b merge>^1..<B20b merge>`. The helpers tick their accounts by default
  (`consented_session`, `make_bidders`), so the other slow files should keep their joins' meaning; only this run
  shows it. Ran instead: `make check` 3,864 passed on `1aa1c80`; 93 + 201 slow tests (the three failures fixed in
  `a3323c8` and `a3d021d`) — B20b report §3, §5 — before the demo at the latest (assumed, as B21d's; the report
  names no point)

**BACKLOG §3, append after the B21b perf row (`AB=bef68ca`):**
- [ ] B20b: `make perf AB=<B20b merge>^1` (main before its merge: `app/modules/registrations` is a bid-path perf
  path, and 0018 is on `users`, a bid-transaction table, B13d: every perf test), owed at the owner's word (27 Nov
  2026; /pm, 28 Nov 2026: while `make dev` serves drop-frontend). The 19 perf tests, ~15–20 min, AC power, `make
  dev` stopped, after the gate row above and never beside B21g's or B21c's runs. Quote
  `test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported`, `test_join_wallet_wait.py` and
  `test_bid_p99_under_a_join_burst` (p99 2,636 ms against its 1,000 ms on its first run: §4 No task yet).
  Expected: a ticked join (every perf test's) adds one unlocked primary-key read of `users` before the drop lock
  and nothing under it; the tick's write runs once per account; not measured — B20b report §5 — before the demo
  (assumed, as B20a's)

**BACKLOG §3, edits:**
- The B13d D2 row: after "B26a's 0016 (`drops`): every perf test, owed (the B26a perf row)" add "; B20b's 0018
  (`users`): every perf test, owed (the B20b perf row)".
- The CLAUDE.md wording row: after "(rule 5's replay exception: approved and applied by B16, `5e2e396`)" add ".
  B20b's two, the owner's: the PRD's Joining row sentence as proposed ("The first join asks once that entry fees
  aren't refunded"; the tick's own copy is drop-frontend's, O26–O30), and optionally rule 3's "the user's row only
  NOWAIT under the drop (B20a, B20b)" — B20b report §7, plan §8 conflict 2 — before the demo (assumed)".

No load or chaos row.

**BACKLOG §4:**
- `### B20b`: delete the heading and its row (0018 on head 0017: done; the spec's line 15 fixed on this branch).
- `### No task yet`: delete the row "0014 runs `LOCK TABLE auth_sessions, users IN ACCESS EXCLUSIVE MODE` …"
  (B16d concurrency-clock NIT 8): closed by 0018, which locks `users` alone and says why in its docstring.
- `### No task yet`, the join-burst row: "— before the pilot; after B20b's merge (both change
  `app/modules/registrations/service.py`'s join), the owner's option first" → "— before the pilot, the owner's
  option first (B20b, merged `<B20b merge>`, changed the same join: a ticked join reads `users` once before the drop
  lock; B20b's perf row, §3, measures the burst on top of it)".
- `### B21c`, append:
  - [ ] A ticked live join's `store()` (its Idempotency-Key row, under the drop lock) can wait up to the 2 s
    `lock_timeout` when the client reuses the join's key on a concurrent `POST /me/consent` or `/me/preferences`:
    those write the key under `lock_user` (`app/modules/users/router.py:78`, `:108`), not `lock_key`
    (`app/shared/idempotency.py:98`), then wait for the audit lock, so the drop's bids queue behind the join. Take
    `lock_key` first there, as the join does before any row lock (`registrations/service.py:211`) — B20b
    concurrency-clock (pre-existing since B20a's live join, left), report §4 — part 2 (020, B21e: the
    in-progress rule for a repeated key on every keyed route)
- Add `### B22` after `### B21f`:
  - [ ] `POST /me/consent`'s and `POST /auth/signup`'s `isAdult` are `Literal[True]` (`app/modules/users/schemas.py:20`,
    `app/modules/auth/schemas.py:69`), which takes `1` and `1.0` (they equal True in Python) where the contract says a
    wrong JSON type is 422. Move B20b's `AckTrue` (`app/modules/registrations/schemas.py:23`: a `StrictBool` that must
    be true, schema `const: true`) to `app/shared/schemas.py` and use it in all three, with a test per route for `1`,
    `1.0` and `"true"`; review: contract-keeper, security-privacy (the 18+ tick) — B20b's tests (pre-existing, left),
    report §7 — B22 (it changes `users/schemas.py` for Me), or the next task that changes either schema

**README "## Next up", the whole section replaced:**

    ## Next up

    Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
    order, add a line under "Owner's notes" and the agent follows it.

    Updated 28 Nov 2026, main `<B20b merge>` (contract 0.13.18, migration head 0018; B21f takes 0019). M1 left:
    B16b (the sender ID). M2: B21c, B20c (B26b with V14). M3: B22 → B25; B23b, B23c.

    - **In flight:** B21g — the gateway's batched session checks, own worktree (`app/modules/live`, perf).
      [B20b](B20b/report.md) merged `<B20b merge>` (the entry-fee tick; 0018, 0.13.18; gate and perf owed).
    - **Next:** [B21c](B21c/spec.md) part 1 — the bid decision ceiling, `Config.bid`'s mark, the unused `bid_labels`
      (M, ~2 h + gates, perf). Blocks M2 (V5's "Still checking"); its slow tests and perf after B21g's.
    - **Then:** [B21f](B21f/spec.md) — one stored time floor, the cancel on it (0019, perf); [B20c](B20c/spec.md) —
      the safer-play guard, production only; [B22](B22/spec.md) — Me, My drops, the inbox (L: split at scope; 021).
    - **Alongside, own session:** none — B21g is the second session; B21f, B20c and B22 reach the bid or join path,
      a migration or the contract, and follow B21c's 0.13.19.
    - **Your asks:** restart `make dev` (0018); one quiet slot (`make dev` off): `make gate DIFF=c6e974d..<B20b merge>`,
      `make perf AB=<B20b merge>^1`; PRD's tick sentence; join-burst option; KYC (a)/(b); `.env` share URL; B27b's DB.
    - **Owed before launch:** §3 — demo: B21d/B20b's gate, B20b's perf, rule 11's and the PRD's wording, B21a/B20a's
      margins, B27/B27b's `make dev`; staging: deploys, 0017; pilot: B18's A/B, B21a's knee, previews, KYC; launch: B12.
    - **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.18 (0.13.18 first: un-ticked accounts can't join
      until it; 0.13.15 and 0.13.17 with V5); V5 → B21's deploy; V14 → B26b, B25; AfroMessage sender ID → B16b.

**The lead's NEXT:** B21c part 1 — the bid decision ceiling · M (~2 h + gates, perf: the bid path) · M2's critical
path (rule 4: blocks V5's "Still checking") and first in the order once B20b merged; its gates after B21g's.
**THEN:** B21f (0019, perf; ready since B20b), B20c (M2's production guard). **Alongside:** none (B21g holds the
second slot). B25 still waits for B22 (the board), not for B20b; B22 is L, split at its scope.

## 7. Deviations and follow-ups
- **The tick is asked for free entries too** (D2), as drop-frontend's client and mock already do.
- **The PRD's Joining sentence** is a proposal: the owner approves its wording (the tick's own copy is
  drop-frontend's, O26–O30).
- **CLAUDE.md rule 3** is unchanged (the owner's file): the user's row is only ever taken NOWAIT under the drop, so
  the written lock order holds; a wording such as "the user's row only NOWAIT under the drop (B20a, B20b)" is the
  owner's call.
- **A running `make dev`** must be restarted after the merge (it migrates to head at its start: 0018).
- **Pre-existing, found by B20b's tests:** `Literal[True]` takes `1` and `1.0` (they equal True in Python), so
  `POST /me/consent`'s and `POST /auth/signup`'s `isAdult` (the 18+ tick, `app/modules/users/schemas.py:20`,
  `app/modules/auth/schemas.py:69`) accept `1` and `1.0` where the contract says a wrong JSON type is 422. B20b's
  `AckTrue` (`app/modules/registrations/schemas.py`: a `StrictBool` that must be true, `const: true` schema) is the
  fix, moved to `app/shared/schemas.py` (§6's new row).
- **drop-frontend** syncs 0.13.18 (its marks table loses the three B20b rows) before un-ticked accounts can join
  against this server; its mock's replay fingerprints the body and answers 404 before the body's 422 (CHANGELOG).
