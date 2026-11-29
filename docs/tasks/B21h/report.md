# B21h report, part A: the sign-in's and the sign-up's in-progress rule

Branch `task/B21h` from main `6013e0d` (contract 0.13.24 → **0.13.25**; no migration, head stays 0020), in its own
worktree. Plan: `docs/tasks/B21h/plan.md` (auto-approved; every plan answer the recommended one, D2 included, under
**the owner's standing approval (27 Nov 2026)**). Spec: `docs/tasks/B21h/spec.md`, scope 2 only. Scope: the
project-lead's pick in /pm's first message and its `scope B21h` brief (part A, S–M, no migration, no golden change,
no perf path). **Part B stays open**: the spec's scope 1 (the leave, a perf path), scope 3 (the top-up create, D1,
the owner's, phase 2), scope 4 (the root `x-pending`, which still names the leave and the top-up), criteria 2 and 4,
and criterion 1 for the leave.

## 1. What changed
- **No app code.** The code check (plan §1): verify's only transaction reads the DB clock (no lock), then takes the
  number's `otp_numbers` row by its HMAC `FOR UPDATE NOWAIT` (`otp.py` `verify_code`); sign-up's first statement is
  the token's `signup_tokens` row by its HMAC `FOR UPDATE NOWAIT` (`signup_repo.lock_by_hash`). Before either, only
  the Redis rate limits, which commit nothing. A same-key repeat while the first runs therefore fails its lock at
  once (55P03) and the shared handler answers 503 `INTERNAL`, `Retry-After: 1`, "busy, retry shortly"
  (`busy_allowed`: nothing committed). The replay is decided only under that row lock, so B16's rule holds: after the
  first committed, a fresh session (the first family `REPLAYED`) or a fresh sign-up token (the first voided), never
  the stored one, with the replay state as HMACs on the number's or token's row and nothing in the key tables. No
  lock was added, so no lock text is built from the MSISDN or the raw key. The 503's detail stays the shared one (plan
  §1, security-privacy agreed: its own detail would make "this number is being checked now" readable in the body, and
  on verify the row lock can't tell a same-key repeat from another check).
- **Contract 0.13.25** (a patch, wording only): verify's 503 has its own text (it was the shared `Busy`), sign-up's
  is reworded. Both say "or a request with this Idempotency-Key is still in progress" (verify: "for this number"),
  answered at once; that a 503'd verify still counts as one of the number's checks (the 429), never a wrong try; not
  to retry once the first answer arrived (a retry mints a fresh session or token and revokes or voids the one held);
  and what a retry gets otherwise (B16's replay, or a fresh evaluation; sign-up: a fresh one after a 409 or 422,
  else 400). `KeyBusy`, the conventions and the root `x-pending` (B21h) are unchanged. CHANGELOG under Frontend
  (mini-app); request 020 answered further in part (stays accepted).
- **Tests:** `tests/concurrency/test_key_in_progress.py` (the auth holder cases, the failed-first cases, the
  safer-play-off case; `_cancel_waiting` widened to row locks); `tests/integration/test_idempotency.py` (`store()`'s
  `ON CONFLICT` net, BACKLOG row 3); `tests/integration/test_no_pii_in_logs.py` (the two `db_busy` 503s, security
  MINOR 2); `tests/unit/auth/test_first_lock.py` (new: verify's NOWAIT SQL, and both routes' first lock, by an AST walk); `tests/contract/test_b17_v2_contract.py`
  (the 503 wording test; `OWN_IN_PROGRESS_RULE`'s reasons).

## 2. Criteria ↔ evidence (part A)
| # | Criterion | Evidence |
|---|---|---|
| 1 | Verify: a same-key repeat while the first holds its row answers 503 + `Retry-After` at once, nothing stored by it, the first completes; after it committed, B16's fresh session or token | `tests/concurrency/test_key_in_progress.py::test_a_same_key_verify_while_the_first_runs_is_503_at_once[SIGNED_IN, PROFILE_REQUIRED]`: the first held after the number's row (the account's `users` row `FOR UPDATE`, which its new session's foreign-key KEY SHARE waits on; for a new number `signup_tokens` `IN SHARE MODE`, which its new token's insert waits on), seen waiting in `pg_locks`; the repeat answered while the first still waits, 503 `INTERNAL`, `Retry-After: 1`, the shared body, checked against the contract; the number's row unchanged (code unused, no wrong try, no replay state); the first 200; the third send a replay: a new refresh token (the stored family 401, one `REPLAYED` row, the new one refreshes) or a new sign-up token (the first answers 400 `SIGNUP_TOKEN_INVALID`); the replay state equals the key's and the body's HMACs; `idempotency_keys` empty |
| 1 | Sign-up: the same | `::test_a_same_key_signup_while_the_first_runs_is_503_at_once` (held at the global audit lock, its last step: no account made by the repeat; the first 201; the replay 201 with a new session, the first family 401 and `REPLAYED`; one account; the token's replay key and body hashes equal the HMACs; `idempotency_keys` empty) |
| 1 | After the first failed, a fresh evaluation | `::test_an_auth_repeat_after_the_first_failed_is_decided_afresh[verify, signup]` (the repeat 503 while held; the first cancelled, rolled back, no session; the same key then signs in or signs up, one session, nothing `REPLAYED`) |
| 1 | "At once", in `make check` | `tests/unit/auth/test_first_lock.py` (verify's SQL ends `FOR UPDATE NOWAIT`; nothing awaited before either route's `tx()` block; inside it verify's DB clock read, then that lock, and sign-up's `lock_by_hash` first); sign-up's SQL in `tests/unit/auth/test_signup_repo.py` (unchanged) |
| 3 | The join's and the bid's answers unchanged | no file of `app/` changed (`git diff main --stat -- app` empty) |
| — | Both 503s say a key may be in progress, with `Retry-After`, and B16's answer, not a stored response | `tests/contract/test_b17_v2_contract.py::test_the_sign_in_routes_503_say_a_key_may_be_in_progress[/auth/otp/verify, /auth/signup]`; `::test_every_keyed_route_documents_its_in_progress_503` (unchanged: 17 `KeyBusy`, the two still named) |
| — | The 503 path logs nothing personal | `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` (a held number row and a held token row: both 503, two `db_busy` lines, neither the number, the token nor the two keys in any log line) |
| row 3 | `store()`'s `ON CONFLICT` → 422 net | `tests/integration/test_idempotency.py::test_store_under_a_key_stored_by_another_request_is_422[before, meanwhile × user, admin]` (another transaction stored the key, committed before, or while this one waits on the unique index: 422 `VALIDATION`, the first's answer stays, this transaction's other row rolled back) |
| row 4 | Safer play off: a same-key repeat on `PUT /me/limits` / `POST /me/break` while the first holds its key | `test_key_in_progress.py::test_safer_play_off_a_repeat_while_the_first_runs_is_503_at_once[limits, break]` (a rig with safer play off; the first held at its replay read after the key, by `idempotency_keys` `IN ACCESS EXCLUSIVE MODE` taken as its owner; the repeat `KeyBusy` with `KEY_IN_PROGRESS`, never 409; the first 409 `FLAG_OFF`; a third the same 409; no key row) |

## 3. Runs
At the owner's word (27 Nov 2026): `make check`, and the new and changed test files with `-o faulthandler_timeout=600`,
output to a file; `make gate` owed (§5). On AC power (charging), the Mac restarted at about 18:27 (every run below is
after it), load 16–30 from other sessions' work; no other pytest ran (`ps`). No timing is judged from these runs.
- **`make check`**: on `d478c02` 4,045 passed, 1 skipped, 2,785 deselected, 2 xfailed (75 s); after the review fixes
  4,045 (70 s), then on `3e6b488` **4,046 passed, 1 skipped, 2 xfailed** (71 s); ruff, mypy (changed files),
  import-linter (6 kept, 0 broken) clean each time.
- **Contract drift** (`make openapi`): OK on `d478c02` and on `3e6b488`. `python -m tools.timing_scan`: exit 0,
  nothing in the new tests (no clock read or deadline: B13a).
- **Slow, run 1** (`d478c02`'s tree: `test_key_in_progress.py`, `test_idempotency.py`, the unit pin; 45 tests): 43
  passed, 2 failed: the safer-play-off case, whose holder (`drop_app`) may not `LOCK TABLE idempotency_keys IN
  ACCESS EXCLUSIVE MODE` (only SELECT and INSERT there). Fixed before the commit (the holder is the owner,
  `drop_migrator`); its 2 tests then passed.
- **Slow, run 2** (after contract-keeper's and security-privacy's fixes, before concurrency-clock's): those files,
  the no-PII flow, the unit pin and `test_b17_v2_contract.py`: **135 passed, 1 skipped** (the 0.13.0 check).
- **Slow, run 3** (the final tests, `3e6b488`'s tree): `test_key_in_progress.py` (31), `test_idempotency.py` (13) and
  `test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii`: **45 passed**. The unit pins and
  `test_b17_v2_contract.py` (fast): passed.
- **Slow, extra** (cheap, the auth routes' response checks against the new contract): `tests/contract/
  test_b16_responses_match_contract.py` and `test_b16c_responses_match_contract.py`: 2 passed.
- **Slow, extra 2** (the existing auth race files, untouched, as a cross-check of B16's NOWAIT races):
  `tests/concurrency/test_otp_races.py`, `test_signup_races.py`, `test_otp_guesses.py`: 17 passed.
- **`make gate DRY=1`** on `3e6b488`: 9 changed paths; slow tests **27 of 170 files, 225 of 2,754 tests** (the three
  changed slow files and 24 slow contract files, which every `contracts/openapi.yaml` change reaches); "perf: no
  perf path changed".

## 4. Reviews
On `d478c02` (the implementation). No BLOCKER or MAJOR from any reviewer.

- **contract-keeper:** 0 BLOCKER, 0 MAJOR, 3 MINOR, 3 NIT. Ran `make openapi` (drift OK) and the fast contract
  tests (297 passed, 1 skipped, 2 xfailed). Confirmed the texts against the code and B16's replay rule, the bump and
  the CHANGELOG layout, request 020 still `accepted`, and nothing for drop-frontend beyond the sync (no code there
  names `responses["Busy"]`).
  - MINOR 1 (verify's "Nothing was counted" contradicts its own 429: the per-number check is counted before the
    lock) — **fixed**: "No wrong try was counted and nothing was changed … (it still counts as one of the number's
    checks under 429)"; the CHANGELOG says so too.
  - MINOR 2 (both texts say "retry", but a retry after a successful first revokes the session it gave) — **fixed**:
    "If the one in progress was yours and its answer reached you, use it and don't retry …" on both; the CHANGELOG's
    advice rewritten ("Don't retry once the first answer has arrived").
  - MINOR 3 (sign-up's "if it failed, a fresh evaluation" too broad: a 400 leaves nothing usable) — **fixed**: "if it
    failed with 409 or 422 …; otherwise 400, as above".
  - NIT 4 (sign-up's replay skips its 400 and 422) — **fixed**: "you get what a replay gets (a fresh session, as
    above)". NIT 5 (verify's "checked afresh" loose) — **fixed**: "otherwise it is answered afresh, as above (a code
    already used: 400 CODE_EXPIRED)". NIT 6 (the "Marks: none" line repeats the Sync bullet; verify's NOWAIT also
    meets a running code request, covered by "briefly busy") — the Marks line **removed**; the rest no change.
- **security-privacy:** 0 BLOCKER, 0 MAJOR, 2 MINOR, 5 NIT. Confirmed: no app code changed; no lock text from the
  MSISDN or the key (both locks are by HMAC; no advisory lock); the `db_busy` line carries `safe_error_fields` only
  (no message, no parameters, no Sentry on a 503); the wording leaks nothing the operation didn't already document;
  keeping the shared detail is right (its own would make "this number is being checked now" readable); B16's rule
  holds and the tests check it; synthetic data only; the owner role as the off test's holder is the least privilege
  that works. Ran the unit and contract tests (92 passed, 1 skipped), ruff, mypy, bandit.
  - MINOR 1 (as contract-keeper's MINOR 1) — **fixed**.
  - MINOR 2 (no test pins that the 503 path of verify and sign-up logs nothing sensitive) — **fixed**:
    `test_phone_login_logs_contain_no_pii` holds the number's row and the used token's row; both answer 503, two
    `db_busy` lines are logged, and neither key is in any log line.
  - NIT 1 (`_assert_busy` doesn't pin the body) — **fixed**: the body's keys and `("INTERNAL", "busy, retry
    shortly")`, so a later richer mapping trips it. NIT 2 (sign-up's replay body hash unchecked) — **fixed**.
    NIT 3 (`migrator_engine` fixture exists) — **fixed**. NIT 4 (verify's "with this Idempotency-Key" reads as
    global; the key is bound to the number) — **fixed**: "… still in progress for this number". NIT 5 (the unit
    pin's docstring said a race test can't tell NOWAIT from a wait) — **fixed**: it can, by outcome only, and slowly.
- **concurrency-clock:** 0 BLOCKER, 0 MAJOR, 2 MINOR, 5 NIT. Confirmed the code check (nothing before the
  transaction touches the database; inside it `SET LOCAL lock_timeout`, the clock read, then the NOWAIT as the first
  lock; the 55P03 reaches the shared handler; the replay decided only under the lock), the lock order unchanged, no
  deadlock between holders and requests, "at once" by outcome sound (a plain `FOR UPDATE` would fail
  `not first.done()`), the 6-checks budget kept, each holder's privileges and the pool. Ran the fast pins and
  contract tests (12 passed), ruff, mypy, the timing scan, drift.
  - MINOR 1 (as contract-keeper's MINOR 1) — **fixed**, and pinned in the contract test ("No wrong try was counted",
    "under 429"; both texts "don't retry").
  - MINOR 2 (the held case's "nothing counted" check can't fail: the first's writes are uncommitted then) —
    **fixed**: the failed-first case now checks, once the first rolled back, the number's row (code unused, no wrong
    try, no replay state) and for sign-up the token unused, no account, no `user.signed_up` row; the held check stays
    with a comment saying what it shows.
  - NIT 1 (lock probes see every database: a `transactionid` wait names none, so the widened `_cancel_waiting`
    could cancel another database's backend; the store test's probe had no filter) — **fixed**: `_cancel_waiting`
    joins `pg_stat_activity` on this database; the store test waits for a lock its first transaction blocks
    (`pg_blocking_pids`). B21e's `_waiters` is unchanged (counting only).
  - NIT 2 (the unit pin matched lines; sign-up's order wasn't pinned) — **fixed**: `tests/unit/auth/test_first_lock.py`
    (renamed from `test_otp_repo.py`) walks the AST: nothing awaited before the `tx()` block, then verify's clock read
    and NOWAIT, sign-up's `lock_by_hash`.
  - NIT 3 (the busy detail unchecked) — **fixed** with security NIT 1.
  - NIT 4 (a same-key retry of a wrong code is checked afresh and counted again: B16's rule, only successes keep
    replay state) — **fixed in the text** ("a wrong code is counted again"); not changed in behaviour (a change to a
    credential path's counting is the owner's: §6).
  - NIT 5 (plan §1's "never waits" covers the row lock only; verify reads `now` before its lock while request and
    sign-up read it after) — no change (harmless: the NOWAIT never waits; part A changes no app code); noted in §6.

No reviewer re-read the fixes (`3e6b488`).

## 5. Gates not run, owed
- **`make gate`** at the owner's word (27 Nov 2026): 27 slow files, 225 tests (§3), no perf path. Run as
  `make gate DIFF=<M>^1..<M>` after the merge, or in a combined range. Conditions: AC power, `make dev` stopped,
  alone, never beside a perf run.
- **`make perf`**: not required (auth, tests and contracts are not perf paths; the gate's dry run agrees).
- The full `make verify`: only at the owner's word, as always.

## 6. Deviations and follow-ups
- **Deviations from the plan:** the safer-play-off holder connects as the tables' owner (`migrator_engine`):
  `drop_app` can't take that lock (run 1). The verify pin's file is `tests/unit/auth/test_first_lock.py` (it pins
  sign-up's order too). The no-PII flow gained the two 503s (security MINOR 2, not in the plan). Verify's 503 text
  says "for this number" (security NIT 4), so the shared phrase reads "… is still in progress for this number"
  there. No file under `app/` changed (plan §3's note).
- **Follow-ups (no task yet, optional):**
  - A same-key, same-code retry of a wrong verify try is counted again (B16: only successes keep replay state); a
    client that resends after a 503 while a wrong first runs can spend 2 of 3 tries on one typed code. Option: keep
    the wrong try's HMACs and answer the retry its 400 uncounted. A change to the credential path's counting: the
    owner's call (concurrency NIT 4; the 503 text says it now).
  - `verify_code` reads `now` before its NOWAIT row lock, while request and sign-up read it after: harmless (the
    lock never waits), but move it after the lock the next time `otp.py` is touched (concurrency NIT 5).
- **Part B** (the spec and BACKLOG `### B21h` row 1 stay): the leave (`lock_key_nowait`, `KeyBusy`; a perf path,
  after B21f's perf on main), the top-up create (D1, the owner's, phase 2; and the top-up half of row 2, security
  NIT 4 of B21e: the new-orders slot's own lock space), the root `x-pending` removed (it still names the leave and
  the top-up), `OWN_IN_PROGRESS_RULE` losing the leave (and the top-up if D1 = A), 020 in full.

## 7. Board changes for the merge
The project-lead's close (mode `close B21h`, part A), returned as text: /pm applies it after the merge (`<M>` = the
merge commit). It edited no file. Totals: BACKLOG +5 rows (§1 B21h; §2 the 0.13.25 sync; §3 B21h's gate; §4 No task
yet ×2), `### B21h` replaced by `### B21j` (rows 1–2 rewritten and moved; rows 3–4 removed, done here), 3 drift edits
(§1 B21e and B20c rows; §2 the 0.13.22 row, optional). **New task: B21j** (B21h's part B: after the merge
`tools/board.py` marks B21h done, so part B needs its own ID, as B22b → B22d). Its spec is in this branch
(`docs/tasks/B21j/spec.md`).

**B21h's spec**, one line under its Status (as `6013e0d` did for B22b):
`Done: part A merged into main `<M>` (29 Nov 2026); part B is B21j.`

**Merge message:** `Merge task/B21h: part A, the sign-in's and the sign-up's in-progress rule (no app code: verify's
and sign-up's first lock is their row's FOR UPDATE NOWAIT, so a same-key repeat while the first runs is 503 INTERNAL +
Retry-After at once and B16's fresh session or token after it; tests: the same-key and failed-first cases, store()'s
ON CONFLICT net, the safer-play-off case, the 503s in the no-PII flow, the first-lock pin), request 020 further in
part; contract 0.13.25 (patch, wording: verify's own 503 text, sign-up's reworded, "don't retry once the first answer
arrived"), no migration (head 0020), no golden, no perf path; review fixes (contract-keeper, security-privacy,
concurrency-clock MINORs and NITs); part B (the leave, the top-up, the root x-pending, 020 in full) is B21j (make gate
owed at the owner's word)`

**BACKLOG §1.** Append after the B22b row:
```
- [ ] **B21h** (part A) — reviews on `d478c02`: contract-keeper 0 BLOCKER, 0 MAJOR, 3 MINOR, 3 NIT; security-privacy
  0, 0, 2, 5; concurrency-clock 0, 0, 2, 5; ledger-money not on the panel (no money path: auth's verify and sign-up,
  tests and contract wording only; the top-up is part B, B21j).
  - **Fix:** `3e6b488`: contract MINOR 1–3, NITs 4–6 (NIT 6 in part: the Marks line removed); security MINOR 1–2,
    NITs 1–5; concurrency MINOR 1–2, NITs 1–3, NIT 4 in the 503 text only. No reviewer re-read the fixes.
  - **Runs:** see B21h's report §3 (`make check` 4,045 passed on `d478c02`, 4,046 on `3e6b488`, 1 skipped, 2
    xfailed; slow run 3 on `3e6b488`'s tree: `test_key_in_progress.py`, `test_idempotency.py` and the no-PII flow,
    45 passed; run 2 135 passed, 1 skipped; the auth contract and race files 19 passed; drift OK; `timing_scan`: no
    new clock read). No timing judged.
  - Merged `<M>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:** concurrency NIT 4's behaviour (a wrong verify try retried with the same key is counted again: the
    owner's, §4 No task yet); NIT 5, verify's clock read before its row lock (§4 No task yet); part B (§4 B21j)
```
Drift edits in §1:
- the B21e row: "the `store()` net (§4 B21h)" → "the `store()` net (done in B21h, `3e6b488`)"; "NIT 9 with security
  NIT 4 and security NIT 6 (§4 B21h, in its spec)" → "NIT 9 with security NIT 4 and security NIT 6 (NIT 6's auth half
  done in B21h, no lock added; the rest §4 B21j)".
- the B20c row: "contract NIT 9's rest with security NIT 3's, the off path's 503 (§4 B21h)" → "… (done in B21h,
  `3e6b488`)".

**BACKLOG §2.** Append after the 0.13.24 row:
```
- [ ] drop-frontend syncs contract 0.13.25 (B21h part A, merged `<M>`, after B22b's 0.13.24). Wording only: no
  behaviour, field, `ErrorCode`, WS, golden or marks change. **Mini-app:** `POST /auth/otp/verify` and
  `POST /auth/signup` already answered a same-key repeat while the first runs with 503 `INTERNAL` + `Retry-After`
  at once; their 503s now say so (verify's has its own text, it was the shared `Busy`). A retry with the key gets
  B16's rule, not a stored response: after a first that succeeded, a fresh session (or sign-up token) that revokes
  (or voids) the one held, so **don't retry once the first answer has arrived** (a double send that got both the
  200/201 and the 503 keeps the 200/201 and drops the retry); otherwise keep the key and retry after
  `Retry-After`. Sign-up: a first that failed with 409 or 422 leaves the token usable; a token another key used is
  400. A 503'd verify counts as one of the number's checks (the 429), never a wrong try; a same-key retry of a
  wrong code is counted again. Match on 503 + `INTERNAL`, never on `detail`. Check the sign-in and sign-up
  screens' retry logic and their mocks' 503 against this. Admin: none. Request 020 answered further in part (these
  two routes): stays `accepted` until B21j. Deploy: any order, no migration. Told by /pm, 29 Nov 2026 — B21h
  report §1, CHANGELOG 0.13.25 — before the sign-in screens' retry on a 503 ships (assumed)
```
Optional drift in §2, the 0.13.22 row: "stays accepted until B21h" → "stays accepted until B21j (B21h's part B)".

**BACKLOG §3.** Append after the B22b owed-gate row:
```
- [ ] **B21h** part A (merged `<M>`): `make gate` owed at the owner's word (27 Nov 2026).
  - **Selection:** `make gate DRY=1` on `3e6b488`'s tree (9 changed paths): 27 of 170 slow files, 225 of 2,754
    slow tests (the three changed slow files and the 24 slow contract files every `contracts/openapi.yaml` change
    reaches). "perf: no perf path changed"; no migration.
  - **Gate command:** `make gate DIFF=<M>^1..<M>`, or the combined `make gate DIFF=c6e974d..<M>` (which also
    covers the rows from B21d's to B22b's).
  - **No perf row:** no perf path (no file under `app/` changed; tests and contracts only).
  - **Ran instead:** see B21h's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B21h report §3, §5 — before the
    demo (assumed, as B22b's)
```

**BACKLOG §4.** Replace `### B21h` and its four rows with:
```
### B21j (B21h's part B)

- [ ] 020, rest — plan Appendix B, B21c's split, B21e plan §4; the sign-in and the sign-up done in B21h part A
  (`<M>`) — B21j (B21h's spec scope 1, 3 and 4; criteria 1 for the leave, 2 and 4): the leave
  (`lock_key_nowait` and a `KeyBusy` 503; a bid-path perf path: `make perf AB=main`, after the perf on main,
  `make perf AB=788b43c`); the top-up create (D1, the owner's); the root `x-pending` gone (B21e criterion 5 in
  full); `OWN_IN_PROGRESS_RULE` losing the leave (and the top-up if D1 = A); 020 answered in full
- [ ] The top-up's new-orders slot (`lock_key(user, "topups")`) is a predictable text in the keys' lock space (a
  crafted colliding key could tell "a top-up is being created now"; not reachable while user ids stay private):
  give it a lock space of its own — B21e concurrency-clock NIT 9, security-privacy NIT 4 (the auth half, security
  NIT 6, done in B21h: no lock added) — B21j scope 3, with D1 (held with phase 2 if the top-up is)
```
Rows 3 (`store()`'s net) and 4 (safer play off) go: done here (§2's rows 3 and 4).

**BACKLOG §4 "No task yet".** Two rows after the B16d row "A sign-in that commits after support's revoke's UPDATE…"
(it ends "the next task that changes the verify (`app/modules/auth/otp.py`)"):
```
- [ ] A same-key, same-code retry of a wrong verify try is checked afresh and counted again (B16: only a success
  keeps replay state), so a client that resends after a 503 while a wrong first runs can spend 2 of its 3 tries on
  one typed code (0.13.25's verify 503 says so). Option: keep the wrong try's key and code HMACs on the number's
  row and answer the same retry its 400 uncounted. It changes the credential path's counting — B21h
  concurrency-clock NIT 4 (text only), report §6 — the owner's call; the next task that changes the verify
  (`app/modules/auth/otp.py`)
- [ ] `verify_code` reads the database clock before its `FOR UPDATE NOWAIT` row lock, while the code request and
  sign-up read it after their lock: harmless (the NOWAIT never waits), but move the read after the lock — B21h
  concurrency-clock NIT 5 (no change), report §6 — the next task that changes the verify (`app/modules/auth/otp.py`)
```

**README "## Next up"** (the whole section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 29 Nov 2026, main `<M>` (contract 0.13.25, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26b (V14). M3: B22d, B25 (V14); B23b, B23c. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B22d](B22d/spec.md) part 1 — Me's fields and the consent-free patch (M, ~2 h + gates; assumed). The
  stats need the `registrations` index first (scope 6): its `scope` decides if part 1 carries it (perf) or waits.
- **Then:** [B21j](B21j/spec.md) — B21h's part B, the leave's 503 at once (S, ~1 h + gates + perf), after the perf
  on main; [B22d](B22d/spec.md)'s next part — the `users` migration, the `registrations` index, `AckTrue` (perf).
- **Alongside, own session:** none. B22d and B21j both bump the contract; B16b waits on the sender ID; B20e is
  held with phase 2.
- **Your asks:** one quiet slot: `make gate DIFF=c6e974d..<M>`, then `make perf AB=788b43c` (B21j's leave waits on
  it); B21j's D1, or its top-up held with phase 2; verify's wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: gates B21d…B21h, perf B20b…B20d, full verify, rule 2/11, PRD, B27b's `make dev`;
  staging: deploys, 0017, 0020, break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12, the
  `registrations` index (B22d).
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.25 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.25 told 29 Nov 2026); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.
```
("0.13.25 told 29 Nov 2026" assumes /pm tells drop-frontend on the merge day.)

**Drift the lead found** (not fixed here): the contract's root `x-pending` and the texts "until B21h" (conventions)
and "B21h, D1" (the top-up's 503) will name a finished task after the merge: B21j's contract bump removes or retags
them (its spec says so).

## Next up
**Next:** [B22d](../B22d/spec.md) part 1 — Me's fields and the consent-free patch (M, ~2 h + gates; assumed; its
`scope` decides whether the stats wait for the `registrations` index) · start: `/task B22d`. B21j (the leave) follows
after the owner's quiet slot: `make gate DIFF=c6e974d..<M>`, then `make perf AB=788b43c`.

**Asks for the owner** (none blocks this merge): one quiet slot (`make gate DIFF=c6e974d..<M>`, then
`make perf AB=788b43c`) → unblocks B21j's leave; B21j's D1 (A: a top-up repeat 503s at once; B: today's wait,
documented) or its top-up held with phase 2; verify's wrong-try recount (keep B16's rule, or answer a same-key,
same-code wrong retry uncounted; optional); existing: rule 2, PRD; `endedAt`; join burst; KYC; `.env`.
