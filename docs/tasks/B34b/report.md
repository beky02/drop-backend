# B34b report — polls, part b: the vote and the voter's choice on `GET /me`

Branch `task/B34b` from main `0fcc832` (B34a merged at `63d452f`: contract 0.13.43, migration head 0026), in
worktree `task-b34b-1eb7a2`, started from /pm's session on the owner's "Yes, start B34" (5 Dec 2026, covering B34a
and B34b). Plan auto-approved under the standing approval (27 Nov 2026). Contract **0.13.44** (patch, additive);
**migration 0027** (`drop_readonly` reads nothing of `idempotency_keys`: security review m1, plan D12; none was
planned); no golden file, flag, WS event or money change. Not merged, not pushed: /pm merges and applies §7. This task
doesn't touch `app/entrypoints/api.py` or a middleware.

## 1. What changed
- **Contract 0.13.44** (`73ba83e`): `POST /polls/{pollId}/votes` `{optionId}` (tag `polls`, Idempotency-Key, a
  session and the current consent) → **201** `{poll: Poll, choice: PollChoice}`; 401; 403 (`CONSENT_REQUIRED`,
  `FORBIDDEN`); 404 `NOT_FOUND` (unknown, or a poll players never saw: a DRAFT, one set aside unopened, OPEN before
  its `opensAt`); 409 `ALREADY_VOTED`; **410 `POLL_CLOSED`** (closed by staff or past `endsAt` by the server's
  clock: the contract's first 410); 422 `VALIDATION` (another poll's option, the body, the path, the key); 429 (the
  `/me/*` writes' bucket); 503 `KeyBusy`. The order of checks is `PATCH /me/preferences`' (session → body and key →
  consent → rate limit), then the replay, then 404 → 410 → 422 → 409. New schema `PollChoice {pollId, optionId}`;
  required `Me.openPollChoice` (`PollChoice | null`); `ErrorCode` + `ALREADY_VOTED`, `POLL_CLOSED`; the rate-limit
  rule and the `polls` tag name the vote; `GET /polls/current` points at it. CHANGELOG 0.13.44 spells out
  drop-frontend's sync (a new write: its area, 9 coded scenarios, NETWORK and LOST; the first 410; `ERROR_CODES`;
  `Me` fixtures).
- **`app/core/polls.py`:** `vote_refusal(status, opened=, opens_at_ms=, ends_at_ms=, now_ms=)` (tests first, 100 %):
  `NOT_FOUND` for a poll players never saw, `POLL_CLOSED` for one they saw end, None exactly when `is_current`.
- **The vote** (`app/modules/polls/router.py`, `service.py`, `repo.py`): `CurrentUserDep` →
  `require_consent(request, user)` as the handler's first statement (plan D1) → `enforce(me_writes)` → one
  transaction: `lock_key_nowait` → `replay` → the poll's row read plainly + `db_now_ms` → `vote_refusal` (404/410)
  **before any lock** → the row `FOR SHARE` + the clock again → the same rule → the option must be the poll's (422)
  → `INSERT … ON CONFLICT (poll_id, user_id) DO NOTHING` (nothing → 409; `guard_poll_vote`'s 55000 → 410; 23503 →
  422 as a backstop) → a 2 s statement limit, set after the insert → the totals read by id → the 201 stored. A
  57014 → 503 + `Retry-After: 1` in the route. No audit row, no log line of its own, no `users` row lock. The
  request hash names the poll.
- **`Me.openPollChoice`** (`app/modules/users/router.py`, `schemas.py`): `polls.interface.open_poll_choice`, one
  statement (`repo._OPEN_CHOICE`: one materialised `clock_timestamp()`, `polls_one_open`, `poll_votes_pkey`) in
  `GET /me`'s snapshot.
- **`app/shared/errors.py`:** the two codes.
- **Migration `0027_keys_unread`** (`5927ca5`, plan D12): `REVOKE SELECT (user_id, key, status_code, created_at) ON
  idempotency_keys FROM drop_readonly` (0007's grant, less 0011's `request_hash`): a vote's stored key row (the
  voter, the microsecond) can't be timed against the live totals. No lock on the table; downgrade grants them back.
- **nginx** (`infra/deploy/nginx/templates/drop-public.conf.template`, README items 1 and 6): an exact, anchored
  UUID location for the vote, proxied, no per-address zone.
