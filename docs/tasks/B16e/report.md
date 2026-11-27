# B16e report — the handle rename, `PATCH /me/handle`

Branch `task/B16e` from main `ed772ba` (contract 0.13.7 → **0.13.8**, migration head 0015, no migration). Chain
mode, started by /pm; B27 ran alongside in its own worktree (no shared file: B16e adds no setting) and was merged
first by /pm (`eb58a2e`). The plan-gate answers are **the owner's standing approval (27 Nov 2026)** (§5).

## 1. What changed

- **Contract 0.13.8 (patch):** `PATCH /me/handle` served, with `"503": Busy` added (a join meanwhile, or
  `lock_timeout`); its description states D2 (a case-only change is a rename) and the error order; the
  `HANDLE_CHANGE_TOO_SOON` / `HANDLE_LOCKED_LIVE` values and `Problem.nextChangeAt` unmarked; `Config.handle`
  reads as built. CHANGELOG 0.13.8 with the frontend note (the marks table loses the operation's row). No B16e
  mark is left. Contract requests answered: none.
- **`app/core/handles.py`:** `HANDLE_CHANGE_INTERVAL_MS` (30 days), `next_handle_change(changed_at_ms, now_ms)`,
  `handle_changeable_at(now_ms)`: pure, integer ms, tests first.
- **`app/shared/errors.py`:** the two `ErrorCode` values.
- **`app/modules/drops`:** one unlocked read, `not_ended` (`{id: status}` of SCHEDULED, POSTPONED, LIVE, PAUSED
  drops), through the interface. The rename reuses `lock_for_registration` (the join's `FOR SHARE`).
- **`app/modules/users`:** `rename.py` (the transaction's middle: the reads and LOCKED_LIVE, the unlocked
  refusals (your own handle, the 30 days, another account's), the drop locks, `users FOR UPDATE`, `now`, a held
  drop starting within a minute → LOCKED_LIVE, the locked re-check, the re-read → 503, the UPDATE → 409 on a
  unique violation, 503 on a deadlock), the route in `router.py` (bucket → `lock_key` → replay → rule → rename →
  store → audit last), `HandleIn` / `HandleOut`, `repo.rename_state`, `repo.lock_for_rename`, `repo.set_handle`.
- **Docs:** users and drops READMEs, ADR-018 "As built · B16e" (and the B16c line that said B16d serves it),
  TDD's `/me` table and handle threat row.
- **Board:** B19 parked (split into B19a, B19b); B20, B21, B22, B24, B25 depend on B19a, B23 on B19b.
- **Unchanged:** every file under `app/modules/{registrations,bids,lifecycle,live}`, the engine, the gateway,
  `bid_identity` / `public_identities` and their SQL, golden CSVs, the WS schema, settings.

## 2. Criteria ↔ evidence

Runs on 27 Nov 2026, this Mac (on battery, nothing else running; B27 finished and merged first).

| # | Criterion | Evidence |
|---|---|---|
| 1 | Contract; no B16e mark; C7, C11 here; the route's xfail passes; bodies match; drift OK | `tests/contract/test_b17_v2_contract.py` (C7, C11, `test_no_b16e_mark_left`), `test_routes_match_contract.py` (`PATCH /me/handle` passes, not xfail), `test_b16e_responses_match_contract.py` (200, 401, 403, 409 ×3, 422 ×2, 503 + `Retry-After`; 429), `test_b09e_schema.py` (the served Problem shape gains `nextChangeAt`): passed. `python -m tools.contract_drift`: **OK** |
| 2 | The rename (integration) | `tests/integration/test_handle_rename_api.py`: the error order, a joined drop starting within a minute (or due) → 409 and in 2 min → 200, each reason 422, taken in 3 spellings 409, your exact handle 409, D2's case-only rename then TOO_SOON, the first rename after sign-up, 1 min short of 30 days → 409 with `nextChangeAt` = `handle_changed_at` + 30 d, 1 min past → 200, LIVE / PAUSED → 409, SCHEDULED / POSTPONED / CLOSED / AWARDED / NO_WINNER / FULFILLED / CANCELLED → 200, a LIVE drop you didn't join → 200, replay and another body, an error stores nothing, the consent gate 403, no key 422, inexact bodies 422, the audit row, past bids + `GET /drops/{id}/bids` + the public CSV byte-identical before and after; `test_rate_limits.py::test_me_writes_over_limit[me_handle]` |
| 3 | Concurrency, forced | `tests/concurrency/test_rename_races.py` (10): a rename sure to fail answers with the user's drop held (3 cases); a join in flight at the user lock → 503; a join after the user lock waits and both succeed; go-LIVE first → 409 LOCKED_LIVE; rename first → the go-LIVE waits (seen in `pg_locks`, not done) and reads the new handle via `public_identities`; a join committed between the read and the locks → 503 `Retry-After: 1`, nothing changed or audited, the retry 200; two renames to one handle (`Abebe_7` / `ABEBE_7`) → 200 + 409 TAKEN; two renames of one user → 200 + 409 TOO_SOON |
| 4 | No number, token or key in a log line | `test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii`: a rename, its replay and the key with another handle; the key and the session's tokens in the secrets list (the key is stored in `idempotency_keys` like every `/me/*` write's: only the OTP verify and sign-up keys are kept hashed) |
| — | The 30-day rule | `tests/unit/core/test_handle_change.py` (boundaries at 30 d − 1 ms / 30 d, NULL, a `changed_at` after `now`, types, Hypothesis): 16 passed; app/core stays at 100 % in `make check` |
| 5 | Docs as built | users README "B16e, the rename" (the order, the turns with join, go-LIVE, bid, revoke), drops README, ADR-018, TDD |

**Test runs:**
- The new slow files, on the final code: `test_handle_rename_api.py`, `test_rename_races.py`,
  `test_b16e_responses_match_contract.py` → **49 passed** (the race file 3 more times green before the review
  fixes); `test_me_writes_over_limit` (5) and
  `test_phone_login_logs_contain_no_pii` → 6 passed; `test_routes_match_contract.py`, `test_b17_v2_contract.py`,
  `test_b09e_schema.py`, `test_handles_api.py`, `test_b16c_responses_match_contract.py` → passed.
- `make check` → **3,245 passed**, 1 skipped, 6 xfailed; import-linter 6 kept.
- `python -m tools.timing_scan`: clean (`_age_rename` listed as `Timed("data", …)`; the races count waits in
  `pg_locks` by iterations, no clock read).
- First run fixes (test-side only): `make_bidders`' hex suffix can hold more than 5 digits, so the rule answered
  422 before TAKEN (the tests now give their users letters-only handles); an error leaves nothing under the key,
  so the same key with another body after a 409 is a new request (200), as designed.

**Not run (the owner's word, 27 Nov 2026):** `make gate`, `make perf`, `make verify` (§4).

## 3. Reviews

No BLOCKER or MAJOR in any review.

**contract-keeper** (a patch; the 503 non-breaking on a never-served operation; code ↔ contract match):
- MINOR 1, the frontend note missed the mocks' 503 and the `nextChangeAt` marks row → **fixed** (CHANGELOG
  0.13.8: `implemented.gen.ts` loses the operation, both values and `Problem.nextChangeAt`; the mocks need
  `503: ["INTERNAL"]`).
- MINOR 2, the rule ran before the replay (a stored 200 would turn 422 once D1 adds blocked words) → **fixed**:
  the rule runs after `lock_key` + `replay` (security N3 too). Sign-up does the same: a follow-up for D1's task.
- MINOR 3, the error order untested → **fixed**: `test_the_error_order` (invalid + LIVE → 422; LIVE + your own
  → LOCKED_LIVE; your own within 30 d → TAKEN; within 30 d + another's → TOO_SOON).
- NITs: codes asserted in the contract test (**fixed**); CHANGELOG wording (a new response; the sync check's tag
  B16d or B16e; a past drop's `winnerHandle` shows the new handle, its bid list the old one; POSTPONED doesn't
  lock) → **fixed**, also in the operation's description. Left: ms checks of the two date fields in the
  contract test (the integration test asserts exact `iso_ms` values); C7 pinning the 503.

**security-privacy** (bandit clean on the changed files; the consent gate, limit, bodies, key and rule 11 clean):
- M1, a rename sure to fail still took `FOR SHARE` on the user's drops (a loop of them at 30/min could starve a
  go-LIVE) → **fixed**: your own handle, the 30 days and another account's handle refuse on unlocked reads
  before any drop lock; the locked re-check still decides acceptance.
  `test_rename_races.py::test_a_rename_sure_to_fail_takes_no_drop_lock` (3 cases, the drop held by a holder:
  answered with nothing waiting).
- M2, a stolen session + D3: the attacker renames the victim and takes the old handle; the victim waits 30 days
  and support has no reset → **BACKLOG §3** (D3's before-launch row: hold a freed handle for its owner, an
  audited support reset, optionally re-check the session after the user lock).
- M3, a renamed winner: the result shows the new handle, the log the old one, which D3 lets someone else hold;
  a rename never unlinks a past win → **BACKLOG §3** (same row: never re-issue a handle in an awarded drop's
  log, or freeze the winner's handle) and the CHANGELOG says a past drop's card shows the new handle.
- M4, D3's row missing → written at this close (§7).
- N1, "handles never change" docs → **fixed** in `users/service.py` and the users README; the comment in
  `app/modules/bids/service.py:8` (a perf-path file) is a follow-up for the next bids task.
- N2, the audit row's `previous` can be a telebirr-made `Name_NN` (a KYC first name) in the hash-chained log →
  **kept** (sign-up audits no handle, so it is support's only record of who held a handle, which M2's reset
  needs); on phase 2's telebirr-login checklist (§7).
- N3 → fixed with contract-keeper MINOR 2. N4, every rename reads all drops not ended → follow-up (§7).

**concurrency-clock** (no cycle against join, leave, go-LIVE, gate, postpone, close, pause, cancel, bids,
claims, top-ups, `/me/*`, OTP, sign-up, refresh, B16d's revoke; the re-read final under READ COMMITTED, checked
with forced probes; the 30 days and the DB clock right):
- MINOR 1, a bid racing a drop's start can hash the handle just given up (reproduced: a bid reads its identity
  before its drop lock) → **fixed without a bid-path change**: a rename is refused (409 `HANDLE_LOCKED_LIVE`)
  while a SCHEDULED drop the user joined starts within a minute or is due (`START_MARGIN_MS`, read under the
  drop lock and the fresh `now`); a contract line says so.
  `test_a_drop_you_joined_starting_within_a_minute_locks_it` (−5 s, 30 s → 409; 2 min → 200).
- MINOR 2, "no bid waits on a rename" wasn't strict → **docs fixed**: with MINOR 1's margin, bids racing a start
  no longer wait on a rename; a bid waits only in the 503 window (the renamer's own bid or rejected-attempt row on
  a drop joined meanwhile), for the rename's remaining statements. MAJOR 3 stays kept (§4).
- MINOR 3, a go-LIVE could wait past its 5 s (each `lock_timeout` is per wait) → **resolved by MINOR 1**: no
  rename holds a drop in the minute before its start, and a rename holds one for a few lock waits at most; the
  README states the bounds (a pause, cancel or funding gate may wait; a join of the renaming user may hold its
  drop up to the rename's remaining waits).
- MINOR 4, the re-read's finality untested → **fixed**: `test_a_join_in_flight_at_the_user_lock_is_503`,
  `test_a_join_after_the_user_lock_waits_and_both_succeed`.
- NIT 5, a handle swap deadlock (40P01) → 500 → **fixed**: 503 + `Retry-After` around the UPDATE.
- NIT 6, the id-order comment → **fixed** (`FOR SHARE` never conflicts with `FOR SHARE`).
- NIT 7, the re-read assumes every ACTIVE registration is an INSERT → **written in the users README**; the
  registrations README line is a follow-up (that module's files stay unchanged here: perf path).
- NIT 8, a vacuous assert → **removed** (the 409 is the proof: a regression waits 2 s and answers 503).
- NIT 9: `handle_changed_at` may be up to one lock wait before the commit (harmless, renames of one user are
  serialised); POSTPONED is dead weight today (kept as the spec says, §6).

## 4. Gates owed

- **`make gate`** (BACKLOG §3): one run covers B16d, B19a, B16e and B27 — `make gate DIFF=12a1bd2..<B16e merge>`
  (B16d's `DRY=1` picked 1,732 of 2,163 slow tests through the users routes rule, ~30 min; over 15 min: the
  owner says when).
- **`make perf AB=main`: not required.** No perf-path file (bids, registrations, lifecycle, live, the engine,
  the gateway, the webhook, `api.py`, `logging.py`, `ratelimit.py`, `json_body.py`) and no migration.
- **B13b MAJOR 3 (kept, the owner's standing approval):** the `users` diff that the bid transaction could see is
  two new statements only, neither on the bid path:

  ```
  +_LOCK_FOR_RENAME_SQL: Final = text("SELECT handle, handle_changed_at FROM users WHERE id = :id FOR UPDATE")
  +_SET_HANDLE_SQL: Final = text("UPDATE users SET handle = :h, handle_changed_at = :now WHERE id = :id")
  ```

  plus `_RENAME_STATE_SQL` (an unlocked `SELECT handle, handle_changed_at`). `_BID_IDENTITY_SQL`,
  `_BID_IDENTITIES_SQL` and every other `users` statement are unchanged (`git diff ed772ba..task/B16e --
  app/modules/users/repo.py`). A rename refuses a user in a LIVE or PAUSED drop, or one whose joined drop starts
  within a minute, and holds every other drop of theirs `FOR SHARE` before `users FOR UPDATE`; a bid waits on a
  rename only in the 503 window (concurrency MINOR 2), for a few statements. No bid-path file or statement
  changed.

## 5. Decisions taken (the owner's standing approval, 27 Nov 2026)

- B13b MAJOR 3: keep the perf paths (§4).
- D3, a freed handle: free for anyone at once for the demo; whether to hold freed handles goes to BACKLOG §3
  before launch, beside reserved names and look-alikes (D1).
- No forced rename-vs-revoke test (no cycle: users README) unless concurrency-clock asked (§3).
- The 30 days: a constant in `app/core`, not a setting (no file shared with B27).
- The error order: the rule → LOCKED_LIVE → your own handle → TOO_SOON → 503 (a join meanwhile) → another
  account's (the contract says it).
- D1 and D2 were answered at B16d's plan gate.

## 6. Deviations

- **A rule added at review** (concurrency MINOR 1, the owner's standing approval): no rename in the minute before
  a SCHEDULED drop the user joined starts (409 `HANDLE_LOCKED_LIVE`), in the contract's description and the
  CHANGELOG. It is stricter than the spec, never looser.
- **The handle rule runs after the replay** (inside the transaction), not before it as the plan said
  (contract-keeper MINOR 2, security N3: rule 5).

- POSTPONED is terminal today (0005's trigger), so locking a POSTPONED drop can't matter now; the rename locks it
  anyway, as the spec says, in case B25's postpone keeps entries on a drop that can come back.
- The spec's criterion 3 wording ("the new handle on its registrations"): registrations hold no handle; the test
  reads it through `users.interface.public_identities` (what the live room shows), the project-lead's fix.

## 7. Follow-ups

- **BACKLOG §3, before launch (D3, the owner's standing approval):** a freed handle is free at once; with D1's
  reserved names and look-alikes decide: hold a freed handle for its owner N days (security M2), never re-issue
  a handle in an awarded drop's log or freeze the winner's (M3), an audited support action to reset a handle or
  its 30 days (M2), optionally the session re-checked after the rename's user lock (M2); the rule after the
  replay in sign-up too (contract-keeper MINOR 2).
- **BACKLOG §3, phase 2 (telebirr login):** a rename's audit `previous` can hold a telebirr-made `Name_NN`
  (security N2).
- **Next bids task:** `app/modules/bids/service.py:8`'s "handles never change" → "never while the user is in a
  LIVE or PAUSED drop" (security N1; perf-path file, comment only).
- **If drops grow:** the rename reads every drop not ended, twice (security N4); a read of the user's own
  registrations through the interfaces would scale better.
- **drop-frontend:** sync 0.13.8 (the marks table, the mocks' 503; the rename's screen and its codes).
- **registrations README:** the rename's re-read assumes every ACTIVE registration is an INSERT (concurrency
  NIT 7; written in the users README): say so there with the next registrations task (B20 or B25).
- **Owed runs:** `make gate` (§4).
