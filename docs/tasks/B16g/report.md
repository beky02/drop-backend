# B16g report — a 30-second retry for a lost refresh answer

Branch `task/B16g`, cut from main `81e8842` (contract 0.13.36, migration head 0024), in worktree
`practical-bartik-ce2191`. /pm started it (`/task B16g auto`), and the owner confirmed directly in /pm's session
("Start both", 3 Dec 2026). Summary:
- **Contract 0.13.37** (patch, descriptions only).
- **No migration:** head stays 0024, and 0025 stays with B12e.
- No golden file, `ErrorCode`, flag or WS event.
- Not pushed, not merged. The shared dev database was not touched (Testcontainers only).

## 1. What changed

- **The rule** (plan §1). A used refresh token P is treated as a **lost-answer retry** only when all of these hold:
  - P is sent again within `REFRESH_RETRY_WINDOW_S` of its rotation (strict);
  - the token N that rotation issued is still unused;
  - the session is live and under its maximum age;
  - the user is ACTIVE.

  The retry replaces N and answers a fresh pair from the same session, once per rotation. Everything else is reuse,
  as before: the session is revoked, the audit row is written, the transaction commits, then 401.
- **`app/core/refresh.py`** (new, pure, 100 % covered): `retry_successor(rotated_at=, others=, now=, window_s=)`.
  `TokenTimes` is the protocol it reads; the caller's row type passes through. `MAX_RETRY_WINDOW_S` is 60.
- **`app/shared/config.py`:** `refresh_retry_window_s` defaults to 30, bounded 0..60. 0 is the strict rule.
- **`app/modules/auth/repo.py`:**
  - `CandidateRow`;
  - `lock_retry_candidates`: the session's other tokens that are unused or have `used_at = P.used_at`, in id order,
    `FOR NO KEY UPDATE`;
  - `mark_token_replaced`: `used_at = issued_at`, which fails if the row isn't unused.
- **`app/modules/auth/service.py`:**
  - `_locked`: session → token → candidates, then `now` (rule 2);
  - `_active`: max age and user status, without revoking;
  - `_new_token`;
  - `refresh` takes the retry branch, outcome `LOST_ANSWER_RETRY`;
  - `logout` takes the window branch: `LOGOUT`, with log outcome `LOGOUT_IN_RETRY_WINDOW`;
  - `_audit_retry` writes `auth.refresh_retried` after the commit, in its own transaction.
  - The info line `auth.refresh_retried` carries the same ids as the audit row.
- **`app/modules/auth/router.py`:** comments only (a used token is never limited; the cap bounds what it mints).
- **Contract 0.13.37:**
  - the Sessions rule in the info description: still single-flight; on a lost answer, retry once at once with the
    same token and keep the retry's answer; a timeout of 10–15 s; one retry per rotation; on 401, log in again;
  - the rate-limit line;
  - `POST /auth/refresh`: a new description, plus the 200 and 401 text;
  - `POST /auth/logout`'s description;
  - CHANGELOG.
- **Docs:**
  - auth README: the refresh row, the reuse line, a B16g section;
  - core README: a row;
  - TDD §2.1 item 4: one sentence;
  - ADR-018: the status line, the web-view mitigation, and "As built · B16g".
- **Tests:**
  - new: `tests/integration/test_refresh_retry.py` (11), `tests/unit/core/test_refresh_retry.py` (15),
    `tests/unit/auth/test_phone_login_settings.py` (+2 tests, 7 cases), and two concurrency tests;
  - existing tests that now keep their strict intent by moving the rotation 31 s back (`tests/_api.py::age_refresh_tokens`),
    by pinning the window at 0, or by a second retry (§2);
  - three unit tests listed in `tests/meta/timed_in_verify.py` (data, fixed datetimes).

## 2. Criteria ↔ evidence

The slow files ran green on `292c2be`. The five that the review fixes reach ran green again on `4862e8a` (§3).

