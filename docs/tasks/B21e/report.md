# B21e report — a repeat while its key's first request runs answers 503 at once (part 1)

Branch `task/B21e` from main `776fef2` (contract 0.13.21 → **0.13.22**; no migration here), in its own worktree
alongside B21f; main (`8dfaf28`, B21f: migration 0020, no contract change) merged in as `d10b602`, no conflict. Plan: `docs/tasks/B21e/plan.md` (auto-approved; every plan answer the recommended one,
under **the owner's standing approval (27 Nov 2026)**, the split included). Spec: `docs/tasks/B21e/spec.md`. Scope:
the project-lead's pick in /pm's first message and its `scope B21e` brief (part 1, M, no migration, no golden change,
no perf path). Part 2 is **B21h** (`docs/tasks/B21h/spec.md`, written here).

## 1. What changed
- **The helper** (`app/shared/idempotency.py`): `lock_key_nowait(conn, owner, key, *, scope)` sends one statement,
  `pg_try_advisory_xact_lock(:ns, hashtext(:k))`, in `lock_key`'s lock space with `lock_key`'s text. Granted → held
  until the transaction ends. Not granted → `ProblemError(INTERNAL, 503, KEY_IN_PROGRESS, retry_after=1)` at once;
  nothing is written (it is the transaction's first lock) and the transaction rolls back. `lock_key`'s code is as on
  main, its docstring only changed (the join runs it: a perf path; the project-lead's close, B13b MAJOR 3), and
  `tests/unit/test_idempotency_nowait.py` pins the two lock texts equal; the join, the leave and the top-up keep
  waiting there until B21h. The module docstring is rewritten (the key first; the row lock no longer serialises retries; `store`'s
  `ON CONFLICT` → 422 kept as a net; hash collisions).
- **The routes** (17 paths in 8 files): 13 swap `lock_key` for `lock_key_nowait` one for one (rename, notifications
  read, support, claims claim and callback, admin create, publish, the pause/resume/cancel request and approval,
  admin claims attempts and patch, test credit, sessions revoke); 4 take it before their row lock, which they took
  first until now: consent and preferences (before `lock_user`), limits and break (before `lock_limits`). The claims
  routes keep the winner's unlocked read (the 403) before the key (B10 plan D5). Lifecycle is not touched.
- **The join's row** (BACKLOG §4 `### B21e` row 2): a same-key consent or preferences now takes the key before the
  user's row, so a ticked live join with that key either holds it (the write answers 503 at once) or waits for it at
  its `lock_key`, before the drop row: its `store()` can no longer meet an uncommitted same-key row under the drop.
- **Contract 0.13.22** (a patch, additive): a new shared response `KeyBusy` ("or a request with this Idempotency-Key
  is still in progress", keep the key and retry); the 503 of every keyed operation but the six with their own rule is
  `KeyBusy` (17: the 15 served here, and B25's postpone and B23c's photo consent, not built yet); six served
  operations gain the 503 (consent, preferences, notifications read, limits, break, admin create). The conventions
  name the routes that differ (bids; the join, including its wait behind a key another request uses; the sign-in
  routes' own text; the leave and the top-up until B21h). The root `x-pending` moved to B21h, narrowed to the leave
  and the top-up; the top-up 503's prose names B21h. CHANGELOG under Frontend (mini-app) and Frontend (admin), with
  "Retires: nothing"; request 020 answered in part (stays accepted).
- **Docs**: the five routers' docstrings, `app/modules/admin/README.md`, `app/modules/users/README.md`; B21h's spec.
- **Tests**: new `tests/concurrency/test_key_in_progress.py` and `tests/unit/test_idempotency_nowait.py`; three
  existing tests rewritten by design (the admin credit race, the admin create race, the cross-route race);
  `tests/contract/test_b17_v2_contract.py` (C28 → B21h, `test_no_b21c_mark_left`'s B21h checks, new
  `test_no_b21e_mark_left` and `test_every_keyed_route_documents_its_in_progress_503`).

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | Per family (users, limits, support, claims, admin): a repeat while the first holds its key → 503 + `Retry-After` at once, nothing stored by it, the first completes | `tests/concurrency/test_key_in_progress.py::test_a_repeat_while_the_first_runs_is_503_at_once[<17 routes>]`: the first held inside its transaction after its key (the audit lock, or the row it locks next), seen waiting in `pg_locks`; the repeat answered while the first still waits, with `KEY_IN_PROGRESS` (never the 2 s `lock_timeout`'s "busy"), `Retry-After: 1`, checked against the contract; nothing committed by it; the first then completes with its status |
| 2 | After the first committed → its stored response; after it failed → a fresh evaluation | the same test's last step (a third send: status and body equal to the first's; one key row); `::test_a_repeat_after_the_first_failed_is_decided_afresh[user, admin]` (the first cancelled while held → 500, no key or audit row; the repeat 2xx, stored and audited once, then replayed) |
| 3 | A ticked live join and a same-key consent / preferences: the join's `store()` never waits under the drop; the drop's bids don't queue | `::test_a_same_key_write_first_keeps_the_join_off_the_drop[consent, preferences]` (the write holds the key; the join waits for it; the drop row is free (`FOR UPDATE NOWAIT`) and another player's bid answers 201 meanwhile; then the write 2xx, the join 422, nothing registered); `::test_a_same_key_write_during_a_live_join_is_503_at_once[consent, preferences]` (the join holds the key: the write 503 at once; the join 201; the write's retry 422). The lock space: `tests/unit/test_idempotency_nowait.py` (both helpers send the same namespace and text; not granted → the 503, nothing after) |
| 4 | The join's and the bid's in-progress answers unchanged | no change in `app/modules/registrations` or `app/modules/bids`; `tests/concurrency/test_join_concurrency.py` (its join tests) and `tests/concurrency/test_bid_ceiling.py` (incl. `test_same_key_repeat_during_the_first_gets_its_decision`) passed in slow batch 1 |
| 5 (part) | No `x-pending` names B21e | `tests/contract/test_b17_v2_contract.py::test_no_b21e_mark_left` (and the root mark and the top-up 503 name B21h); B21h owns criterion 5 in full |
| — | Every keyed operation documents its 503 | `::test_every_keyed_route_documents_its_in_progress_503` (17 `KeyBusy`, the six with their own rule named, no unkeyed operation claims it) |
| — | B10 D5 under a held key | `::test_a_non_winner_is_403_before_the_key_even_while_it_is_held` (claim and callback: 403, never the 503) |

## 3. Runs
At the owner's word (27 Nov 2026): `make check` and the new and changed test files; `make gate` owed (§5). Slow runs
one session at a time with B21f (handshake: B21f ran its batch first, then mine; "starting" and "ended" sent each
way). On AC power, load 4–12 (other sessions' work).
- **`make check`** (`611d28f`): 3,970 passed, 1 skipped, 2,701 deselected, 3 xfailed in 72 s; ruff, mypy (changed
  files), import-linter (6 kept, 0 broken) clean. `python -m tools.timing_scan`: nothing found in the new tests.
- **Fast contract tests** after the contract fixes (`82871be`): `tests/contract` (not slow) all passed;
  `tools.contract_drift` OK (contract-keeper's run: 306 passed, 1 skipped, 3 xfailed).
- **Slow, batch 1** (`82871be`, 23 files: the new and rewritten tests, criterion 4's join and bid files, and the
  existing slow tests of every router changed: preferences, limits, break, support, claims, admin drops,
  lifecycle, claims, users, sessions revoke, rename, inbox, consent gate, users, rename races, claim concurrency,
  `test_b05_responses_match_contract.py`): **477 passed, 2 failed**:
  - `test_join_concurrency.py::test_admin_create_same_key_concurrent`: the stale test concurrency-clock found
    (MAJOR 1; it still expected five requests queued on a held key). Rewritten in `0bac28a`.
  - `test_admin_lifecycle_api.py::test_resume_needs_a_second_admin`: the resume's approval answered 503 from
    lifecycle's own guard (`lifecycle.clock_behind`, `behind_ms` 11: the database clock read 11 ms behind the pause
    just made, B21b's rule), not the key: a clock step in the container under load. B21e doesn't touch that path.
- **Slow, batch 2** (`0bac28a`, the five files changed after batch 1 started: `test_key_in_progress.py`,
  `test_admin_credit_races.py`, `test_review_fixes.py`, `test_join_concurrency.py`, `test_admin_lifecycle_api.py`):
  **83 passed** (the rewritten admin create race and the resume test included). The Mac had moved to battery
  power by then (no timing judged from it).
- **`make check`** (`0bac28a`, on battery): **3,956 passed**, 1 skipped, 2,702 deselected, 3 xfailed in 129 s (14
  fewer than on `611d28f`: the 15 parametrised `KeyBusy` cases became one completeness test); ruff, mypy (changed
  files), import-linter (6 kept, 0 broken) clean. `tools.contract_drift`: "contract drift: OK" (marks: B21h 1, no
  B21e). `tools.timing_scan`: exit 0.
- **After main's merge** (`d10b602`, B21f's lifecycle and migration 0020 in; on battery): `make check` **3,956
  passed**, 1 skipped, 2,712 deselected, 3 xfailed in 175 s, import-linter 6 kept; slow
  `test_key_in_progress.py` + `test_admin_lifecycle_api.py` (the approve goes through B21f's lifecycle) **61
  passed**.
- **The last commit** (`B21e report`): `lock_key`'s body back to main's (the lock text inline; the close's B13b
  MAJOR 3 point); `tests/unit/test_idempotency_nowait.py` 4 passed, ruff and mypy clean; `make check` on it: **3,956
  passed**, 1 skipped, 2,712 deselected, 3 xfailed in 68 s, import-linter 6 kept (on battery).

## 4. Reviews
The plan's panel, read-only, no slow runs (they ran while B21f's batch ran; contract-keeper ran the fast contract
tests). **No BLOCKER or MAJOR open.** Fixes in `82871be` (contract-keeper, security-privacy) and `0bac28a`
(concurrency-clock); no reviewer re-read them.
- **concurrency-clock** (on `611d28f`, re-checked on `82871be`) — 0 BLOCKER, 1 MAJOR, 1 MINOR, 9 NIT. Lock space,
  lock order (no cycle: the try-lock never waits; nothing holding a user or limits row waits for a user key), B12's
  busy-after-commit rule, the approve's 5 s transaction, hash collisions, the holder pattern and criterion 3's tests
  checked clean.
  - **MAJOR 1** `test_join_concurrency.py::test_admin_create_same_key_concurrent` not updated (five creates waiting
    on a held key) → **fixed**: while held, five 503s at once and no drop; after, one 201 and four replays.
  - MINOR 1 the join's wait behind a key another request uses (now more routes can hold it) wasn't in the contract →
    **fixed**: the conventions and the CHANGELOG say it (about 2 s at most, before the drop, then 422 or 503).
  - NIT 1 criterion 3's test runs inside the 2 s server window → **fixed** (said in its docstring; B13a D2); NIT 2 the
    cancelled first's 500 → **fixed** (500 or 503); NIT 3 `_cancel_waiting`'s filter → **fixed** (database,
    `pid <> pg_backend_pid()`); NIT 4 assertions that can't fail → **fixed** (the credit race's waiter count
    removed; the key-row count's comment says what it checks: nothing committed by the repeat); NIT 5 docs order →
    **fixed** (`idempotency.py` step 2, the users README); NIT 7 (`store()`'s net now unreachable, and a stale
    section comment) → the comment **fixed**, the net **left** (§6). NIT 6 (log the 503) → **left**: the join's `JOIN_IN_PROGRESS` isn't logged either; §6. NIT 8 ("about 2 s" for the approve) → no
    change: that bullet lists the mini-app's routes (2 s); the admin bullet names no bound. NIT 9 → B21h (with
    security NIT 4).
- **security-privacy** (on `611d28f`) — 0 BLOCKER, 0 MAJOR, 1 MINOR, 5 NIT. The 503 carries a fixed detail and no
  extra member, nothing is logged, the lock text holds the owner (no cross-owner signal), D5's order holds, the test
  credit still books once, the revoke is fine, the test data is synthetic.
  - MINOR 1 "its 503 says so" untrue for the two unbuilt keyed operations → **fixed** (with contract-keeper MINOR 3).
  - NIT 2 the CHANGELOG's "first six" → **fixed**; NIT 3 a test docstring → **fixed** (the test replaced); NIT 5 the
    admin desk's retry → **fixed** ("a 503 here doesn't mean the first failed: keep the key"); the optional D5 test
    → **added**. NIT 4 (the top-up's predictable new-orders text in the keys' lock space) and NIT 6 (auth's lock
    text must not hold the number or the raw key) → **B21h's spec**.
- **contract-keeper** (on `611d28f`) — 0 BLOCKER, 0 MAJOR, 4 MINOR, 9 NIT. The 15 operations' handlers take the
  helper; the keyed operations outside `KeyBusy` are right; a patch, nothing breaking (drop-frontend's problem
  mapping keeps the key on a 503); 020 stays accepted.
  - MINOR 1 the CHANGELOG's "first six" → **fixed**; MINOR 2 the B21h mark named the sign-in routes, which already
    answer 503 at once → **fixed** (the mark, the CHANGELOG, C28's comment and B21h's spec narrowed to the leave and
    the top-up); MINOR 3 the unbuilt postpone and photo consent → **fixed** (`KeyBusy` on both); MINOR 4 no
    completeness test → **fixed** (`test_every_keyed_route_documents_its_in_progress_503`).
  - NITs 5–13 → **fixed** (the CHANGELOG's summary line, one "Marks moved" section, "match on 503 + `INTERNAL`, not
    the detail", the backend pointer dropped, `KeyBusy`'s wording, the docstring, "Retires: nothing", B21h's leave
    gains a 503, "a resend after a lost answer may get this 503").

## 5. Gates not run, owed
At the owner's word (27 Nov 2026: no `make gate` / `make perf` / `make verify` for now):
- **`make gate`** — the selection (`make gate DRY=1` on `0bac28a`): 20 changed paths; slow tests **146 of 166 files,
  2,377 of 2,671 tests** (wide: `app/shared/idempotency.py` and the routers reach most of them through `ApiRig` /
  `PayRig`); **no perf path** ("perf: no perf path changed"), so no `make perf AB=main`.
- The gate's static steps not run here as such: `ruff format --check .` and mypy on everything (make check runs them
  on the changed files), bandit, pip-audit, `make golden` (no golden or generator change).

## 6. Deviations and follow-ups
- **Deviations from the plan:** the contract also gives `KeyBusy` to the two keyed operations not built yet (B25's
  postpone, B23c's photo consent: reviews), and documents the join's wait behind a key held by another route
  (concurrency MINOR 1). The B21h mark is narrowed to the leave and the top-up. A third existing test changed by
  design (`test_admin_create_same_key_concurrent`, missed by the plan). The admin create race and the D5 test were
  added after the plan.
- **Left:** the KeyBusy 503 isn't logged or counted (concurrency NIT 6; as the join's in-progress 503; §4 B12a);
  `store()`'s `ON CONFLICT` → 422 net is unreachable from the routes now (every writer holds the key; concurrency
  NIT 7's second half, kept as a net, no direct test; §4 B21h); the 57014 constant (§4 No task yet: its condition, a change to `app/shared/db.py`, isn't
  met, and one of its files is B21f's); ADR-018:221 still names `lock_key` for the test credit (B16a's "As built";
  left as written then, the module doc carries today's order).
- **Flake seen:** `test_admin_lifecycle_api.py::test_resume_needs_a_second_admin` (a container clock step: lifecycle's
  resume guard), for the owed loaded `make verify`.

## 7. Board changes for the merge
The project-lead's close (mode `close B21e`), returned as text: /pm applies it after the merge (`<M>` = B21e's merge
commit), **after B21f's own §6** (its anchors assume B21f's rows are in). It edited no file. Totals: BACKLOG +10 rows
(§1 +1; §2 +1, the 0.13.22 sync; §3 +2; §4 +6: `### B21h` ×3, B23c, B25, B12a), `### B21e`'s two rows removed (row 2
done here; row 1's rest moved to `### B21h`), 3 edited (§1 B20b, §3 B13b MAJOR 3, §4 the 57014 row). No new task
(B21h's spec was written here; the left NITs fold into B21h, B23c, B25, B12a).

**Merge message:** `Merge task/B21e: a repeat while its key's first request runs answers 503 at once on 17 keyed
paths (idempotency.lock_key_nowait; consent, preferences, limits and break take the key before their row), contract
0.13.22 (KeyBusy), no migration (make gate owed at the owner's word)`

**BACKLOG §1.** Append after B21f's row:
```
- [ ] **B21e** — reviews on `611d28f`: concurrency-clock 0 BLOCKER, 1 MAJOR, 1 MINOR, 9 NIT (re-checked on
  `82871be`); security-privacy 0, 0, 1 MINOR, 5 NIT; contract-keeper 0, 0, 4 MINOR, 9 NIT; ledger-money not on the
  panel (plan §5: the test credit still books once). Fixes `82871be` (contract-keeper MINOR 1–4, NITs 5–13;
  security MINOR 1, NITs 2, 3, 5, the optional D5 test) and `0bac28a` (concurrency MAJOR 1, MINOR 1, NITs 1–5, 7's
  comment). No reviewer re-read the fixes. Nothing served changed in behaviour; in the contract: `KeyBusy` on the two
  keyed operations not built yet (B25's postpone, B23c's photo consent), the join's wait behind a key another
  request holds written down (about 2 s, before the drop, then 422 or 503), the B21h mark narrowed to the leave and
  the top-up; the rest tests (the stale admin create race rewritten for the 503, a completeness test, the D5 test)
  and docs. Runs: `make check` 3,970 on `611d28f`; slow batch 1 (23 files) on `82871be` 477 passed, 2 failed (the
  stale test, fixed in `0bac28a`; the resume flake, §3); slow batch 2 (5 files) 83 passed and `make check` 3,956 on
  `0bac28a`; after main's merge (`d10b602`) `make check` 3,956 and two slow files 61 passed; on the report commit
  `make check` 3,956 (`lock_key`'s body back to main's); batch 2 and later ran on battery (no timing judged). Merged `<M>`;
  `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open. Left: concurrency NIT 6 (§4 B12a), the `store()`
  net (§4 B21h), NIT 9 with security NIT 4 and security NIT 6 (§4 B21h, in its spec), NIT 8 no change (that bullet
  lists the mini-app's 2 s routes)
```
One edit in §1: the B20b row's "a key reused on `/me/consent` or `/me/preferences` during a live join (pre-existing,
§4 B21e)" → "… (pre-existing, done in B21e, `<M>`)".

**BACKLOG §2.** Append after B22c's 0.13.21 row:
```
- [ ] drop-frontend syncs contract 0.13.22 (B21e, merged `<M>`, after B22c's 0.13.21; B21f changed no contract).
  Additive: no field, `ErrorCode` or golden change. **Mini-app:** a same-key repeat while the first still runs now
  answers 503 `INTERNAL` + `Retry-After: 1` at once (the shared `KeyBusy`), nothing changed or stored by it, the first
  goes on: `POST /me/consent`, `PATCH /me/preferences`, `PATCH /me/handle`, `POST /me/notifications/read`,
  `PUT /me/limits`, `POST /me/break`, `POST /support/cases`, the claim and the callback (B23c's photo consent once
  built). A resend after a lost answer may now get this 503 (the handle sheet's one resend included): keep the key,
  resend after `Retry-After`; match on 503 + `INTERNAL`, never on `detail`. Mocks: consent, preferences,
  notifications read, limits, break and admin create gain a 503. **Admin (V14):** the same on admin create, publish,
  pause / resume / cancel (request and approval), claims attempts and patch, test credit, sessions revoke; a 503
  there doesn't mean the first failed: keep the key (a fresh key books a second test credit); B25's postpone gets
  `KeyBusy` once built. Unchanged: bids (0.13.20), the sign-in and the sign-up; the join (its ~2 s wait behind a key
  another request of yours holds, then 422 or 503, now written down); the leave and the top-up until B21h. Marks
  table: the root row's task B21e → B21h, narrowed to the leave and the top-up; no B21e mark left. Request 020
  answered in part (item 1 on these routes): stays accepted until B21h. Deploy: any order, no migration. Told by
  /pm, 29 Nov 2026 — B21e report §1, CHANGELOG 0.13.22 — before the handle sheet or V14's desk retries on a 503
```

**BACKLOG §3.** Append after B21f's rows:
```
- [ ] **B21e** (merged `<M>`): `make gate` owed at the owner's word (27 Nov 2026). Selection (`make gate DRY=1` on
  `0bac28a`): 20 changed paths, 146 of 166 slow files, 2,377 of 2,671 slow tests (wide: `app/shared/idempotency.py`
  and the routers reach most slow tests through `ApiRig` / `PayRig`); "perf: no perf path changed". Run as
  `make gate DIFF=<M>^1..<M>`, or within the combined `make gate DIFF=c6e974d..<M>` (B21d, B20b, B21g, B22a, B21c,
  B22c, B21f, B21e). Ran instead: see B21e's §1 row. Conditions: AC power, `make dev` stopped, alone, never beside a
  perf run — B21e report §3, §5 — before the demo
```
Append after the "B22c, B13a: re-measure … `test_reminders_on_the_db_clock`" row:
```
- [ ] B21e: in the owed full `make verify` (B18's row, loaded), watch
  `tests/integration/test_admin_lifecycle_api.py::test_resume_needs_a_second_admin`: on `82871be`, at load 4–12, the
  resume's approval answered 503 `INTERNAL` from lifecycle's own guard (`lifecycle.clock_behind`, `behind_ms` 11: the
  database clock read 11 ms behind the pause just made, B21b's rule), a container clock step, not B21e's key. B21f's
  time floor (`8dfaf28`) changed the resume since (it passed on `0bac28a` and `d10b602`). If it fails again: the test
  retries the approval after `Retry-After`, as a client does; the guard stays — B21e report §3, §6 — with that
  verify, before the demo
```
Edit the B13b MAJOR 3 row: after "its report §4 says no perf path changed but doesn't quote MAJOR 3)" add "; B21e
changed `app/shared/idempotency.py` (which the join imports) but not `lock_key`'s code (its docstring only; the new
`lock_key_nowait` beside it), the users and limits routers take the key before their row, and nothing the bid
transaction runs changed; its report §5 says no perf path changed".

**BACKLOG §4.**
- Delete `### B21e` and both its rows (row 2, the ticked live join's `store()`, done by B21e criterion 3; row 1's rest
  moves to `### B21h`).
- Add `### B21h` where `### B21e` was, before `### B21i`:
```
### B21h

- [ ] 020, rest — plan Appendix B, B21c's split, B21e plan §4 — B21h scope 1–4, criteria 1–4: the leave
  (`lock_key_nowait` and a `KeyBusy` 503; a bid-path perf path: `make perf AB=main`, after B21f's perf on main); the
  top-up create (D1, the owner's); auth's verify and sign-up (D2: a code check, a same-key test, their 503s' wording);
  the root `x-pending` gone (B21e criterion 5 in full); 020 answered in full
- [ ] Two lock-text rules — B21e concurrency-clock NIT 9, security-privacy NITs 4 and 6 — B21h scope 2 and 3: the
  top-up's new-orders slot (`lock_key(user, "topups")`) is a predictable text in the keys' lock space (a crafted
  colliding key could tell "a top-up is being created now"; not reachable while user ids stay private): give it a
  lock space of its own; if auth gains a lock, never build its text from the MSISDN or the raw key (use the
  server-secret hashes those routes keep)
- [ ] `store()`'s `ON CONFLICT` → 422 net is unreachable from the routes since B21e (every writer holds the key
  first) and has no direct test: add one, or a line saying why not — B21e concurrency-clock NIT 7 (left), report §6
  — optional, with B21h
```
- `### B23c`, append:
```
- [ ] `PUT /awards/{dropId}/photo-consent` takes `idempotency.lock_key_nowait` as its first lock, after the winner's
  unlocked 403 (B10 D5, as the claim does); its contract's `KeyBusy` 503 has said so since 0.13.22 and
  `test_every_keyed_route_documents_its_in_progress_503` already counts it; add the route to
  `tests/concurrency/test_key_in_progress.py`'s cases — B21e contract-keeper MINOR 3, plan §4 — B23c's route
```
- `### B25`, append:
```
- [ ] `POST /admin/drops/{dropId}/postpone` (the request and its approval) takes `lock_key_nowait` as its first lock,
  as the other admin actions have since B21e; its `KeyBusy` 503 is in the contract since 0.13.22; add it to
  `test_key_in_progress.py`'s cases — B21e contract-keeper MINOR 3, plan §4 — B25's route
```
- `### B12a`, append:
```
- [ ] The in-progress 503s are neither logged nor counted (`KeyBusy` since 0.13.22, and the join's
  `JOIN_IN_PROGRESS`): a metric by route, never carrying the key, so a client's resend storm or a stuck first request
  shows — B21e concurrency-clock NIT 6 (left), report §6 — with B12a's metrics, before the pilot
```
- `### No task yet`, the 57014 row: stays open (B21e didn't change `app/shared/db.py`); its tail "— the next task that
  changes `app/shared/db.py` (B21e, if its try-lock's 503 lands there)" → "— the next task that changes
  `app/shared/db.py`".

**README "## Next up"** (supersedes B21f's §6 README block):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 29 Nov 2026, main `<M>` (contract 0.13.22, migration head 0020). M1 left: B16b (the sender ID). M2: B20c
(B26b with V14). M3: B22b, B25 (V14); B23b, B23c.

- **In flight:** none
- **Next:** [B20c](B20c/spec.md) part 1 — safer play off: no limit or break checks, the two 409s, the marks (M, ~2 h
  + gates; perf). The spec is L: its `scope` splits off the production guard (B20d, proposed).
- **Then:** [B22b](B22b/spec.md) — Me, My drops, request 021 (perf); [B21h](B21h/spec.md) — 020 in full (auth's
  check now; the leave after B21f's perf on main; the top-up after D1).
- **Alongside, own session:** [B21i](B21i/spec.md) — S, `app/modules/invariants` only, no migration, contract or
  perf path; no file shared with B20c; its slow tests before or after B20c's gate and perf, never beside them.
- **Your asks:** restart `make dev` (0020); one quiet slot: `make gate DIFF=c6e974d..<M>`, then `make perf
  AB=788b43c` (unblocks B21h's leave); B21h's D1; rule 2, PRD wording; `endedAt` for a cancel; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: the gates B21d…B21e, perf B20b+B21g+B21c+B21f, the full verify, rule 2/11 and
  PRD wording, B27/B27b's `make dev`; staging: deploys, 0017, 0020; pilot: B18's A/B, B21a's knee, KYC; launch: B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.22 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22 the 503 at once, told 29 Nov 2026); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.
```

**The lead's next:** B20c part 1 (M, ~2 h + gates, perf), then B22b and B21h; B21i alongside. Its owner asks: merge
`task/B21e`; one quiet slot for `make gate DIFF=c6e974d..<M>` and `make perf AB=788b43c`; B21h's D1; restart
`make dev` (0020). It couldn't check request 020's status file (`make board` can't find drop-frontend from this
worktree).
