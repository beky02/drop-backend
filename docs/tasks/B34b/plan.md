# B34b plan — polls, part b: the vote and the voter's choice on `GET /me`

**auto-approved** (5 Dec 2026): `/task B34b auto`, started from /pm's session on the owner's "Yes, start B34"
(covering B34a and B34b). Plan questions take the recommended answers under the standing approval (27 Nov 2026):
no money moves, the contract change is additive, no protection is removed, no golden file changes, no long run.

Branch `task/B34b` from main `0fcc832` (B34a merged at `63d452f`: contract 0.13.43, migration head 0026). Contract
**0.13.44** (patch, additive). No migration was planned (B34a's 0026 holds every database rule: the vote guard, the
primary key, the composite key, the grants); **after the reviews, migration 0027** (D12: a grant tightened). No
golden file, flag, WS event or money change.

Sources: `docs/tasks/B34b/spec.md`, `docs/tasks/B34/spec.md` §3, §4, §6 and criteria 2, 3, 5, B34a's plan and
report, the project lead's scope brief (5 Dec 2026), `app/modules/polls/*`, `app/modules/users/router.py`,
migration 0026, the contract.

## 1. Acceptance criteria → tests

| Criterion | Test(s) |
|---|---|
| 2a. A second vote is 409 `ALREADY_VOTED` and changes nothing | `tests/integration/test_b34b_vote_api.py::test_a_second_vote_is_already_voted` (another key, the same and another option: 409, the row and the totals unchanged, nothing stored) |
| 2b. A replay with the same Idempotency-Key returns the first answer | `test_b34b_vote_api.py::test_a_replay_returns_the_stored_answer` (the stored 201 body, even after other votes moved the totals); `::test_the_key_with_another_request_is_422` (another option, another poll) |
| 2c. After `ends_at` by the database clock → 410 `POLL_CLOSED` (moved database times, no wait) | `test_b34b_vote_api.py::test_a_vote_after_the_end_is_poll_closed` (the poll's times moved as the superuser, B34a's `end_poll`; a repeated vote after the end is 410, not 409); `::test_a_vote_on_a_closed_poll_is_poll_closed` (the admin's close); `::test_the_guard_s_refusal_is_poll_closed` (the route's clock read made to say "open" while the end has passed by the real clock: the guard's 55000 → 410, never a 500) |
| 2d. Two concurrent first votes by one player leave exactly one row | `tests/concurrency/test_b34b_vote_races.py::test_two_first_votes_at_once_leave_one_row` (overlap forced on a holder's uncommitted vote, seen in `pg_locks`: one 201, one 409, one row) |
| (spec) a close against a vote | `test_b34b_vote_races.py::test_a_vote_meets_a_close_in_flight[commit, rollback]` (the vote waits on the poll row, then 410 or 201); B34a's `test_a_close_waits_for_a_vote_in_flight` stands |
| (spec) the same key while the first runs → 503 | `test_b34b_vote_races.py::test_a_repeat_while_the_first_runs_is_key_busy` |
| 3a. No current consent → 403 `CONSENT_REQUIRED` | `test_b34b_vote_api.py::test_consent_and_the_order_of_checks` (403 with a valid body; 422 for a bad body or key first: the order; nothing written) |
| 3b. A guest → 401; a suspended (or closed) account → 403 `FORBIDDEN` | `test_b34b_vote_api.py::test_guests_and_inactive_accounts` |
| (spec) the rate limit, the `/me/*` writes' bucket | `tests/integration/test_rate_limits.py::test_me_writes_over_limit[poll_vote]` (another `/me` write uses the one bucket up: 429, nothing written) |
| (spec) 404 unknown, DRAFT, set-aside DRAFT, OPEN before `opens_at`; 422 another poll's option | `test_b34b_vote_api.py::test_polls_players_never_saw_are_not_found`, `::test_an_option_of_another_poll_is_422`, `::test_bodies_are_exact` |
| (spec) the answer: `{poll, choice}`, as the public read shows it, `no-store` | `test_b34b_vote_api.py::test_a_vote_answers_the_poll_and_the_choice` (equal to a fresh `GET /polls/current` with a token; `Cache-Control: no-store`); `::test_a_slow_answer_read_is_busy` (the statement limit's 57014 → 503 + `Retry-After: 1`, nothing kept) |
| 5 (privacy). No answer or log names a voter's choice but their own `/me` and vote answer | `test_b34b_vote_api.py::test_no_log_line_or_audit_row_names_the_choice` (captured log lines of a vote carry neither the option id nor the label; no audit row); the public read and `GET /admin/polls` carry totals only (B34a's tests; `test_b34b_contract.py::test_choice_shapes_are_the_caller_s_own`); `drop_readonly` still reads neither `poll_votes` nor `idempotency_keys.request_hash` (B34a's `test_drop_readonly_never_reads_votes`, `test_b10_db_guards.py`) |
| 5 (`Me.openPollChoice`). The caller's choice for the open poll; null before a vote and with no open poll | `tests/integration/test_b34b_me_choice.py::test_open_poll_choice` (null with no poll, null before the vote, the choice after, another player's choice never; null once the poll ends by the database clock or is closed) and `::test_the_lookup_is_one_index_scan` (EXPLAIN: the primary key `(poll_id, user_id)` and `polls_one_open`) |
| 6. Contract drift passes; the CHANGELOG says what the mini-app sees | `tests/contract/test_b34b_contract.py` (fast: the operation, its responses, the two codes, `PollChoice`, `Me.openPollChoice`, the tag, the rate-limit sentence, the 0.13.44 entry and its sync note); `tests/contract/test_b34b_responses_match_contract.py` (every answer the vote gives, and `GET /me` with a choice, validates against the contract); `tests/contract/test_contract_valid.py::test_error_codes_match_contract`; `make openapi` |
| (core) the 404/410 decision | `tests/unit/core/test_polls.py::test_vote_refusal*` (tests first, 100 %); `tests/property/test_polls_props.py::test_vote_refusal_agrees_with_is_current` |
| (spec) the vote's nginx location | `tests/ingress/test_ingress.py` (the vote's exact path reaches the API, its near misses are the edge's 404s, no per-address limit) |
| (meta) the consent gate holds | `tests/meta/test_write_routes_gated.py` (a `CONSENT_IN_HANDLER` list: the vote takes a session, calls `require_consent(request, user)` in its handler; D1) |

## 2. Design decisions (recommended answers taken)

- **D1 The order of checks: the spec's, session → body and Idempotency-Key → consent → rate limit.** FastAPI runs
  every dependency before it validates the header and the body, so `ConsentedUserDep` (the project lead's (d), as
  `POST /me/notifications/read`) would check consent before the body. The vote takes `CurrentUserDep` and calls
  `require_consent(request, user)` as its handler's first line, then `enforce(…me_writes…)`, as
  `PATCH /me/preferences` does, the one `/me/*` write whose order the contract states. The meta test gains a
  `CONSENT_IN_HANDLER` list next to `CONSENT_BY_BODY`: a route that always needs consent but checks it in its
  handler; the meta test holds it to a session, no blanket gate, and the `require_consent(request, user)` call; the
  slow test proves the 403. Not a removed protection: every vote still needs the current consent.
- **D2 Status 201** for a new vote (a vote is created, as a bid's, a top-up's and a support case's 201); the stored
  201 on a replay. The shapes drop-frontend confirmed are unchanged (`{poll, choice}`); the status is said in the
  CHANGELOG and to their PM at the end.
- **D3 The rate limit: the `/me/*` writes' bucket** (`limits_of(request).me_writes`, one bucket per user), before
  any transaction. `app/shared/ratelimit.py` is unchanged. The contract's rate-limit sentence names the vote.
- **D4 One transaction, in this order:** `lock_key_nowait` (503 at once for a same-key repeat) → `replay` → the
  poll's row read **plainly** with the database clock (`db_now_ms` after it): `core.polls.vote_refusal` decides 404
  or 410 **before any lock**, so an ended poll's votes never lock it (B34a concurrency MINOR 2) → the row
  `FOR SHARE` (an admin's close takes `FOR UPDATE` and waits for the vote, or the vote sees the close) and the
  clock again, after the lock: the same function → the option must be one of the poll's (422 `VALIDATION`, `loc`
  `["body", "optionId"]`) → `INSERT … ON CONFLICT (poll_id, user_id) DO NOTHING` (nothing inserted → 409
  `ALREADY_VOTED`) → the statement limit (2 s, as the public read's) set **after** the insert → the poll's totals
  read → `store` the 201 → commit. No audit row (the audit log is permanent and the vote is private; as the inbox
  marks) and no `users` row lock (nothing on the account changes).
- **D5 `core.polls.vote_refusal(status, opened=, opens_at_ms=, ends_at_ms=, now_ms=)`** (pure, tests first):
  `NOT_FOUND` for a poll players never saw (a DRAFT; a DRAFT set aside: CLOSED with no `opened_at`); `POLL_CLOSED`
  for CLOSED, or OPEN from its `ends_at` on (`status_at`); `NOT_FOUND` for OPEN before its `opens_at` (not shown
  yet); else `None`. For an opened OPEN poll, `None` exactly when `is_current` (a property).
- **D6 Database errors on the insert:** 55000 (`guard_poll_vote`: only the clock can have moved since the route's
  check, with the row held `FOR SHARE`: a vote right at `ends_at`) → 410 `POLL_CLOSED`. It arrives as a
  `DBAPIError`, read with `sqlstate_of`. The guard runs before `ON CONFLICT`, so a repeated vote after the end is
  410, never 409. 23503 (the composite key: an option of another poll; options are frozen once a poll is OPEN, so
  the route's check decides first) → 422 as a backstop. Anything else is raised as before.
- **D7 The answer's poll is read by id** (the post-lock row, which never changes but for its status, with fresh
  totals), shaped by `public_poll`: the poll `GET /polls/current` shows, also for a vote that went in right before
  `ends_at` (where `current_poll()` could already say None). Its 57014 → 503 + `Retry-After: 1` in the route
  (nothing has committed; no global mapping, so `app/entrypoints/api.py` and the error handlers don't change).
  `no-store` (every non-shared answer is).
- **D8 The request hash** is `request_hash("POST", f"/polls/{poll_id}/votes", {"optionId": …})` (as bids put
  their drop in it): the key with another option or on another poll is 422.
- **D9 `Me.openPollChoice` `{pollId, optionId} | null`:** the caller's vote in the poll `GET /polls/current`
  shows (OPEN and inside its times by `clock_timestamp()`, one materialised reading), one statement in
  `polls.repo` joining that poll to `poll_votes` on its primary key `(poll_id, user_id)`. `users` reads it through
  `polls.interface.open_poll_choice` inside `GET /me`'s snapshot. Required in the contract (as 0.13.29's
  `Me.stats`). One schema `PollChoice` for it and the vote's `choice`.
- **D10 The vote's nginx location:** an exact regex, `^/v1/polls/<uuid>/votes$`, proxied, no per-address zone (it is
  authenticated and in the per-user `me_writes` bucket); its near misses stay the edge's 404s.
- **D11 Privacy:** no log line names the option (the vote logs nothing of its own; the request log has the path,
  with the poll id only); no audit row; the stored idempotent answer holds the voter's choice (rule 5 as written;
  B34a's security review: acceptable while `drop_readonly` reads neither `poll_votes` nor `request_hash`).

- **D12 (added after the reviews, 5 Dec 2026): migration `0027_keys_unread`** — security-privacy MINOR m1: since
  this task every vote stores a 201 in `idempotency_keys`, and `drop_readonly` still read its `user_id`,
  `status_code` and `created_at` (0007's payment-review grant): the voter and the time to the microsecond, matched
  with the live totals (a token or a query skips the shared copy), would name a choice made while no other vote
  lands in the same gap. Nothing that runs as `drop_readonly` reads the table (no query in `app/` or `tools/`, no
  runbook), so 0027 revokes the four columns (`REVOKE SELECT (…) ON idempotency_keys FROM drop_readonly`): a grant
  tightened, no protection removed, no lock on the table (a column REVOKE holds nothing on the relation: checked
  on Postgres 16), safe while drops run. The brief allowed 0027 "if one turns out to be needed". `idempotency_keys`
  is in `tools/selection.py` `BID_TABLES`, so `make gate` runs every perf test for it: owed (BACKLOG §3), as B34a's.

## 3. Files
- **Contract first:** `contracts/openapi.yaml` (0.13.44: `POST /polls/{pollId}/votes`; `PollChoice`;
  `Me.openPollChoice`; `ErrorCode` + `ALREADY_VOTED`, `POLL_CLOSED`; the `polls` tag; the rate-limit sentence),
  `contracts/CHANGELOG.md` (0.13.44 with drop-frontend's sync work: a new write and the first 410).
- `app/core/polls.py` (+ `vote_refusal`), `app/core/README.md`.
- `app/shared/errors.py` (+ the two codes).
- `app/modules/polls/{repo,service,router,interface}.py`, its README.
- `app/modules/users/{router,schemas}.py` (+ `openPollChoice`), the router's docstring.
- `infra/deploy/nginx/templates/drop-public.conf.template`, `infra/deploy/nginx/README.md`.
- `migrations/versions/0027_keys_unread.py` (D12), `tests/integration/test_b34b_migration.py`,
  `tests/integration/test_db_roles.py` (`idempotency_keys` → `NOT_READ`).
- Tests: `tests/unit/core/test_polls.py`, `tests/property/test_polls_props.py`,
  `tests/integration/test_b34b_vote_api.py` (new), `tests/integration/test_b34b_me_choice.py` (new),
  `tests/concurrency/test_b34b_vote_races.py` (new), `tests/contract/test_b34b_contract.py` (new),
  `tests/contract/test_b34b_responses_match_contract.py` (new), `tests/contract/test_b34a_contract.py` (its version
  pin), `tests/meta/test_write_routes_gated.py`, `tests/integration/test_rate_limits.py`,
  `tests/ingress/test_ingress.py`, `tests/_polls.py` (the vote helper).
- Docs: the polls README, `docs/postman` (no user collection exists: nothing), B34/B34b specs (the Done line goes
  in the report's §7).

## 4. The lead's brief: rows, gates, panel
- **Backlog rows taken:** §1 B34a "Not re-read: `9478c44`" (security NIT 1, the read's cap): security-privacy
  re-reads it with this diff (same file). §3 "a dev database migrated on `task/B34a` before `9c4800b`": not taken
  (this task uses only fresh Testcontainers databases; it stays for whoever smoke-tests on `make dev`'s database).
- **Gates (owner's standing rules):** `make check`; the task's own tests; the slow files it touches, by file
  (B34a's poll suites, the `GET /me` suites, `test_rate_limits.py`, `test_write_routes_gated.py`, the ingress rig);
  `make openapi`; `make golden` (no diff). **Owed (BACKLOG §3):** `make gate`. **No perf path in the code:** the
  router is already in `MODULE_ROUTERS` (`app/entrypoints/api.py` unchanged), the bucket is `me_writes`
  (`app/shared/ratelimit.py` unchanged), `shared_reads.py` passes POSTs untouched, no global error mapping. D12's
  migration names `idempotency_keys` (in `BID_TABLES`), so by B13d the gate runs every perf test for it: owed with
  B34a's every-perf-test row (any A/B on main after the merge covers both).
- **Review panel:** contract-keeper (the operation, two codes, a required `Me` field, the first 410, the sync note),
  concurrency-clock (410 by the database clock at both checks and the guard, the 55000 mapping, one vote under
  concurrency, a close against a vote, the statement limit after the insert), security-privacy (votes private,
  consent and D1's meta change, 401/403, the bucket, logs, the stored answer; plus the re-read of `9478c44`).
  Not ledger-money: no money moves.

## 5. Risks
- A vote at `ends_at` must be 410, never a 500 (D6: the 55000 is a `DBAPIError`; tested by making the route's clock
  read lag the real one).
- The answer read after `ends_at` must not be `poll: null` (D7).
- Share locks aren't fair (B34a MINOR 2): ended polls are answered before any lock; the fair-lock row stays in §4.
- `GET /me` gains one indexed statement (D9; EXPLAIN pinned).
- Import cycle: `users.schemas` → `polls.interface` → `polls.router` → `auth.interface` → `users.interface`
  (`users.service`, never `users.schemas`): none, checked by importing the app.

## 6. Doc conflicts
- **None between the PRD, TDD, ADRs and contract.** The TDD has no polls section (BACKLOG §4, the owner's).
- **B34 §4 vs B34b's spec (a refinement, not a conflict):** B34 §4 says "a CLOSED poll → 410"; B34b's spec (from
  B34a contract-keeper's look-ahead) answers a DRAFT set aside without opening (CLOSED, no `opened_at`) and an OPEN
  poll before its `opensAt` with 404: players never saw either. The contract follows B34b's spec, the later and
  narrower of the two, and says so.
- **"The `/me/*` writes' order" (noted, D1):** the specs call session → body and key → consent → rate limit the
  `/me/*` writes' order; the contract states an order only for `PATCH /me/preferences`, and the other `/me/*`
  writes (`ConsentedUserDep`) check consent before the body. No document disagrees with the vote's order; the vote
  follows the spec and its contract text states the order.

## 7. Owner decisions
None open. D1–D11 are design points under the standing approval.