| Criterion (spec item 3, plan §3) | Evidence |
|---|---|
| Inside the window with an unused successor → 200, a fresh pair from the same session | `test_refresh_retry.py::test_lost_answer_retry_issues_a_fresh_pair`: the new access token works on `/me`; the new refresh token rotates; same session; B marked replaced; not revoked |
| The replaced successor counts as reuse (Q3) | `::test_replaced_successor_counts_as_reuse`: 401, `REUSE_DETECTED`, the retry's token and its access token dead, one reuse row |
| Outside the window → reuse, as today | `::test_retry_outside_the_window_is_reuse` (the rotation moved 31 s back) |
| A used successor → reuse | `::test_used_successor_is_reuse` |
| One retry per rotation (Q1) | `::test_second_retry_is_reuse`; `test_logout_api.py::test_logout_after_the_one_retry_is_reuse` |
| The retry's token has its own window and single retry | `::test_retried_token_has_its_own_window` (A's rotation 31 s old; C's retry 200; A then reuse) |
| The audit rows, ids only | `::test_lost_answer_retry_issues_a_fresh_pair`: one `auth.refresh_retried`, `entity_id` = the session, `actor_id` = the user, `data` = `{reason, replaced, issued}`; no token and no hash in it. `test_no_pii_in_logs.py::test_auth_flow_logs_contain_no_pii` (the retry added: its tokens never logged, the `auth.refresh_retried` line present) |
| The setting at 0 keeps today's behaviour | `::test_window_zero_keeps_the_strict_rule`; `test_auth_concurrency.py::test_two_concurrent_refreshes_same_token` and `::test_refresh_race_forced_on_the_session_lock` (at 0: `[200, 401]`, 5 revoked); unit `test_window_zero_is_todays_strict_rule` |
| Retry checks: max age and user status, without revoking | `::test_retry_of_an_inactive_account_is_refused_without_revoking` (and after reactivation the retry still stands), `::test_retry_past_the_session_max_age_is_refused` |
| The same-millisecond guard | `::test_two_rotations_in_one_millisecond_fall_back_to_reuse`; unit `test_a_second_candidate_is_reuse` |
| Other sessions untouched | `::test_retry_keeps_other_sessions_apart` |
| Logout with P inside the window → `LOGOUT` (Q2) | `test_logout_api.py::test_logout_with_the_previous_token_inside_the_window_is_a_logout` (no reuse or retry audit row) |
| Logout with P outside the window → reuse | `test_logout_api.py::test_logout_with_used_token_ends_family` (moved 31 s back; one reuse row) |
| Concurrency: the retry and the successor's use race; one wins, the other is reuse | `test_auth_concurrency.py::test_retry_races_the_successors_use` (3 rounds, both forced onto the session lock: `[200, 401]`, `REUSE_DETECTED`, the winner's token dead) |
| Concurrency: two refreshes of one token at the default window | `test_auth_concurrency.py::test_two_concurrent_refreshes_at_the_default_window` (`[200, 200]`, one live token among the two returned, session live) |
| The pure rule | `tests/unit/core/test_refresh_retry.py`: 15 tests, the property one at 500 examples under `make check`; `app/core/refresh.py` 100 % lines and branches |
| The setting's bounds | `tests/unit/auth/test_phone_login_settings.py::test_refresh_retry_window_bounds` (default 30; 0, 1, 30, 60), `::test_refresh_retry_window_out_of_bounds_is_refused` (-1, 61, 3600) |
| The existing strict tests keep their intent | `test_auth_api.py` (34), `test_gateway_sessions.py` (13; the reuse still closes sockets 4401), `test_rate_limits.py` (24; a used token is never limited), `contract/test_b04_responses_match_contract.py` (13; now checks the retry's 200 and the second retry's 401 against the contract) |
| Contract 0.13.37 | contract drift OK; `tests/unit/test_contract_version.py` and `tests/unit/test_contract_marks.py` in `make check` |

## 3. Runs (the owner's rule: no `make gate` / `make perf` / `make verify` for now)

On **battery** (67 %, discharging), load 3.7–9, 20 GiB free. Testcontainers only. Each slow file ran alone with
`-m "slow or not slow"`, one at a time, after telling B12d's session (it held its own batch until mine ended).

- **`make check`** on `292c2be`: 4946 passed, 1 skipped, and 1 failed: `tests/meta/test_b13_gate.py::test_timing_outside_perf_is_listed`.
  That test wanted the three new pure-arithmetic unit tests in `timed_in_verify.py`. They were listed (as data, no
  clock read), and then the B13 meta file, the unit core files and the unit auth files passed.
  After every review fix, **`make check` on `4862e8a`: green.** That run covered ruff, mypy on the changed files,
  4949 passed and 1 skipped (unit, property at 500 examples, golden, the B13 meta), and import-linter with 6
  contracts kept (1 m 37 s).
- **Static steps of the gate**, run one by one on `3f2e6af`: ruff check (clean), ruff format (clean, 1052 files),
  mypy over `app tools tests migrations/env.py` (686 files, no issue), import-linter (6 contracts kept), contract
  drift OK, `make golden` (no diff), bandit (no finding). pip-audit was not run (network).
- **Slow, by file, on `292c2be`** (all green, 150 tests):

  | File | Passed | Time |
  |---|---|---|
  | `tests/integration/test_refresh_retry.py` | 11 | 14 s |
  | `tests/integration/test_auth_api.py` | 34 | 23 s |
  | `tests/integration/test_logout_api.py` | 11 | 13 s |
  | `tests/concurrency/test_auth_concurrency.py` | 5 | 10 s |
  | `tests/integration/test_admin_sessions_revoke.py` | 26 | 24 s |
  | `tests/concurrency/test_session_revoke_races.py` | 4 | 8 s |
  | `tests/integration/test_no_pii_in_logs.py` | 9 | 21 s |
  | `tests/integration/test_gateway_sessions.py` | 13 | 21 s |
  | `tests/integration/test_rate_limits.py` | 24 | 18 s |
  | `tests/contract/test_b04_responses_match_contract.py` | 13 | 14 s |

  **Re-run after the review fixes, on `4862e8a`** (`-m "slow and not perf and not load and not chaos"`): all
  green, 72 tests:
  - `test_refresh_retry.py`: 11, 17 s;
  - `test_auth_concurrency.py`: 7, 23 s. Both forced orders and the forced two-retries test are new;
  - `test_logout_api.py`: 11, 17 s;
  - `test_no_pii_in_logs.py`: 9, 20 s;
  - `test_auth_api.py`: 34, 23 s.

  The other five files touch nothing the fixes changed: the log line's order, the clock-step rule, test-only
  helpers, and docs.