- **Tests:** new `tests/integration/test_b34b_vote_api.py`, `tests/integration/test_b34b_me_choice.py`,
  `tests/concurrency/test_b34b_vote_races.py`, `tests/contract/test_b34b_contract.py`,
  `tests/contract/test_b34b_responses_match_contract.py`; changed: `tests/unit/core/test_polls.py`,
  `tests/property/test_polls_props.py`, `tests/meta/test_write_routes_gated.py` (`CONSENT_IN_HANDLER`, an AST check
  that the handler's first statement is the consent check), `tests/integration/test_rate_limits.py`,
  `tests/ingress/test_ingress.py`, `tests/integration/test_b34b_migration.py` (new: 0027) and
  `tests/integration/test_db_roles.py` (`idempotency_keys` → `NOT_READ`), `tests/_bidders.py` (`snapshot_counts`
  gains `poll_votes`), `tests/_polls.py`
  (`post_vote`), `tests/contract/test_b17_v2_contract.py` (keyed routes 21 → 22), `tests/contract/test_b34a_contract.py`
  (its version pin).
- **Docs:** `app/modules/polls/README.md`, `app/modules/users/README.md`, `app/core/README.md`,
  `app/modules/invariants/README.md` (0027), the plan (D12 added after the reviews).

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 2a | A second vote is 409 `ALREADY_VOTED` and changes nothing | `test_b34b_vote_api.py::test_a_second_vote_is_already_voted` (the same and another option, new keys: 409, the row, the totals and the stored keys unchanged) |
| 2b | A replay with the same Idempotency-Key returns the first answer | `::test_a_replay_returns_the_stored_answer` (the stored 201 after other votes moved the totals); `::test_the_key_with_another_request_is_422` (another option, another poll: 422; the replay of a 201 comes before the 410 of a closed poll) |
| 2c | A vote after `ends_at` by the database clock is 410 `POLL_CLOSED` (the database's times moved, no wait) | `::test_a_vote_after_the_end_is_poll_closed` (the end moved as the superuser; a new voter and a repeat both 410, not 409; with an admin's close held `FOR UPDATE` on the row, still answered at once: no lock for an ended poll); `::test_a_vote_on_a_closed_poll_is_poll_closed`; `::test_the_guard_s_refusal_is_poll_closed` (the route's clock read made to lag the database's: the insert runs, the guard's 55000 is 410, never a 500, nothing kept); unit `test_polls.py::test_vote_refusal` (14 cases), property `test_vote_refusal_agrees_with_is_current` |
| 2d | Two concurrent first votes by the same player leave exactly one row | `tests/concurrency/test_b34b_vote_races.py::test_two_first_votes_at_once_leave_one_row` (both requests seen waiting in `pg_locks` behind a holder's uncommitted vote; one 201, one 409, one row with the 201's choice) |
| — | A close against a vote; a same-key repeat | `test_b34b_vote_races.py::test_a_vote_meets_a_close_in_flight[commit]` (410) and `[rollback]` (201); B34a's `test_a_close_waits_for_a_vote_in_flight`; `::test_a_repeat_while_the_first_runs_is_key_busy` (503 `KEY_IN_PROGRESS` + `Retry-After: 1` at once, nothing written, then 201) |
| 3 | No consent → 403 `CONSENT_REQUIRED`; a guest → 401; a suspended account → 403 | `test_b34b_vote_api.py::test_consent_and_the_order_of_checks` (403 with a valid body; a bad body or a missing key is 422 first: plan D1's order); `::test_guests_and_inactive_accounts` (no token, a junk token, a guest with a bad body: 401; SUSPENDED and CLOSED: 403 `FORBIDDEN`); `tests/meta/test_write_routes_gated.py::test_routes_that_check_consent_in_the_handler_do_so_first` (an AST check: the handler's first statement is `require_consent(request, user)`) |
| — | The rate limit, the `/me/*` writes' bucket | `test_rate_limits.py::test_the_poll_vote_shares_the_me_writes_bucket` (both ways: 429 with nothing written, no vote, no key); `test_b34b_responses_match_contract.py::test_b34b_busy_answers_match_contract` (429 and 503 against the contract) |
| — | 404 and 422 | `test_b34b_vote_api.py::test_polls_players_never_saw_are_not_found` (unknown, DRAFT, set aside unopened, OPEN before `opensAt`; a non-UUID path 422), `::test_an_option_of_another_poll_is_422` (with its `loc`), `::test_bodies_are_exact` (7 bodies), `::test_the_idempotency_key_is_required` |
| — | The answer `{poll, choice}`, as the public read shows it | `::test_a_vote_answers_the_poll_and_the_choice` (equal to `GET /polls/current` with a token, the vote counted, `no-store`); `::test_a_slow_answer_read_is_busy` (a 1 ms statement limit on the totals' read: 503 + `Retry-After: 1`, nothing kept, the key's retry votes) |
| 5 (privacy) | No answer or log line names a voter's choice but their own `GET /me` and vote answer | `::test_no_log_line_or_audit_row_names_the_choice` (a vote, its replay, a 409, a 422, `/me`, a 410: no option id, label or `optionId` in the captured logs; no audit row); `test_b34b_contract.py::test_choice_shapes_are_the_caller_s_own` (nothing about a voter in `Poll`, `PollOption`, `AdminPoll`); `drop_readonly`'s grants unchanged (`test_b34a_migration.py::test_drop_readonly_never_reads_votes`, `test_b10_db_guards.py`: in the slow run) |
| 5 (`Me.openPollChoice`) | The caller's choice for the open poll; null before a vote and with no open poll | `tests/integration/test_b34b_me_choice.py::test_open_poll_choice` (null with no poll, with a DRAFT, before the vote; the choice after; never another player's; null from the end by the database clock, after a close; a new poll: null until voted); `::test_the_lookup_is_one_index_scan` (EXPLAIN: `polls_one_open` and `poll_votes_pkey`, no sequential scan) |
| 6 | Contract drift passes; the CHANGELOG says what the mini-app sees | `make openapi`: drift OK (0 unimplemented); `tests/contract/test_b34b_contract.py` (4: the operation and its codes per status as drop-frontend's test reads them, the schemas, the codes and info rules, the first 410, the CHANGELOG's sync note); `tests/contract/test_b34b_responses_match_contract.py` (every vote status validates: 201, replay, 401, 403 ×2, 404, 409, 410, 422, 429, 503; `GET /me` with and without a choice); `test_contract_valid.py::test_error_codes_match_contract`; `test_b17_v2_contract.py` (keyed routes 22) |

## 3. Runs
(on battery; load 7–13 from other sessions; 13 GiB free disk; Docker up; none of the task's tests is a timing test)
- `make check` on `dfbba13` + the keyed-route count (committed as `540b011`): **5,361 passed, 1 skipped**; ruff,
  format, mypy and import-linter (6 contracts kept) clean. The run before it found the count (`21 → 22`) and three
  long lines.
- After the review fixes, `make check` on `91033fc`: **5,361 passed, 1 skipped**, every step clean; and the slow
  files again with the migration and role suites 0027 reaches, on `91033fc`: **417 passed** (the list below plus
  `test_b34b_migration.py`, `test_b09_review_guards.py`, `test_migrations.py`). `712c93b` (the re-read NITs: a
  README, the meta test, a contract line's wrap): `make check` **5,361 passed, 1 skipped**, every step clean; meta and contract tests by file passed.
- Before the review fixes, the task's slow files and their neighbours, by file (the owner's standing rule), on
  `540b011`: **388 passed** —
  `test_b34b_vote_api.py` (21), `test_b34b_me_choice.py` (2), `test_b34b_vote_races.py` (4),
  `test_b34b_responses_match_contract.py` (2), `test_rate_limits.py`, `test_b34a_polls_api.py`,
  `test_b34a_admin_polls_api.py`, `test_b34a_migration.py`, `test_b34a_poll_races.py`,
  `test_b34a_responses_match_contract.py`, `test_me_fields_api.py`, `test_me_stats_api.py`,
  `test_preferences_api.py`, `test_b04_responses_match_contract.py`, `test_db_roles.py`, `test_b10_db_guards.py`,
  `test_no_pii_in_logs.py`, `test_b33_home_additions.py`.
- The ingress rig (real nginx), `-k "poll or vote or public_log_reads or everything_else or reach_the_api"`: **59
  passed** (the vote's exact path reaches the API in either case; 9 near misses are the edge's 404s).
- `app/core/polls.py`: 100 % lines and branches. `make openapi`: drift OK (on `712c93b` too). `make golden`: no diff.
  bandit (`app`, `tools`, as the gate runs it): clean. `tools.timing_scan`: no entry for the task's tests.
- **Not run (owed, BACKLOG §3, the owner's standing word):** `make gate` (0027 names `idempotency_keys`, in
  `BID_TABLES`: every perf test and a wide slow selection); `make perf AB=main` on every perf test (by B13d's rule
  for 0027 only: `app/entrypoints/api.py`, the middlewares, `app/shared/ratelimit.py`, `shared_reads.py` and
  `json_body.py` are unchanged, the router was already mounted and the bucket is `me_writes`); `make verify`. **This
  task doesn't touch `api.py` or a middleware.**

## 4. Reviews
All three ran on `540b011`, read-only (no gate alongside: only the slow files by file and `make check` ran while they
read). The fixes are `5927ca5` (migration 0027) and `91033fc`; each reviewer re-read its own fixes (below). No BLOCKER
or MAJOR from any of them.

**contract-keeper — 0 BLOCKER, 0 MAJOR, 3 MINOR, 7 NIT.** Code and contract agree on every route, status, code and
schema; drift OK; its copy of drop-frontend's code parser confirms the counts (operations 41 → 42 → 43, coded
scenarios 230 → 231 → 240, LOST 16 → 16 → 17).
- MINOR 1 (fixed): the 410 told F81 to re-read a shared copy that can still show the poll: now "final for this poll
  (it never reopens): hide its section now". MINOR 2 (fixed): a cached `Me.openPollChoice` may be from an earlier poll
  in the same session: "show it only when its `pollId` is the shown `Poll.id`"; the 409 says to read `GET /me` when
  the copy is null or for another poll. MINOR 3 (fixed): drop-frontend's "answers outside the contract" test builds
  URLs from `ids` without a `pollId` (`/polls//votes`): the sync note says so, with the `bodyFor` row.
- NITs fixed: the 404 text ("still open and before its `opensAt`"), "an option that isn't one of this poll's", the
  201 bullet out of the ordered list, the `GET /polls/current` sentence and `GET /me`'s summary named, the mock's
  replay print needs the poll id, the 201's totals may be ahead of the next shared read, `openPollChoice` next to
  `onboarding`. Left: `PollIdPath` defined twice (`admin/polls_router.py`, B34a's, and `polls/router.py`): a
  cleanup for `app/shared/schemas.py` (§6).

**concurrency-clock — 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT.** Rule 2 holds at all three checks (the floor of
`db_now_ms` can't change an answer: the poll's times are whole milliseconds); no lock cycle (key → poll row
`FOR SHARE` → insert; no drop, wallet, payment or audit lock; KEY SHARE on `users` is compatible with the bid path's
locks); the races behave (two first votes: one row; a close in flight: 410 or 201; a vote at `ends_at`: the guard's
410; BEFORE INSERT runs before ON CONFLICT, so a repeat after the end is 410); the tests are deterministic and need
no `timed_in_verify.py` entry.
- MINOR 1 (fixed): the close-in-flight test couldn't tell the route's re-check after the lock from the guard: it now
  spies `repo.insert_vote` and asserts no insert on a committed close.
- NITs fixed: 1 (the limit is set after the insert: call order asserted), 2 (a voter who voted while open meets the
  guard: 410, not 409), 3 (`Me.openPollChoice` at `GET /me`'s one clock reading: `:now` bound, no second clock), 4
  (23503 → 422 only for the composite option key, by name; the name pinned).

**security-privacy — 0 BLOCKER, 0 MAJOR, 1 MINOR, 6 NIT.** Votes are private (only the 201 and the voter's own
`/me`); nothing logged or audited per vote; the stored answer stays unreadable to `drop_readonly` (B34a's judgement
holds); D1 doesn't weaken the gate (nothing with side effects runs before `require_consent`; the 403 is proven);
the per-user bucket bounds abuse; the nginx regex is anchored and exact; input exact. **B34a's `9478c44` (the read's
cap follows the cache's normalised query) is right: BACKLOG §1's "not re-read" row can close.**
- m1 (fixed, **migration 0027**, plan D12): every vote now stores a 201 in `idempotency_keys`, and `drop_readonly`
  still read its `user_id`, `status_code` and `created_at` (0007): the voter and the microsecond, matched with the
  live totals (a token or a query skips the shared copy), would name a choice cast while no other vote lands in the
  same gap. Nothing that runs as `drop_readonly` reads the table, so 0027 revokes the four columns (no lock on the
  table: a column REVOKE holds nothing on the relation, checked on Postgres 16).
- NITs fixed: 1 (the meta test: the endpoint isn't wrapped, `require_consent` is the gate's own function, `user` is
  `CurrentUserDep`, one decorator), 2 (consent before the rate limit: three refused votes past a bucket of 2 stay
  403). NIT 6 was the uncommitted count (committed in `540b011`). Left (§6): NIT 3 (an encoded line feed after
  `votes` passes both the edge and Starlette to the same handler: add `%0a|%0d|%09` to both servers' refusal regex,
  a change for every path), NIT 4 (`_cap` passes its own empty parameter set instead of the cache entry's: B34a's
  code, equal today), NIT 5 (each vote recounts the poll: fine at 10,000, a perf test before ~100,000).

**Re-reads** (each reviewer, read-only, of its own fixes `540b011..91033fc`): every finding closed; **no BLOCKER,
MAJOR or MINOR open**. contract-keeper: its parser's counts unchanged (43 operations, 17 keyed writes, 240 coded
scenarios); one new cosmetic NIT (a 122-character contract line), fixed. concurrency-clock: the five fixes correct;
0027 takes no lock on the table; one new NIT (`app/modules/invariants/README.md` still listed `idempotency_keys` as
read by column), fixed. security-privacy: m1 closed by 0027 (nothing that runs as `drop_readonly` reads the table:
invariants, gateway, worker, live, tools, runbooks, infra grepped); NITs 1–2 closed; the same README NIT and an
optional one (check the `user` annotation as the object, `eval_str=True`), both fixed in `712c93b`.

## 5. Deviations
- **A migration** (0027) where the plan expected none: security review m1 (plan D12). The brief allowed 0027 "if
  one turns out to be needed"; a grant tightened, no protection removed, no lock on the table.
- **Status 201** for a new vote (plan D2): the spec said only "the answer is `{poll, choice}`"; drop-frontend's PM is
  told with the CHANGELOG version.
- **The consent check in the handler** (plan D1), not `ConsentedUserDep`: the spec's order (body and key before
  consent) can't be had from a dependency; the meta test gains `CONSENT_IN_HANDLER`.
- `tests/_bidders.py`' `snapshot_counts` gains `poll_votes` (a request can now write it), so every
  "nothing written" check also covers votes.

## 6. Follow-ups
- **Owed runs (BACKLOG §3):** `make gate` (0027 names `idempotency_keys`, in `BID_TABLES`: every perf test and a
  wide slow selection) and `make perf AB=main` on every perf test (by B13d's rule for 0027; the code touches no perf
  path; B34a's every-perf-test row and any A/B on main after the merge cover both); `make verify` at the owner's word.
- **Staging deploy:** after B34a's 0026, migrate 0027 (any time: no table lock; any order with the code), then the
  code. Check: `SELECT has_any_column_privilege('drop_readonly', 'idempotency_keys', 'SELECT')` is false; vote once
  with a session in Postman or the app, then `GET /v1/me` shows `openPollChoice`.
- **No-task-yet rows (BACKLOG §4):** the edge's refusal regex and an encoded control character (security NIT 3);
  `_cap` reading the cache entry's parameters (security NIT 4); the vote's recount past ~100,000 votes (security NIT
  5: a perf test at that size first; e.g. a per-process copy of the totals at most 1 s old plus the voter's own +1);
  `PollIdPath` in `app/shared/schemas.py` (contract-keeper NIT).
- **drop-frontend:** their sync of 0.13.44 for F81 (not types-only: a new write, the first 410, two codes, the `Me`
  field, the contract test's `ids`/`bodyFor`): told at the end (§8).
- **The TDD has no polls section** (B34a's row, BACKLOG §4): the owner's, now that both halves are built.

## 7. Board changes for the merge (for /pm's board commit)
The project lead's close (`project-lead`, mode close, text only, 5 Dec 2026): /pm applies it at the merge. This
session filled in the final `make check` (`712c93b`: 5,361 passed, 1 skipped) and checked the owner's "Yes, both" on
main (`c64420e`). `<merge>` is the merge commit. Main is at `c64420e` (README-only board commits after the branch
point, which this branch doesn't touch).

```
BACKLOG: +10 rows (§1 B34b; §2 drop-frontend's 0.13.44 sync; §3 B34b's gate, perf, staging deploy;
  §4 B12b ×1, No task yet ×3), 3 rows amended (§1 B34a: 9478c44 re-read; §2 0.13.43: the owner's yes;
  §4 the TDD polls row), 0 ticked, 0 removed, §1 row: yes,
  §3: make gate, make perf AB=main on every perf test, B34b's tests in the owed full make verify → before the demo;
  staging deploy with 0027 → at the next redeploy
NEW TASKS: none. No BLOCKER, MAJOR or MINOR is open; the four NITs left fold into B12b or wait for a trigger
```

### (a) README "## Next up" after the merge
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 5 Dec 2026, main `<merge>` (contract 0.13.44, migration head 0027). B34b merged: players vote in the open
poll and see their own choice on `GET /me`; polls are complete. Not on staging: B28b, B33, B34a and B34b wait for your
redeploy (staging has everything up to B28a, 4 Dec). M1 built: your AfroMessage test send left (B16b). M2: V14 / F11
builds on B26c. M3: B23f (the photo). Before paid production: B20e, P5, KYC.

- **In flight:** none
- **Next:** [B35](B35/spec.md) — Telegram sign-in, on your go (L, ~5–6 h + gates: split at its plan gate, the account
  and status first, then the bot and webhook; you create the bot before staging).
- **Then:** [B32](B32/spec.md) on your go (drop-frontend's request 026); [B21j](B21j/spec.md) after your D1;
  [B12h](B12h/spec.md) after B21j.
- **Alongside, own session:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks in the invariants
  (S–M): no migration, contract or perf path, no file B35 touches (assumed); its gate runs after B35's.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — your go for every perf
  test (it would cover B33's, B34a's and B34b's owed perf too); [B12f](B12f/spec.md) after it; [B12g](B12g/spec.md) —
  the timeout value; [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
- **Your asks:** (1) Staging redeploy with B28b, B33, B34a and B34b: between drops migrate 0025, 0026, then 0027, then
  the code; re-import the admin Postman collection. (2) Your go for B35 and for B32. (3) B21j's D1. (4) Staging: the
  gateway's Health Check Path `/livez`?; B25e's deploy steps; the 4 Dec checks. (5) A quiet slot for the owed gates and perf.
- **Owed before launch:** §3 — demo: the owed gates (B21d…B31a, B25d–e, B26c, B27c, B12c–d, B16g, B28a, B28b, B33,
  B34a, B34b) and perf (B20b…B31a, B25d–e, B28b, B33, B34a and B34b every test), the timed entries (B25, B30, B28b),
  full verify, rule 2/11, PRD; staging: the smoke checklist, the day-30 Postgres, 0017, 0020–0027; paid production:
  B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12.
- **Waiting on others:** drop-frontend: their sync of 0.13.39–0.13.42 (your yes given 5 Dec; at the start of F83,
  after F78) and of 0.13.43 with 0.13.44 at the start of F81, which can start now (your yes to both, 5 Dec; not
  types-only: the poll read and the vote need areas in their mocks); their next Vercel deploy after F83 waits on your
  staging redeploy; their 024 → `in-contract`; F75's merge. Your admin UI design → V14's plan. AfroMessage's sender
  name → production SMS. The media host → B23f.
```

### (b) BACKLOG rows
**§1, at the end of the section after B34a's row:**
```
- [ ] **B34b** — reviews on `540b011`, read-only (only `make check` and the slow files by file ran alongside):
  contract-keeper 0 BLOCKER, 0 MAJOR, 3 MINOR, 7 NIT; concurrency-clock 0, 0, 1 MINOR, 4 NIT; security-privacy 0, 0,
  1 MINOR, 6 NIT; ledger-money not on the panel (no money moves). Fixes `5927ca5` (security m1: migration 0027, plan
  D12) and `91033fc`, each re-read by its reviewer on `91033fc`: every MINOR closed, and the re-reads added NITs. Not
  re-read: `712c93b` (the re-reads' NITs: the invariants README names 0027, the meta test checks the annotation
  object, a contract line). Runs: `make check` on `540b011` 5,361 passed, 1 skipped; on `91033fc` 5,361 passed,
  1 skipped; on `712c93b` 5,361 passed, 1 skipped; slow and neighbours by file on `91033fc` 417 passed (21 files:
  migrations, db roles, B34a's poll suites, the /me suites, rate limits, no-PII logs); ingress rig 59 on `540b011`
  (template unchanged since); `app/core/polls.py` 100 %; contract drift OK; `make golden` no diff; bandit clean.
  Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER, MAJOR or MINOR open. Left: security
  NIT 3 (§4 B12b), security NITs 4 and 5, contract-keeper's `PollIdPath` NIT (§4 No task yet)
```
**§1, amend B34a's row:** change "Not re-read: `9478c44` (security NIT 1: … tested) and `b5407b2` (…)" to "Not
re-read: `b5407b2` (…). `9478c44` (security NIT 1: the read's cap follows the cache's normalised query) re-read by
B34b's security-privacy review on `540b011`: right." The row stays open: `b5407b2` is still not re-read.

**§2, after the 0.13.43 sync row:**
```
- [ ] drop-frontend syncs contract 0.13.44 (B34b, merged `<merge>`, after B34a's 0.13.43; additive; no contract-request
  file: the shapes their PM confirmed at B34a's plan gate, unchanged). The owner's yes, 5 Dec 2026 ("Yes, both"):
  0.13.43 and 0.13.44 together at the start of F81. **Not types-only:** `POST /polls/{pollId}/votes` is a new
  user-facing write (tag `polls`, Idempotency-Key): an area with an alias (e.g. `pollVote`), errors `{401:
  [UNAUTHENTICATED], 403: [CONSENT_REQUIRED, FORBIDDEN], 404: [NOT_FOUND], 409: [ALREADY_VOTED], 410: [POLL_CLOSED],
  422: [VALIDATION], 429: [RATE_LIMITED], 503: [INTERNAL]}`, a handler (201 `{poll, choice}`, one vote per user, the
  stored 201 on a replay; the replay print needs the poll id), the 9 coded scenarios, `pollVote:NETWORK` and
  `pollVote:LOST`; in `contract.test.ts` user-facing operations 42 → 43, coded scenarios 231 → 240, LOST 16 → 17, the
  writes-with-a-key list gains the vote, and the "answers outside the contract" test needs a `pollId` in `ids` and a
  `bodyFor` row `{optionId}` (else `/polls//votes`); **the contract's first 410** (check any hand-written status
  list); `ERROR_CODES` gains `ALREADY_VOTED`, `POLL_CLOSED`; every `Me` fixture gains `openPollChoice` (null by
  default). **Mini-app (F81):** the Home's vote section: a guest's tap → sign-in (401); no consent → the rules screen
  (403); 201 → write `poll` over the cached read and `choice` into `Me.openPollChoice`; show a cached choice only
  when its `pollId` is the shown `Poll.id`; 409 → the choice from `Me.openPollChoice` (read `GET /me` if null or for
  another poll); 410 → hide that poll's section at once (final). **Types and marks:** the path, `PollChoice`,
  `Me.openPollChoice`; marks unchanged. **Deploy:** the vote answers on staging only after the owner's redeploy with
  0026, 0027 and this server. /pm tells their PM at the merge — CHANGELOG 0.13.44, B34b report §1, §4 — F81 can build
```
**§2, amend the 0.13.43 row's last words:** "(the owner's yes so far covers 0.13.39–0.13.42)" → "(the owner's yes,
5 Dec 2026: synced with 0.13.44 at the start of F81)". This fixes drift: `7c6c3c3` and `c64420e` updated only README.

**§3, after B34a's dev-database row:**
```
- [ ] **B34b** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). Expected selection (B13d; DRY=1
  not run): every perf test (0027 names `idempotency_keys`, in `tools/selection.py` `BID_TABLES`) and a wide slow
  selection. Ran instead: §1's B34b row. Command: `make gate DIFF=<merge>^1..<merge>`, AC power, `make dev` stopped,
  alone. B34b's tests also run in the owed full `make verify` (B18's row, the owner's word) — B34b report §3, §6 —
  before the demo
- [ ] **B34b** (merged `<merge>`): `make perf AB=main` **owed by B13d alone**, every perf test: 0027 is a column REVOKE
  on `idempotency_keys` (in `BID_TABLES`); the code touches no perf path (`api.py`, its middlewares,
  `shared_reads.py`, `ratelimit.py`, `json_body.py` unchanged; the vote uses the `me_writes` bucket). **Reusing the
  A/B:** B34a's every-perf-test row, the quiet slot's `make perf AB=788b43c` or B12e's run, any of them on main after
  `<merge>`, covers it; a neutral result closes this row, otherwise `make perf AB=<merge>^1`. AC power, `make dev`
  stopped, alone, after the gate — B34b report §6 — before the demo
- [ ] **B34b at its staging deploy** (0.13.44, migration 0027): after B34a's 0026 (row above), migrate 0027 (a column
  REVOKE from `drop_readonly`: no lock on the table, safe while drops run, any order with the code), then the code.
  Check: `SELECT has_any_column_privilege('drop_readonly', 'idempotency_keys', 'SELECT')` is false; with a poll open,
  vote once with a session (Postman or the app): 201 `{poll, choice}`, then `GET /v1/me` shows `openPollChoice` —
  B34b report §6 — at the next redeploy, before drop-frontend tests F81's vote on staging
```
B34a's §3 row "A dev database migrated on `task/B34a` before `9c4800b`" stays unchanged.

**§4, under "### B12b":**
```
- [ ] An encoded control character in the path (`%0a`, `%0d`, `%09`, e.g. after `/votes`) passes both the edge's
  refusal regex (`infra/deploy/nginx/templates/drop-public.conf.template`, the `$request_uri` checks) and the API's
  (`app/entrypoints/api.py`) to the same handler: add them to both servers' refusal lists, with an ingress test.
  Harmless today (the same route answers), but it is a change for every path — B34b security-privacy NIT 3 (left),
  report §6 — with B12b's ingress work
```
**§4, under "### No task yet", after the fair-locks row:**
```
- [ ] The vote recounts the poll (`app/modules/polls/repo.py`, a `count(*)` per option) on every 201: fine at 10,000
  votes, untested near 100,000. A perf test at that size first; then, e.g., a per-process copy of the totals at most
  1 s old plus the voter's own +1 — B34b security-privacy NIT 5 (left), report §6 — if a poll nears ~100,000 votes
  or a load run shows the vote's 503s
- [ ] `_cap` (`app/modules/polls/router.py`) passes its own empty parameter set, not the cache entry's normalised
  parameters (B34a's code; equal today, since the read takes no query) — B34b security-privacy NIT 4 (left), report
  §6 — the next task that changes the poll read or `app/shared/shared_reads.py`
- [ ] `PollIdPath` is defined twice (`app/modules/polls/router.py`, `app/modules/admin/polls_router.py`): move it to
  `app/shared/schemas.py` — B34b contract-keeper NIT (left), report §4 — the next task that changes either router
```
**§4, amend the TDD polls row:** "best after B34b so it covers the vote too" → "both halves built (B34b merged
`<merge>`): the vote, `Me.openPollChoice` and the first 410 too".

**Ticks:** none (no BACKLOG row names work B34b did). **Removals:** none.

### (c) The spec's Done line
None, by convention: merged specs keep their Status line and `make board` works "done" out from git (B34a, B33,
B28b, B31a have none). If /pm wants one: `**Done:** merged into main `<merge>` (5 Dec 2026): contract 0.13.44,
migration 0027 (security review m1). `make gate`, `make perf AB=main` (every perf test, B13d) and the full `make
verify` owed (BACKLOG §3). B35 next, on the owner's go.`

### After the merge (the lead)
- **Next:** B35 — Telegram sign-in, on the owner's go (L, ~5–6 h + gates; split at its plan gate: the account,
  status, one-time codes and flag-off first, then the bot and webhook; a migration expected, 0028). `/task B35`.
- **Then:** B32 (the close and the cancel on the socket, drop-frontend's request 026) on the owner's go; B21j after
  its D1; B12h after B21j.
- **Alongside:** B12i criterion 1 (no file B35 touches, assumed; its gate after B35's).
- **Owner's asks:** (1) merge B34b; (2) the staging redeploy (0025, 0026, then 0027, then the code; re-import the
  admin Postman collection); (3) the go for B35 (and create the bot before staging) and for B32; (4) B21j's D1;
  (5) a quiet slot on AC power for the owed gates and perf.
- **For /pm:** tell drop-frontend's PM at the merge that 0.13.44 is merged (this session told them it is built, §8);
  apply the two drift fixes above (the §2 0.13.43 row's yes wording; the TDD row).

## 8. Peers
- **drop-frontend's PM** (session "Product management"): not messaged at the plan gate (no shape differed from what
  they confirmed); told at the end, after the review fixes: CHANGELOG 0.13.44, the vote's 201 `{poll, choice}` and
  its errors (the first 410, final: hide the section), `Me.openPollChoice` (check its `pollId`), the two codes, the
  sync work (area, 9 coded scenarios, NETWORK, LOST, the counts, `ids`/`bodyFor`, the replay print, `Me` fixtures),
  and that staging needs 0026 and 0027. Not merged yet: /pm tells them at the merge.
