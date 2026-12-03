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

### security-privacy (required): no BLOCKER, no MAJOR; 2 MINOR fixed, NITs 1, 2 and 5 fixed, NITs 3, 4 and 6 left (`e7420e1`)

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
- **Left:**
  - NIT 3: a logout inside the window writes no audit row, only an info line (Q2 is approved; §6);
  - NIT 4: no lower bound on a DB clock stepped back (documented in plan §9);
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
your yes, `REFRESH_RETRY_WINDOW_S=0` turns the retry off without a deploy of code. The contract then needs a patch
saying so.