- **`make gate DRY=1`** (prints only): 25 changed paths; **slow: 150 of 189 files, 2,413 of 3,062 tests**
  (`app/modules/auth/*` reaches every test that signs in through `tests._api.ApiRig` or `tests._payments.PayRig`).
  **perf: no perf path changed.** `tests/_api.py` is code that 19 perf tests use, but none of them is run because no
  perf path changed.
- **Owed** (BACKLOG §3): `make gate` on the merge (`make gate DIFF=81e8842..<merge>`; about 30 min, on AC power,
  alone on the machine). No `make perf`: not a perf path (plan §7). No load or chaos run.

## 4. Reviews (the lead's panel: security-privacy, required; concurrency-clock; contract-keeper)

### contract-keeper: 1 MAJOR, 4 MINOR, 7 NIT, all fixed in `6a774d4` except NIT 12 (optional)

It agreed the bump is a patch and that the text matches `core.refresh` and `service.py`. Drift OK, 35 contract
unit tests and the fast `tests/contract` files green.
- **MAJOR 1:** the 500 convention still said "`POST /auth/refresh`: log in again", against the new Sessions rule.
  → It now reads "a lost answer, retry once at once"; the lost-answer list names this API's 500 too (a 500 can come
  after the commit).
- **MINOR 2:** "Generated types: no change" was wrong, because drop-frontend's `schema.d.ts` carries the descriptions.
  → It now reads "doc comments only", with the operations named and the marks unchanged.
- **MINOR 3:** "its token was replaced" is not always so. If the abandoned request reaches the server after the retry,
  the retry's token is the replaced one, and the next refresh is a false reuse.
  → The text now says "usually replaced", tells the client to abort the abandoned request, and says that case answers
  401 and the user logs in again (no worse than before).
- **MINOR 4:** the client timeout leaned on a window that wasn't promised.
  → The contract promises 30 s. A change is a contract patch, and 0 is the operators' off switch. `config.py`'s
  comment says so. The setting's bounds stay 0..60, as the spec has them.
- **MINOR 5:** two client cases were missing.
  → The client must hold the single-flight lock across the retry (another tab could use up the one retry). A 429 or
  503 with `Retry-After` on the retry is not a second lost answer.
- **NITs 6–10:** the new token slides as on any refresh; "the server can't send back…"; the CHANGELOG's house labels,
  "Admin: nothing" and a mocks line; logout's window stated exactly; "at once (once back online)".
- **NIT 11:** the plan's wording of the b04 test, fixed.
- **NIT 12:** optional, a line in `docs/v2-joint-plan.md`'s risk row. Left for /pm (a joint doc).

### security-privacy (required): no BLOCKER, no MAJOR; 2 MINOR fixed, NITs 1, 2, 4 and 5 fixed, NITs 3 and 6 left (`e7420e1`, `4862e8a`)

It reviewed `81e8842..6a774d4`. **Nothing loosens reuse detection beyond the approved rule, and nothing leaks a
secret.** It also checked a model of the logic: a script replays the candidate SQL and `retry_successor` against
an oracle of the rule over 240,000 random sequences (windows 0, 1, 30 and 60, with heavy same-millisecond
stepping). It found **0 violations**: no retry outside the rule, and the token replaced was always P's own
rotation child. About 9,000 cases were stricter than the rule; those are the same-millisecond fallbacks to reuse.
- **Upheld:**
  - the candidate set and the cap of one;
  - Q3;
  - the lock order and the clock;
  - B06 M1: at most one extra pair per rotation, and rotations are limited to 10 per minute per session;
  - audit and log content (ids only, the scrubber's keys);
  - the audit after the commit (no 500 or 503 after it);
  - the checks on the retry;
  - the contract after `6a774d4`.
- **MINOR 1:** the cost statement left four things out.
  → ADR-018 "As built · B16g" and plan §9 now state:
  - the takeover's bound: about 15 minutes for an active holder, up to the 90-day maximum for one who never
    refreshes again;
  - that detection is not guaranteed: the taker can log out first, or the session can reach its maximum age first;
  - the mirror case: the holder's refresh of a stolen current token, rotated first by the taker, is taken as the
    retry, and the taker's access token lives up to 15 minutes;
  - the window, by its name.

  §8 brings this to the owner.
- **MINOR 2:** the planned SQL pin test was missing.
  → `tests/unit/auth/test_refresh_retry_sql.py` now pins the candidates' statement (`FOR NO KEY UPDATE`, id order,
  the `used_at = :u` arm) and the replaced mark (`AND used_at IS NULL`).
- **NIT 1:** → the `auth.refresh_retried` line is logged before the audit write. The README names
  `used_at = issued_at` as the durable trace.
- **NIT 2:** → `core/refresh.py`, `repo.py` and the README now name why a replaced token sent in the rotation's own
  millisecond doesn't link: P is a second candidate, so that arm must stay.
