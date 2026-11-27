# B16e plan — the handle rename, `PATCH /me/handle`

**auto-approved** (chain mode, started by /pm). The plan-gate answers below are **the owner's standing approval
(27 Nov 2026)**: the recommended answer taken for each, listed in §6 and in the report. D1 and D2 were answered at
B16d's plan gate (the owner, 27 Nov 2026).

Branch `task/B16e` from main `ed772ba` (contract 0.13.7, migration head 0015). Alongside: B27 (its own worktree,
`make dev` starts); no shared file (the 30 days are a constant in `app/core`, not a setting: `config.py` and
`.env.example` stay B27's). Scope brief: the project-lead (`scope B16e`), READY TO PLAN yes, M (~2 h + gates).

## 1. Design

**Route** (`app/modules/users/router.py`): `PATCH /me/handle {handle}` + Idempotency-Key (user scope), consent-gated
(`ConsentedUserDep`), the `/me/*` writes bucket before any transaction (`limits_of(request).me_writes`), body
`HandleIn` (strict, `handle` 1–64 characters, no other field). Before the transaction: the O13 rule
(`core.handles.handle_reason`) → 422 `HANDLE_INVALID` + `reason`.

**The transaction** (`tx`, READ COMMITTED, the 2 s `lock_timeout`), in `users.service.rename`:
1. `lock_key(user, key)` → `replay` (the stored 200; the same key with another body → 422 `VALIDATION`).
2. **Unlocked read**: the drops not ended (`drops.interface.not_ended`, new: `id, status` for SCHEDULED, POSTPONED,
   LIVE, PAUSED) → `registrations.interface.registered_among(user, ids)` (ACTIVE registrations).
3. One of them LIVE or PAUSED → 409 `HANDLE_LOCKED_LIVE` (nothing locked yet).
4. The others (SCHEDULED, POSTPONED) `FOR SHARE` **in id order** through `drops.interface.lock_for_registration`
   (the join's lock: drop first, rule 3; a go-LIVE or an admin cancel waits for the rename) → each status
   re-checked: LIVE or PAUSED now → 409 `HANDLE_LOCKED_LIVE`.
5. `users FOR UPDATE` (new `repo.lock_for_rename`: `handle, handle_changed_at`). It is the lock the UPDATE's key
   update takes anyway (0001's plain `UNIQUE` on `handle`); taking it here, before `now`, makes the user's join,
   bid and session inserts (their foreign-key KEY SHARE) wait from this point, so the re-read in 7 is final.
6. `now` (`db_now_ms`, after the locks: ADR-002). Exactly the current handle → 409 `HANDLE_TAKEN` (as
   `/handles/check` answers TAKEN). The 30-day rule (`core.handles.next_handle_change`) → 409
   `HANDLE_CHANGE_TOO_SOON` + `nextChangeAt` = `handle_changed_at` + 30 days.
7. **Re-read** 2's two reads: an ACTIVE registration in a drop not locked in 4 (a join that committed between 2
   and 5) → **503 `Retry-After: 1`**, nothing changed (the retry sees it and answers 409 or locks it).
8. `UPDATE users SET handle = :h, handle_changed_at = :now` (a unique violation on `users_handle_lower_uq` or
   `users_handle_key` → 409 `HANDLE_TAKEN`; the transaction rolls back, nothing stored).
9. `store` 200 `{handle, handleChangeableAt = now + 30 days}` → audit `user.handle_changed`
   (`{"handle": new, "previous": old}`: public pseudonyms, no PII) **last** (the global audit lock).

Errors are never stored under the key (as every `/me/*` write): a retry after a 409 or 503 decides again.
A case-only change of your own handle (`selam_42` → `Selam_42`) passes the unique indexes (the same row) and
**counts as the rename** (D2). Past bids keep `bids.handle`; the public log and its hashes never change (rule 4):
nothing outside `users.handle` is written.

**After the reviews** (report §3): refusals sure to fail come before any drop lock (security M1), the rule
after the replay (N3), and no rename in the minute before a joined drop's start (concurrency MINOR 1), so a
go-LIVE never waits on a rename; the bounds below that say otherwise (a go-LIVE waiting, "no bid waits") are
corrected in the users README (concurrency MINOR 2, 3).

**Why no cycle** (concurrency):
- *Join* (`try_lock_join` → `lock_key` → drop `FOR SHARE` → registration INSERT, whose FK takes KEY SHARE on
  `users`). A join to a drop the rename locked shares the drop lock; its KEY SHARE waits for the rename's commit.
  A join to another drop holds that drop `FOR SHARE` while its KEY SHARE waits on the rename: the rename never
  asks for that drop (not in its set), so no cycle; the drop can't go LIVE until the join commits, after the
  rename. A join that committed before 5 is caught by 7 (503).
- *Go-LIVE / cancel / pause* (`lock_for_lifecycle` `FOR UPDATE`, one drop per transaction): waits for the rename's
  `FOR SHARE` (step 4–9: a few statements, no network call; bounded by the 2 s `lock_timeout` on the rename's
  side, the engine's own 5 s `LIFECYCLE_LOCK_TIMEOUT_MS` on its side). The rename waits for a lifecycle change in
  flight, then re-checks the status (4).
- *Bid*: only on LIVE drops, which the rename refuses before any lock (3, 4); a user's bid in flight on a drop
  going LIVE meanwhile holds the drop `FOR UPDATE`; the rename's `FOR SHARE` waits, then sees LIVE → 409. The
  bid's KEY SHARE on `users` is never behind the rename (the rename takes `users` only after every drop of the
  user that can be live is held). **No bid waits on a rename** (MAJOR 3 below).
- *B16d's revoke* (`users FOR NO KEY UPDATE` → the user's `auth_sessions`): conflicts with the rename's
  `FOR UPDATE` both ways and takes turns; the rename never touches `auth_sessions` and the revoke never touches
  `drops`, so no cycle. Not forced (argued in the users README; the project-lead's advice: only if
  concurrency-clock asks).
- *The user's own login/refresh/sign-in*: their session INSERT's KEY SHARE waits for the rename (milliseconds).
- *Two renames of one user*: serialize on `users FOR UPDATE`; the second reads the first's `handle_changed_at`
  (READ COMMITTED's re-check returns the newest row) → 409 TOO_SOON. *Two renames to one handle*: the second's
  UPDATE waits on the first's index entry, then the unique violation → 409 TAKEN.

**The 30-day rule** (`app/core/handles.py`, pure, tests first, 100 %): `HANDLE_CHANGE_INTERVAL_MS = 30 × 86 400 000`;
`next_handle_change(changed_at_ms: int | None, now_ms: int) -> int | None` (None: allowed — never renamed, or
`changed_at + 30 days <= now`; else the ms from which it is); `handle_changeable_at(now_ms)` = now + 30 days.
Integer ms as the rest of `app/core` (`require_int`).

## 2. Criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Contract as 0.13.7 + this patch; no B16e mark; C7, C11 → here; the route's xfail passes; bodies match; drift OK | `tests/contract/test_b17_v2_contract.py` (C7 `_here`, C11 `_codes(None, …)`, `_here(Problem.nextChangeAt)`, new `test_no_b16e_mark_left`); `tests/contract/test_routes_match_contract.py::test_contract_route_implemented[PATCH /me/handle]` (passes, not xfail); new `tests/contract/test_b16e_responses_match_contract.py::test_b16e_bodies_match_contract` (200, 401, 403, 409 ×3, 422 ×2, 503 + `Retry-After`) and `::test_b16e_rate_limited_body_matches_contract` (429); `python -m tools.contract_drift` |
| 2 | The rename (integration) | new `tests/integration/test_handle_rename_api.py`: `test_each_reason_is_422`, `test_taken_in_any_case_is_409`, `test_your_exact_handle_is_409`, `test_a_case_only_change_counts_as_the_rename` (D2), `test_first_rename_right_after_signup`, `test_second_rename_within_30_days_then_after` (window moved into the past on the row, never slept), `test_live_and_paused_lock_it` / `test_scheduled_postponed_and_ended_do_not`, `test_key_replay_and_another_body`, `test_consent_gate_403`, `test_past_bids_and_the_public_log_keep_their_handle`, `test_audit_row`; `tests/integration/test_rate_limits.py::test_me_writes_over_limit[me_handle]` (the shared bucket) |
| 3 | Concurrency, forced (holder connection, `pg_locks`) | new `tests/concurrency/test_rename_races.py`: `test_go_live_first_then_rename_is_locked_live`, `test_rename_first_go_live_waits_and_sees_the_new_handle` (the new handle read through `users.interface.public_identities`: registrations hold no handle — the lead's wording fix), `test_join_committed_between_read_and_locks_is_503`, `test_two_renames_to_one_handle_any_case`, `test_two_renames_of_one_user` |
| 4 | No number, token or key in a log line | `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` (a rename and its replay; its key in the secrets and the plain-stored lists) |
| — | The 30-day rule (pure) | new `tests/unit/core/test_handle_change.py` (boundaries, None, future `changed_at`, types; Hypothesis: allowed ⇔ `now >= changed_at + 30 d`) |
| 5 | Docs as built | users README, ADR-018 "As built · B16e", TDD §8.3 handle row and the `/me` table, contract CHANGELOG |

## 3. Files

- **Contract first** (`contracts/openapi.yaml` → 0.13.8, a patch; `contracts/CHANGELOG.md`): the four B16e marks
  removed (`PATCH /me/handle`, `x-unimplemented-values` HANDLE_CHANGE_TOO_SOON / HANDLE_LOCKED_LIVE,
  `Problem.nextChangeAt`); `"503": Busy` on the operation; its description gains D2's line, the 503's two causes
  and the error order; `Config.handle`'s "(the rename too, B16e)" reads as built.
- `app/core/handles.py`: the 30-day rule. `app/shared/errors.py`: `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`.
- `app/modules/users/{router,service,repo,interface,schemas}.py`: the route, `rename`, `lock_for_rename`,
  `set_handle`; `HandleIn`, `HandleOut`.
- `app/modules/drops/{repo,service,interface}.py`: `not_ended` (one unlocked `SELECT id, status`).
- Tests in §2; `tests/meta/timed_in_verify.py` if `tools.timing_scan` finds the window shift (`Timed("data", …)`).
- Docs: `app/modules/users/README.md`, `app/modules/drops/README.md` (the read), ADR-018, `docs/tdd.md`.
- **Unchanged:** every file under `app/modules/{registrations,bids,lifecycle,live}`, the engine, the gateway,
  `bid_identity` / `public_identities` and their SQL. No migration (head 0015: 0014's `handle_changed_at`,
  `users_handle_lower_uq`; 0001's `users_handle_key`). No new dependency, no setting, no golden change.

## 4. Backlog, gates, reviews

- **Backlog rows taken:** none fits (the lead). Left: reserved names and look-alikes (§3, D1), OTP-verify `users`
  lock (§4), the revoke's per-admin limit (B12b), 0014's comment (next migration on those tables).
- **Gates (the owner's word, 27 Nov 2026):** `make check`, the new and changed test files of §2, the timing scan,
  `tools.contract_drift`. **`make gate` owed** (BACKLOG §3: one `make gate DIFF=12a1bd2..<B16e merge>` covers
  B16d, B19a and B16e; the users routes reach ~1,700 slow tests, ~30 min). **`make perf AB=main` not required:**
  no perf-path file, no migration.
- **Reviews:** security-privacy, concurrency-clock, contract-keeper (no money: no ledger-money). Run one after
  another, never alongside a test run (B27 handshake: "starting X now" / "X ended" for runs beyond unit tests).

## 5. Risks

- The rename's `FOR SHARE` delays the go-LIVE of that user's SCHEDULED drops by the rename's few statements; a
  wait past 2 s fails the rename (503), never the go-LIVE.
- A join of the same user waiting on the rename's row lock: its INSERT's KEY SHARE waits under the join's 2 s
  `lock_timeout` while it holds its drop `FOR SHARE` (503, nothing charged, if it ever ran out).
- A freed handle can be taken at once by someone else; old public-log rows keep it (see D3).
- The unique violation aborts the transaction: the 409 is raised and the transaction rolls back (nothing stored);
  no savepoint needed.

## 6. Doc conflicts and decisions

**Conflicts (none changes the design):**
1. ADR-018 B16c "As built" (:146) says "B16d serves the rename"; its B16d section says B16e. Fix: B16e's own "As
   built" entry, and the old line gets "(split again at B16d: B16e)".
2. Contract 0.13.7 has no 503 on `PATCH /me/handle` though `lock_timeout` answers 503 on every route and the join
   race needs one (B16d plan §7 conflict 3): the spec settles it, the 503 is added.
3. The PRD describes no rename; the V2 joint plan's O13 does (B16d plan §7 conflict 5). The PRD is the owner's and
   stays; the TDD names the rename.
4. The TDD doesn't mention the rename: §8.3's handle row and the `/me` table gain it.

**Decisions taken under the owner's standing approval (27 Nov 2026), the recommended answers:**
- **B13b MAJOR 3: keep the perf paths** for B16e. The bid transaction's `users` statements are `_BID_IDENTITY_SQL`
  (unlocked) and the bid INSERT's KEY SHARE; B16e adds statements and changes neither, and a rename never holds
  `users` while a drop of that user can be LIVE (§1). The report quotes `git diff main -- app/modules/users`. If
  `bid_identity`, `public_identities`, their SQL or a bid-path file changed, `make perf AB=main` would be owed.
- **D3, a freed handle: free at once** (as the spec reads) for the demo; holding freed handles (N days or for good:
  a table, migration 0016) goes to BACKLOG §3 before launch, beside the reserved names and look-alikes (D1).
- **The forced rename-vs-revoke race: not written** (no cycle, argued in the users README); added only if
  concurrency-clock asks.
- **The 30 days: a constant in `app/core`**, not a setting (O13's rule; no file shared with B27).
- **Error order:** 422 (the rule) → replay → 409 LOCKED_LIVE → 409 TAKEN (your exact handle) → 409 TOO_SOON →
  503 (a join meanwhile) → 409 TAKEN (another account). The contract's description says it.