- **NIT 5:** → `c_row.issued_at >= b_row.issued_at` (a same-millisecond retry is legal).
- **NIT 4:** → done in `4862e8a`, with concurrency-clock NIT 1: a DB clock stepped back behind the rotation is reuse
  (`rotated_at <= now`).
- **Left:**
  - NIT 3: a logout inside the window writes no audit row, only an info line (Q2 is approved; §6);
  - NIT 6: the retry's audit row could carry the client IP, after a privacy check (§6).

### concurrency-clock: no BLOCKER, no MAJOR; 2 MINOR fixed, NITs 1, 2, 3 and 6 fixed, NIT 4 done, NIT 5 partly (`4862e8a`)

**No deadlock and no lost update are possible.**
- **Lock order:** every token lock is taken under that session's NO KEY UPDATE lock. No other writer takes a
  session lock after a token lock, or a users lock after the session lock.
- **No lost update:** the replaced mark is guarded and checked by rowcount.
- **Snapshot:** under READ COMMITTED, each statement after the session lock sees the previous holder's commit.
- **The clock:**
  - `now` is read after all three locks;
  - the edge is strict;
  - the equality is exact (microsecond round trip);
  - no false link is possible, as traced for two rotations in one millisecond and for a retry in the rotation's
    own millisecond.
- **Races traced:**
  - two concurrent retries give `[200, 401]`;
  - retry vs logout: the session ends either way;
  - retry vs admin revoke: serialized, and T dies with the session.
- **Elsewhere:** the audit after the commit delays the 200 by at most about 2 s. `age_refresh_tokens` keeps every
  link, mark and CHECK.

Findings and fixes:
- **MINOR 1:** the race test almost surely ran only the "retry first" order (the used token skips the rate limit,
  so it reaches the lock first).
  → `_in_order_on_the_session` starts each request only once the ones before it wait on the row lock (Postgres
  grants in arrival order). `test_retry_races_the_successors_use[retry|successor]` asserts each order's winner,
  plus the retry audit count. **New:** `test_two_concurrent_retries_one_wins` (forced: `[200, 401]`, reuse).
- **MINOR 2:** the in-window tests depend on a server-side 30 s bound that the scanner can't see, and an entry for it
  would be "stale". Two tests (the same-millisecond guard, and "the replaced successor even inside the window")
  would pass without proving anything after a VM clock jump.
  → Both now assert `_window_open` (listed, kind `server`). Plan §7 is amended.
- **NIT 1** (with security NIT 4): a DB clock stepped back lengthened the window by the step.
  → `retry_successor` now requires `rotated_at <= now`, so a step falls back to the strict rule.
  `test_a_clock_stepped_back_behind_the_rotation_is_reuse` covers it, and the property test is now `0 <= elapsed <
  window`.
- **NIT 2:** the benign false alarm (an abandoned request that reaches the server after its retry) looks like theft.
  → ADR-018 has a line for support.
- **NIT 3:** stale lock-order lines in the auth README. → Fixed.
- **NIT 4:** the uncommitted fixes. → They landed in `e7420e1`.
- **NIT 5:** forced tests for a second retry, a logout and an admin revoke.
  → The two-retries test was added. Retry vs logout and retry vs admin revoke are traced as correct, but have no
  forced test (§6).
- **NIT 6:**
  → the `pg_locks` probe is filtered to the test database;
  → the PII test's name is corrected in the plan and the report;
  → the strict forced test's unfiltered probe, from before B16g, is left as it was.

## 5. Deviations from the plan, and decisions

- **No migration, one retry per rotation** (plan §1–§2, project-lead's design). A parent-link column would allow
  chains, but it would take 0025 from B12e. The equality link (`used_at = issued_at` of one `now`) together with the
  candidate set gives the cap of one, and makes every same-millisecond edge fall back to reuse.
- **The audit action is `auth.refresh_retried`** (the spec wrote `refresh.retried`; plan §8 item 2). Its `data` keys
  are `reason`, `replaced` and `issued`. A key such as `replacedTokenId` is refused by the audit's PII check
  (`redaction.is_sensitive_key`: "token").
- **The audit is best-effort after the commit**, like the reuse row (plan §8 item 4). If the audit lock is stuck,
  the row can be lost, but the retry never is. The loss is logged (`auth.retry_audit_failed`), and the info line
  `auth.refresh_retried` carries the same ids.
- **"Keep the retry's answer"** (plan §8 item 3). The spec said "the client keeps whichever answer arrives last".
  The contract tells the client to ignore a late first answer, because its token was replaced and sending it is
  reuse (Q3).
- **The exposure is stated precisely** (`db8c390`). Someone who sends a stolen copy inside the window holds the
  session until the real holder's next refresh, not only for 30 s. Before B16g the same copy was reuse at once. This
  follows from the approved rule and is not a further loosening, but the owner should see it: ADR-018 "As built ·
  B16g".
- **The machine ran on battery** throughout (67 %, load 3.7–9). None of the files run has a timing bound tighter
  than its guard. `make perf` wasn't due.

## 6. Follow-ups

1. **`make gate` owed** (BACKLOG §3): `make gate DIFF=81e8842..<merge>`, about 30 min, on AC power, alone on the
   machine. It selects 150 of 189 slow files and 2,413 tests; there is no perf path.
2. **drop-frontend F63 follow-up:** retry once on a lost answer under the 0.13.37 rule. That means a 10–15 s
   timeout, holding the Web Lock across the retry, aborting the abandoned request, and treating a 429/503 on the
   retry as not lost. Its refresh mock needs the one retry inside the window (contract-keeper NIT 8). drop-frontend's
   PM (its "Product management" session) was told the rule and the version on 3 Dec 2026, before the merge;
   /pm tells it again after.
3. **Optional, security NIT 6:** the retry's audit row could carry the client IP. A retry from another network than
   the rotation is the main sign of theft. This needs a privacy check first (rule 11, `audit.write(ip=)`).
4. **Optional, security NIT 3:** an audit row, or a warning, for a logout inside the window. Under Q2 it writes only
   an info line, so a stolen P used inside the window to log the victim out leaves no row.
5. **Optional, concurrency NIT 5:** forced race tests for a retry against a logout and against support's revoke,
   the latter asserting `revoked_at >= max(issued_at)` as B16d's tests do.
6. **Optional, contract-keeper NIT 12:** `docs/v2-joint-plan.md`'s risk row on reuse detection could say "(one
   lost-answer retry within 30 s, B16g)". That is a joint doc, so it is left for /pm.
7. **Runbook:** for an operator, `REFRESH_RETRY_WINDOW_S` other than 30 or 0 is a contract patch first (the
   contract promises 30 s). It can go in the Render runbook's env list when B28's runbook is next touched.

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B16g`), as text for /pm's board commit; it edited no file. **Amended by the task
session:** the two drift points it named in this report (§6 item 2's dangling "§9", and §6 item 7 vs §8 on a window of
0) are fixed (0 needs no contract patch: the contract names it the operators' off switch), so E2's last row drops its
"differ" note; E5's contract-keeper commit is `db8c390` (the head when it was launched; the contract text unchanged
since `2532e12`). Write B16g's merge sha for `<merge>`. BACKLOG line numbers are for main `81e8842` (2,408 lines),
bottom-up; the branch touches neither BACKLOG, README nor B16g's spec.

```
BACKLOG: +8 rows (§1 B16g; §2 drop-frontend's 0.13.37 sync and F63 follow-up; §3 B16g make gate; §4 No task yet ×5
  [security NIT 6's IP on the retry row, security NIT 3's logout row, concurrency NITs 5/6's forced races, contract
  NIT 12's joint-plan line, the window's env note]), 1 amended in place (§4 No task yet's eviction row: request 025
  arrived → B31a), 0 ticked, 0 removed, §1 row: yes, §3: make gate (DIFF=<merge>^1..<merge>, or the quiet slot's
  c6e974d..<merge>); no perf owed (no perf path)
NEW TASKS: none at the close (no BLOCKER or MAJOR open; every follow-up is optional or folds). B31a, the next pick,
  comes from drop-frontend's request 025, not from B16g; its spec is still to write.
```

### 7.1 B16g's spec: Status and Done lines

`docs/tasks/B16g/spec.md` keeps its Status paragraph (lines 3–7). Insert after line 7 ("… Started alongside B12d part
A (no shared file)."), before `**Depends on:** none …`:
```
Done: merged into main `<merge>` (3 Dec 2026). A used refresh token sent again within `REFRESH_RETRY_WINDOW_S` (30 s,
0..60, 0 = the strict rule) of its rotation, while the token that rotation issued is unused, the session live and
under its maximum age and the user ACTIVE, replaces that token and answers a fresh pair from the same session, once
per rotation (plan Q1); a logout with it inside the window is a plain `LOGOUT` (Q2); a replaced token sent later is
reuse (Q3); `auth.refresh_retried` (the spec's `refresh.retried`, plan §8 item 2) is audited after the commit, ids
only. Contract 0.13.37 (patch, descriptions only); no migration, golden, `ErrorCode`, flag, WS event or perf path.
`make gate` owed (BACKLOG §3).
```
The board counts B16g done once merged; after the merge B12h waits on B21j only. No Parked line.

### 7.2 BACKLOG edits, bottom-up, main `81e8842`

**E1. Line 2396** (the end of the §4 No task yet row "Evict a drop's shared copies when it changes"): replace
`— when their request arrives` with:
```
— their request 025 arrived 3 Dec 2026 (`../drop-frontend/docs/contract-requests/025-shared-copy-dropped-on-admin-change.md`:
  `requested_by: F64`, proposed, against 0.13.35; one sentence in the Cache-Control rule's shared-reads paragraph,
  no schema change; their smoke reads past the shared age meanwhile) — B31a (spec to write; the pick after B16g)
```
(When B31a's spec exists, move this row under a new `### B31a` heading.)

**E2. After line 2203** (the end of the `verify_code` row in ### No task yet, with the other auth rows), insert:
```
- [ ] Optional: the lost-answer retry's audit row (`auth.refresh_retried`) could carry the client IP: a retry from
  another network than the rotation's is the main sign of theft. Personal data (rule 11), so a privacy check first
  (`audit.write(ip=)`: what it keeps, for how long) — B16g security-privacy NIT 6, report §6 item 3 — the owner's
  call; the next task that changes `app/modules/auth/service.py`'s refresh
- [ ] Optional: a logout with the previous token inside the retry window (B16g Q2: `LOGOUT`) writes no audit row,
  only the info line (`LOGOUT_IN_RETRY_WINDOW`), so a stolen copy used inside the window to log the victim out
  leaves no row: an audit row or a warning — B16g security-privacy NIT 3, report §6 item 4 — the next task that
  changes `app/modules/auth/service.py`'s logout
- [ ] Optional: forced race tests for a retry against a logout and against support's revoke (the latter asserting
  `revoked_at >= max(issued_at)`, as B16d's tests do), ordered with `_in_order_on_the_session`
  (`tests/concurrency/test_auth_concurrency.py`); both traced correct by concurrency-clock, not tested. The same
  file's strict forced test (from before B16g) still probes `pg_locks` without the database filter — B16g
  concurrency-clock NIT 5 (partly done: the two-retries test) and NIT 6's rest, report §4, §6 item 5 — the next
  task that changes the refresh, the logout or the revoke
- [ ] Optional: `docs/v2-joint-plan.md`'s risk row "Refresh tokens in localStorage" (line 315) could add "(one
  lost-answer retry within 30 s, B16g)" after "reuse detection" — B16g contract-keeper NIT 12, report §6 item 6 —
  /pm, with drop-frontend's PM (a joint doc)
- [ ] `REFRESH_RETRY_WINDOW_S` (default 30, bounded 0..60) is in neither `render.yaml` nor render-staging.md, so the
  default applies. An operator note: a value other than 30 or 0 is a contract patch first (the contract promises
  30 s; 0, the strict rule, is "the operators' off switch", CHANGELOG 0.13.37) — B16g report §6 item 7, §8 — the
  next task that touches render-staging.md's environment notes
```

**E3. After line 1672** (the end of B12c's `_due_now` perf row, before B28's first-deploy row), insert:
```
- [ ] **B16g** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 (report §3): 25 changed
  paths, 150 of 189 slow files (2,413 of 3,062 slow tests: `app/modules/auth/*` reaches every test that signs in
  through `tests._api.ApiRig` or `tests._payments.PayRig`); no perf path (auth isn't one, plan §7; `tests/_api.py`'s
  new `age_refresh_tokens` is used by auth tests only), no migration. Ran instead: B16g's §1 row (on battery);
  pip-audit not run (network). Command: `make gate DIFF=<merge>^1..<merge>` (the report's `81e8842..<merge>` is the
  same range only if nothing, e.g. B12d, merged in between), or extend the quiet slot to `make gate
  DIFF=c6e974d..<merge>` with B12c's `EXTRA`. AC power, `make dev` stopped, alone, never beside B12d's gate — B16g
  report §3, §6 item 1 — before the demo (assumed, as the other gate rows)
```

**E4. After line 1025** (the end of the §2 row "drop-frontend syncs contract 0.13.36 …"), insert:
```
- [ ] drop-frontend syncs contract 0.13.37 (B16g, merged `<merge>`, after B26c's 0.13.36; a patch, descriptions only)
  and builds F63's follow-up: on a lost refresh answer (a timeout, a dropped connection, a gateway error without a
  problem body, or the API's 500 `INTERNAL`), retry `POST /auth/refresh` once, at once (once back online), with the
  same token, still holding the single-flight Web Lock, and keep the retry's answer; a 10–15 s timeout on the
  refresh (the 30 s window counts from the server's rotation); abort the abandoned request and ignore a late
  answer (its token was usually replaced; if it reached the server after the retry, the next refresh answers 401:
  log in again); a 429 or 503 with `Retry-After` on the retry is not a second loss (retry after the delay); a second
  loss in a row, or any 401, means log in again. `POST /auth/logout` with an old copy inside the window is a plain
  logout. **Mocks and fixtures** that treat every second use of a refresh token as reuse need the one retry inside
  the window (contract-keeper NIT 8). **Admin:** nothing (ADR-010 tokens). **Types and marks:** CHANGELOG's "Sync
  0.13.37" (doc comments only on `POST /auth/refresh` and `POST /auth/logout`; no mark added or removed: B21h 1,
  B23f 1 stay). **Deploy:** none on their side; until every API runs 0.13.37 (staging: after the next redeploy) a
  retry answers 401, as today. Told 3 Dec 2026 (their PM noted it word for word; built with their 0.13.36 sync
  after the merge) — B16g report §6 item 2, CHANGELOG 0.13.37 — before F63's follow-up ships
```

**E5. After line 591** (the end of B12c's §1 row, right before `## 2.`), insert:
```
- [ ] **B16g** — reviews: contract-keeper on `db8c390` (the head when launched; the contract text from `2532e12`)
  0 BLOCKER, 1 MAJOR, 4 MINOR, 7 NIT; security-privacy (required: a loosened protection) on `81e8842..6a774d4`
  0, 0, 2 MINOR, 6 NIT (its model of the rule: 240,000 random sequences, 0 violations); concurrency-clock on
  `6a774d4` with security's fixes uncommitted (its NIT 4) 0, 0, 2 MINOR, 6 NIT; ledger-money not on the panel (no
  money path). Fixes: `6a774d4` (contract MAJOR 1: refresh's 500 note is a lost answer; MINORs 2–5: doc comments in
  the sync line, "usually replaced" and the late-retry case, the window promised at 30 s, the single-flight lock
  held across the retry and a 429/503 on it not a second loss; NITs 6–11), inside security-privacy's range (it
  upheld the contract after it), not re-read by contract-keeper; `e7420e1` (security MINOR 1: the whole cost in
  ADR-018 "As built · B16g" and plan §9; MINOR 2: the SQL pin test; NITs 1, 2, 5), in concurrency-clock's tree, not
  re-read by security-privacy; `4862e8a` (concurrency MINOR 1: the race test forced in both orders and a forced
  two-retries test; MINOR 2: `_window_open` asserted, plan §7 amended; NIT 1 with security NIT 4: a clock stepped
  back behind the rotation is reuse; NITs 2, 3, 6), not re-read. Runs (on battery, load 3.7–9; Testcontainers
  only): `make check` on `292c2be` 4,946 passed, 1 skipped, 1 failed (the B13 meta, fixed by listing the three unit
  tests), on `4862e8a` 4,949 passed, 1 skipped; static steps on `3f2e6af` clean (pip-audit not run: network); slow
  by file: 10 auth files on `292c2be` (150 passed), the 5 the fixes reach on `4862e8a` (72 passed) (report §3).
  Merged `<merge>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open. Left (§4 No task yet): security
  NITs 3 and 6, concurrency NIT 5's logout and revoke legs and NIT 6's old probe, contract NIT 12
```

### 7.3 README "## Next up" (replace the whole section)

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 3 Dec 2026, main `<merge>` (contract 0.13.37, migration head 0024; 0025 kept for B12e). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c merged; V14 / F11 builds on it. M3: B23f (the
photo). B16g merged: a lost refresh answer gets one retry within 30 s (drop-frontend's F63 follow-up builds on it).
B12c's rest is B12d–B12h. Staging: live on Render since 1 Dec (B28); B25a, B30, B31, 0024, B26c, B12c and B16g wait
for one redeploy. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** [B12d](B12d/spec.md) part A — the first bid's deadline and `deadline_after` recomputed, in its own
  session (plan written). Its gate adds B12c's 7 fixture files with `EXTRA=` (BACKLOG §3). Part B later.
- **Next:** B31a (spec to write, from drop-frontend's request 025) — an admin's change to a drop evicts the API's shared
  copies of it (M assumed, ~2 h + gates; patch 0.13.38; `api.py`, `shared_reads.py`: `make perf AB=main`). The
  request arrived after the last pick; nothing else queued is free of an outside wait.
- **Then:** [B30a](B30a/spec.md) — the socket drops on staging, after the redeploy and drop-frontend's socket log;
  [B21j](B21j/spec.md) — the leave's in-progress rule, after D1 and the quiet slot's perf (0.13.39 if B31a goes
  first); [B12h](B12h/spec.md) — 503s in the contract, after B21j's bump.
- **Alongside, own session:** none beyond B12d part A (invariants only; B31a shares no file with it: `api.py`, the
  shared-read cache and the contract). Never two slow runs at once.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — needs your go for every
  perf test (0025); [B12f](B12f/spec.md) after it; [B12g](B12g/spec.md) — the timeout value, perf if it lands in
  `api.py`. [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
- **Your asks:** push main and redeploy staging for B29, B25a, B30, B31, B25d, B26c, B12c and B16g, between drops (none
  starting within 30 min), per BACKLOG §3's staging rows and render-staging.md's B25a, B30, 0024 and B26c notes:
  0024's pre-check `0 | 0 | 0` first; the worker first, nothing created until `engine_leader_acquired`; the API, then
  B31's curl check; the gateway, `/livez`; the Blueprint sync, the Postman re-import, old 6–8-phase or over-an-hour
  DRAFTs created again, the 6–8-phase query; then the invariants once (B12c). Then one live drop with drop-frontend
  logging its sockets (B30a). B21j's D1. One quiet slot: `make gate DIFF=c6e974d..<merge>` (EXTRA= B12c's 7 files;
  covers B16g's gate), then `make perf AB=788b43c` (B22g…B25d, B12c's two `_due_now` tests; B21j's leave waits on
  it). B31a's `make perf AB=main` (`api.py`): a run, or owed under your standing word. B18a's MINORs 3/4 (the revoke →
  B12e, the invariants → B12d). Test drops: `--start-in 20`, after the redeploy. The call-desk number
  (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media lives → B23f; `make sms-test
  STATUS_AFTER=20 LOCALE=am|om`; B16b's M1; wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`.
  FYI: B16g's full cost (ADR-018 "As built · B16g", report §8: a stolen old copy replayed inside 30 s holds the
  session until the holder's next refresh; `REFRESH_RETRY_WINDOW_S=0` turns the retry off); B12c's D1 (a dispute
  refund keeps its spend counted), `smsReminders`, the free-entry SMS line (M6). The gateway stays on the free plan
  ("B31 only", 3 Dec 2026); Render's edge caching stays off (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c, B27c, B12c and B16g, perf B20b…B20d, B26b, B22e, B16b,
  B22g, B23c, B23b, B25, B25a, B30, B31, B25d and B12c's two `_due_now` tests, the timed entries of B25 and B30, full
  verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om sends; staging: the smoke checklist
  (B28), the B25a…B16g redeploy (0024's pre-check, B31's curl check, the Postman re-import, the invariants once), the
  day-30 Postgres, 0017, 0020–0024 (`MEDIA_HOST` placeholder), break count; paid production: B20e, KYC,
  `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee (with B30's K), B18a's MINORs 3/4; launch: B12 (S3, S4 →
  B12f, S2, K), B16b's M1 share, the gate's old-row code (B25a, with `as_migrator_without`'s `STATUS_GUARD` users),
  the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after the redeploy (each
  replaced socket's rule, close code and time; pong gaps) → B30a; their sync of 0.13.33–0.13.37 (F59, if it hasn't
  started; 0.13.37 is F63's follow-up, the one refresh retry, BACKLOG §2; their 024 → `in-contract`; V14 / F11 builds
  on 0.13.36). Older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5; V5 → B21's deploy. Your admin UI design
  (§2) → V14's plan. AfroMessage's sender-name approval → production SMS. The media host (owner, ops) → B23f.
  drop-frontend's host and its /d/ forward → share links on staging.
```

### 7.4 The lead's picks and drift

```
NEXT: B31a — an admin's change to a drop (publish, postpone, cancel, pause, resume, start, close) evicts the API's
  shared copies of it (drop-frontend's 025, F64) · M (~2 h + gates; assumed from BACKLOG §4's "S–M": `api.py`,
  `shared_reads.py`, an API-side subscriber to the drops' outbox events, one contract sentence, patch 0.13.38; L if
  some of the seven changes write no outbox event today, not checked) · why: rule 2 (B30a waits on the redeploy and
  drop-frontend's log, B21j on the quiet slot's perf, B12h on B21j) and rule 3's exception (the request arrived after
  the last Next up; §4's row waited for it); rule 4 in part (drop-frontend's open request; no frontend task is
  blocked: their smoke reads past the 5 s) · start: the spec first (docs/tasks/B31a/spec.md, from 025 and §4's
  eviction row), then /task B31a; make perf AB=main required (api.py, B13)
THEN: 1. B30a — after the staging redeploy (now with B16g) and drop-frontend's socket log  2. B21j — after D1 (the
  owner's, at its plan gate) and the quiet slot's make perf AB=788b43c; 0.13.39 if B31a takes 0.13.38. B12h follows
  B21j's bump
ALONGSIDE: none new. B12d part A stays in its own session: invariants only, no shared file with B31a, no migration,
  no contract; B12d's gate and B31a's perf never at once
ASKS FOR THE OWNER (each takes minutes and unblocks something):
- the staging redeploy, now with B16g → B30a, drop-frontend's F63 follow-up on staging, B12c's invariants once
- B21j's D1 → B21j
- one quiet slot: make gate DIFF=c6e974d..<merge> (EXTRA= B12c's 7 files; covers B16g), then make perf AB=788b43c
  → B21j's leave, §3's gate and perf rows
- B31a's make perf AB=main: a run, or owed in §3 under your standing word → B31a's merge
- FYI: B16g's cost, ADR-018 "As built · B16g" (report §8); REFRESH_RETRY_WINDOW_S=0 if it changes your yes
DRIFT:
- README Next up: "Next: B16g" names finished work, and "Your asks: B16g: your direct yes …" has been stale since
  81e8842 ("Start both") → fixed by 7.3
- README "Waiting on others" ("their formal request for evicting a drop's shared copies (F64) → §4 No task yet") and
  §4's row ("when their request arrives"): it arrived as drop-frontend's 025 (proposed, requested_by F64) → fixed
  by E1 and 7.3. `make board` run from the worktree can't see drop-frontend (known: §4's tools/board.py row)
- B16g report §6 item 2's "§9" and §6 item 7 vs §8 on a window of 0 → fixed by the task session before the final
  commit (0 is the off switch, no patch)
- §3's ticked rows at main lines 1068, 1190, 1681, 1688, 1694 (the 28 Nov owed-run block and the B19a, B26a, B20a
  perf rows it ran; those tasks are merged) → remove at /pm's call (earlier closes kept them as AB=abbbabd's record)
```

## 8. For the owner

The rule you approved is built as written, at its tightest: one retry per rotation, and a replaced token counts as
reuse. Its full cost is now in ADR-018 "As built · B16g", per the security review:
- Someone who replays a stolen old copy inside the 30 s window holds the session until the real holder's next
  refresh. That is about 15 minutes for an active player, and up to the 90-day maximum for one who never opens the
  app again.
- They can log out first, so that no reuse alarm fires.
- The real holder's own refresh can be taken as the retry when someone stole and rotated the current token first.
  The thief's access token then lives up to 15 minutes.

Before B16g, each of these was caught at once. Nothing needs your answer for the merge. If any of this changes
your yes, `REFRESH_RETRY_WINDOW_S=0` turns the retry off with an environment change (no code deploy, no contract
patch: the contract names 0 as the operators' off switch); a client that retries then gets today's 401.
