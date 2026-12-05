# B34a report — polls, part a: the tables, the admin routes and the shared read

Branch `task/B34a` from main `e1018fc` (contract 0.13.42, migration head 0025), in worktree `task-b34-d97156`,
started by /pm on the owner's "Yes, start B34" (5 Dec 2026). B34 was split at the plan gate (the lead's proposal,
drop-frontend's PM agreed): this is B34a; B34b (the vote, `Me.openPollChoice`) has its spec in
`docs/tasks/B34b/spec.md`. Ready to merge at the report's commit; /pm merges, applies §7 and starts B34b. Not merged,
not pushed. Contract **0.13.43** (patch, additive); migration **0026** (`polls`, `poll_options`, `poll_votes`); no
golden file, `ErrorCode`, flag or WS change; no money moves. Plan auto-approved under the owner's standing approval
(27 Nov 2026).

## 1. What changed
- **Contract 0.13.43:** `GET /polls/current` (public, `security: []`, tag `polls`): always 200 `{poll: Poll | null}`;
  `Poll` `{id, title, endsAt, totalVotes, options}`, `PollOption` `{id, label, votes, percent}` (2–6, in the poll's
  order; whole percent adding to 100 with votes, all 0 without). Admin (ADMIN, OPS; one admin; audited):
  `POST /admin/polls` (`AdminPollCreate`), `POST /admin/polls/{pollId}/open`, `POST /admin/polls/{pollId}/close`
  (Idempotency-Key, no body), `GET /admin/polls` (the 20 newest with totals; `AdminPoll`). Info rules: the
  `Cache-Control` rule names the sixth shared read (N = 30; "All six send `Vary`"; a copy may show a poll up to 30 s
  after its end or a close; "ignore it" names the poll), the admin roles sentence names polls (the list not
  audited). No ingress rate limit on the read, so no 429. CHANGELOG 0.13.43 says what the mini-app sees (nothing to
  build until B34b; send the read without the token) and what drop-frontend's mocks need to sync.
- **Migration 0026** (down_revision 0025): the three tables with their CHECKs (titles and labels 1–120 characters,
  one line; `opens_at < ends_at <= opens_at + 90 days`; times to the millisecond; the status/time pairs);
  `polls_one_open` (a unique index over the OPEN rows); `guard_poll` (born a DRAFT, never removed, title and times
  never change, DRAFT → OPEN only before `ends_at`, DRAFT/OPEN → CLOSED; it stamps `opened_at` and `closed_at` =
  the earlier of the clock and `ends_at`); `poll_options` insert-only, options only into a DRAFT
  (`guard_poll_option`); `poll_votes` insert-only with PRIMARY KEY (poll_id, user_id), the composite foreign key
  to `poll_options (poll_id, id)`, an index on (poll_id, option_id), and `guard_poll_vote` (OPEN and inside its
  times by `clock_timestamp()`, the poll row `FOR SHARE`, `created_at` stamped): B34b's backstops. No truncate on
  any of the three. Grants: `drop_app` SELECT, INSERT, and UPDATE (status) on `polls` only; `drop_readonly` reads
  nothing of `poll_votes`. The vote guard and `guard_poll` read the clock once, after the row's lock; the 90-day
  bound is 2,160 hours. 2 s `lock_timeout`, between drops; the downgrade refuses (23001) while a poll exists.
- **`app/core/polls.py`:** `percents` (largest remainder; ties to the larger count, then the earlier option),
  `status_at` / `is_current` (an OPEN poll is CLOSED from its end); 100 % lines and branches.
- **`app/modules/polls`** (new): `repo.py` (fixed statements; the current poll with one clock per statement; one
  grouped count per option), `service.py` (`current_poll`, `public_poll`, `create`, `open_poll` with the ended-OPEN
  close first and 23505 / 23514 → 409, `close_poll`, `newest`), `router.py` (`GET /polls/current`: two
  per-process caps of 2, the cache's own read apart from the rest, and a 2 s statement limit → 503),
  `interface.py`, `README.md`.
- **`app/modules/admin`:** `polls_router.py` (key lock → replay → `modules/polls` → store → audit last:
  `poll.created`, `poll.opened`, `poll.closed` with counts, times and statuses, no text); `AdminPollCreateIn`
  (`Name` rules for the title and labels, distinct labels by casefold, the time bounds at `[body, endsAt]`, times
  floored to the ms) and `admin_poll_out` in `schemas.py`; `router.py` includes it; README rows.
- **The HTTP stack:** `app/entrypoints/api.py` mounts `polls_router` (one import, one `MODULE_ROUTERS` entry);
  `app/shared/shared_reads.py` adds the `GET /polls/current` row (N = 30) and `/v1/polls` to `_PREFIXES`.
- **Ingress:** `location = /v1/polls/current` in the public nginx template, with no per-address limit (as
  `/v1/drops`); `infra/deploy/nginx/README.md` items 1 and 6 say so.
- **Docs:** `app/core/README.md`, the admin README, the new polls README, four poll requests in the staging Postman
  collection, B34's spec (the split line), B34a's spec, B34b's spec.
- **Tests:** see §2; registries updated (`tests/_db.py` `DATA_TABLES`, `test_db_roles.py`, `test_migrations.py`,
  `test_b31_contract.py`'s shared reads, `test_b17_v2_contract.py`'s keyed-route count 18 → 21, the shared-read
  tables in `test_shared_reads.py` / `test_api_headers.py`, the ingress paths).

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1a | With a poll OPEN, `GET /polls/current` shows its options, `totalVotes`, `endsAt` | `test_b34a_polls_api.py::test_current_shows_the_open_poll_with_its_totals` (in order, 0 → 3 → 6 votes), `::test_current_is_null_without_a_current_poll` (none, a DRAFT, OPEN before `opensAt`, OPEN past `endsAt` by the database clock, CLOSED: `poll: null`), `::test_end_time_is_iso_ms`, `::test_current_carries_nothing_personal` |
| 1b | Percentages add to 100 (a property test over many vote counts) | `tests/property/test_polls_props.py` (4 properties: sum 100 or all 0; each share its exact share floored or ceiled; more votes never a smaller share, 0 votes 0; deterministic; up to 10⁹ votes, 2–6 options; 500 examples in verify); `tests/unit/core/test_polls.py` (examples, both tie rules, bounds, types); the route: 34/33/33, 17/67/16, 17×4/16×2 |
| 1c | Shared token-less; the same answer with or without a token | `test_b34a_polls_api.py::test_current_is_the_same_with_or_without_a_token` (a user's, a bad and an admin token: same body, `no-store`; anonymous `public, max-age=0, s-maxage=30`; `Vary` both), `::test_current_is_served_from_the_shared_copy` (cache on, the test's clock: within 30 s the copy, `Age: 29`, a token read fresh), `::test_a_null_answer_is_shared_too`, `::test_the_read_is_capped_per_process` (two caps: a bypass flood never
takes the Home's read's slot), `::test_a_slow_read_is_503`; unit `test_api_headers.py` / `test_shared_reads.py` (the row, N = 30, other `/v1/polls*` paths never shared) |
| 4a | Admin creates, opens and closes a poll; every change audited | `test_b34a_admin_polls_api.py::test_create_open_close_and_results`, `::test_every_change_is_audited_without_text`, `::test_a_draft_is_set_aside`, `::test_open_and_close_refusals` (404, 409, 422; no refusal audited), `::test_create_replays_by_key`, `::test_open_and_close_replay_by_key`, `::test_create_validates_the_body` (14 cases with their `loc`), `::test_create_checks_the_times`, `::test_times_are_kept_to_the_millisecond`, `::test_roles` (FINANCE, SUPPORT, COMPLIANCE → 403), `::test_no_admin_token_is_401`, `::test_the_list_is_the_20_newest`; unit `test_admin_poll_schema.py` |
| 4b | Opening a second poll while one is OPEN is refused | `test_b34a_admin_polls_api.py::test_a_second_open_poll_is_refused`, `::test_open_closes_an_ended_poll_first` (no job: the ended poll is closed at its end and audited `ended: true`); `test_b34a_migration.py::test_one_open_poll_at_a_time`; `tests/concurrency/test_b34a_poll_races.py::test_two_opens_at_once_leave_one_open` (the overlap forced through a holder's uncommitted entry in `polls_one_open`, both requests seen waiting in `pg_locks`: one 200, one 409, one OPEN poll, one audit row, the loser stored nothing), `::test_an_open_racing_a_close_of_the_ended_poll_closes_it_once` |
| 5 (first sentence) | `poll_votes` refuses UPDATE and DELETE | `test_b34a_migration.py::test_options_and_votes_are_insert_only[poll_votes]` (UPDATE, DELETE, TRUNCATE: 42501 for the app, "append-only" for the owner); also `[poll_options]`, `::test_the_vote_guard`, `::test_one_vote_per_player`, `::test_an_option_of_another_poll_is_refused`, `::test_the_count_and_the_lookup_use_the_indexes`, `::test_drop_readonly_never_reads_votes`, `::test_the_app_updates_a_poll_s_status_only`, `::test_a_poll_s_birth_is_the_database_clock`; `test_db_roles.py` (the registries); B34b's backstop under concurrency: `test_b34a_poll_races.py::test_a_vote_waits_for_a_close_in_flight[commit, rollback]`, `::test_a_close_waits_for_a_vote_in_flight` |
| 6 | Contract drift passes; the CHANGELOG says what the mini-app sees | `tools.contract_drift`: OK (0 unimplemented); `tests/contract/test_b34a_contract.py` (the read, the schemas, the admin operations, the info rules, the CHANGELOG entry); `tests/contract/test_b34a_responses_match_contract.py` (every status the flows produce validates, 21 statuses seen; the request schema and the code agree on 16 bodies) |

## 3. Runs
(on AC power; load 3.5–12 during the day; 13 GiB free disk)
- `make check` on `3adda31`: **5,334 passed, 1 skipped**, ruff/format/mypy/import-linter clean (the run before it
  caught a stray YAML key and the keyed-route count; both fixed in `3adda31`). After the review fixes, on
  `9c4800b` (plus a docstring line): **5,337 passed, 1 skipped**, all steps clean; contract drift OK.
- After the fixes, by file: `test_b34a_migration.py`, `test_b34a_polls_api.py`, `test_b34a_admin_polls_api.py`,
  `test_b34a_poll_races.py` (5), `test_b34a_responses_match_contract.py`, `test_migrations.py`, `test_db_roles.py`,
  `test_b31_shared_reads.py`, `test_b10_db_guards.py`: **260 passed**; the ingress rig (same selection as below):
  **49 passed**.
- The task's slow files and their neighbours, by file (the owner's standing rule): **322 passed** —
  `test_b34a_migration.py` (38), `test_b34a_polls_api.py`, `test_b34a_admin_polls_api.py`,
  `test_b34a_poll_races.py`, `test_b34a_responses_match_contract.py`, `test_migrations.py`, `test_db_roles.py`,
  `test_b31_shared_reads.py`, `test_admin_products_api.py`, `test_b29_responses_match_contract.py`,
  `test_b33_migration.py`. Then `tests/meta/test_b13_gate.py`, `test_no_pii_in_logs.py`, `test_api_startup.py`,
  `test_config_api.py`: **82 passed**. The ingress rig (real nginx), `-k "poll or public_log_reads or
  everything_else or reach_the_api"`: **49 passed**.
- `app/core/polls.py`: 100 % lines and branches (after the fixes too). bandit clean; `make golden` no diff; full
  mypy (717 files) clean. Admin neighbours: `test_admin_auth.py`, `test_admin_drops_api.py`,
  `test_admin_users_api.py`, `test_admin_sessions_revoke.py` (171 passed), `test_admin_lifecycle_api.py`,
  `test_admin_postpone_api.py`, `test_admin_claims_api.py`, `test_b31a_drop_changes.py`, `test_b23a_winners_api.py`,
  `tests/meta/test_gates_catch_violations.py`: all passed.
- `make gate DRY=1` (prints only): every perf test (19) — `0026` references `users` (in `BID_TABLES`) and `api.py`
  is the HTTP stack — and a wide slow selection (the API suites through `tests/_api.py`).
- **Not run (owed, BACKLOG §3, the owner's standing word of 27 Nov 2026):** `make gate`; `make perf AB=main` on
  every perf test (`api.py` changed; `shared_reads.py`, the cache middleware, changed; 0026 references `users`);
  `make verify`.

## 4. Reviews
All three ran on `3adda31`, read-only and unloaded (no gate alongside); the fixes are `9c4800b`. No BLOCKER from
any of them.

**contract-keeper — 0 BLOCKER, 1 MAJOR, 4 MINOR, 8 NIT.** Drift OK; every route, status, code and header agrees
with the code.
- MAJOR 1 (fixed): the CHANGELOG called the sync types-only, but `GET /polls/current` is a new user-facing
  operation: drop-frontend's mocks fail typecheck until an area lists it, and `contract.test.ts` counts it. The
  Frontend bullet now names the area, its errors, the scenarios and the counts (41 → 42 operations, 230 → 231 coded
  scenarios: 231, not the review's 232, because the read's 429 left the contract with the ingress limit, below);
  pinned in `test_b34a_contract.py`.
- MINOR 2 (fixed): the roles sentence said the list was audited. MINOR 3 (fixed): the read's time limit had no test
  (`test_a_slow_read_is_503`). MINOR 4 (fixed): `infra/deploy/nginx/README.md` items 1 and 6. MINOR 5 = security M1.
- NITs: 6 (the "ignore it" sentence names the poll), 8 (`AdminPoll.title` bounds), 9 (the CHANGELOG's `PollId` and
  keys), 10 (the close's 409 text), 11 (a test's name), 12 (the contract's 20 and 90 days tied to the code) fixed; 7
  moot (the read is no longer a log read); 13 (long info lines) partly: the lines B34a lengthened are rewrapped.
- Its look-ahead for B34b (a set-aside DRAFT answers 404, `Me.openPollChoice` defined as the poll
  `GET /polls/current` shows, the `polls` tag text, 0.13.44's sync note) is in B34b's spec.

**security-privacy — 0 BLOCKER, 1 MAJOR, 3 MINOR, 3 NIT.**
- M1 (fixed): `drop_readonly` read `poll_votes.created_at` to the millisecond; matched with the
  `idempotency_keys` row B34b's vote stores in the same transaction (which `drop_readonly` reads with `user_id`),
  it would name the voter. 0026 now grants `drop_readonly` nothing on `poll_votes` (`NOT_READ`; a test tries every
  column and a count).
- m1 (fixed): a request with a token or any query skips the cache and took slots from the one cap the cache's
  refresh also needed: a bypass flood could 503 the Home's read for everyone. Two caps of 2 now (the storable read;
  the rest), the same pool share as the one cap of 4.
- m2 (fixed): the poll read shared `drop_log_reads` per address with the bid log and `/winners`; behind carrier
  NAT the Home's poll section would see 429s at 8 PM. It is now proxied without a per-address limit, as
  `/v1/drops` (the server's cache and caps protect the database); the contract's 429 for it and the rate-limit
  sentence's change are gone.
- m3 (fixed) = contract-keeper MINOR 3. n1 (fixed): `interval '2160 hours'`, not '90 days' (time-zone day
  arithmetic). n2 (fixed): look-alike labels (double spaces, a no-break space, fullwidth letters) are one label.
  n3 (fixed): B34b's spec named interface functions that don't exist.
- For B34b it judged the stored answer holding the voter's choice acceptable under rule 5 as written, while
  `drop_readonly` reads neither `poll_votes` nor `request_hash` (recorded in B34b's spec).

**concurrency-clock — 0 BLOCKER, 0 MAJOR, 6 MINOR, 6 NIT.** Lock order sound, no deadlock, open and close
serialised, the clock reads in the statements right, the migration's footprint small, the bid path untouched in
any way that matters.
- MINOR 1 (fixed): `guard_poll_vote` read the clock before its lock; a vote that waited on a close that rolled back
  could pass up to 2 s after the end. It now locks, then reads the clock once.
- MINOR 2 (documented, and B34b's design): row share locks aren't fair, so a stream of votes can keep a close or
  an open waiting past its 2 s `lock_timeout` (503, retry). Documented in 0026 and the README; B34b answers an
  ended poll's votes before any lock (its spec); fair advisory locks only past ~500 votes a second (a BACKLOG row:
  it would need a migration).
- MINOR 3 (fixed): `core.polls.is_current` ignored `opens_at`. MINOR 4 (B34b's spec): a 55000 from the insert is
  410, and a repeat after the end is 410, not 409. MINOR 5 (fixed): a test helper read the clock twice. MINOR 6
  (fixed): three concurrency tests for the vote's backstop and the open/close race.
- NITs fixed: one clock read per open for both checks; `guard_poll` reads the clock once and stamps `created_at`;
  0026's docstring says between drops; `drop_readonly` off `poll_votes`; a poll line in
  `docs/runbooks/db-clock-step.md`.

**Re-reads of the fixes (`9c4800b`), each by the same reviewer: every finding closed; no BLOCKER, MAJOR or open
MINOR.**
- security-privacy: all 7 closed. New NIT 1 (fixed, `9478c44`): the read decided "storable" from the raw query, the
  cache from its normalised key, so `?&` was the cache's no-query read but counted on the other cap; the router now
  asks `normal_query` as the cache does (tested). NIT 2 left: the caps' size is a constant (2), not a setting.
- contract-keeper: all 13 closed (the 41 → 42 / 230 → 231 counts checked against drop-frontend's 0.13.38 copy,
  with nothing user-facing added in 0.13.39–0.13.42; the 429's removal consistent and still additive). New MINOR
  (fixed): the contract's label rule said "ignoring case" while the code also ignores spacing and look-alike forms:
  both places and the CHANGELOG now say so, pinned. New NITs fixed: "per-process caps" (two) in the operation and
  the CHANGELOG; the CHANGELOG's long line rewrapped.
- concurrency-clock: all 12 closed (the three new race tests traced: each forces its overlap; no deadlock). New
  NITs fixed: B34b's spec sets the answer's statement limit after the insert and maps its 57014 to 503; the
  boundary tests use `timedelta(hours=2160)`; a bind parameter instead of an interpolated id; the dev-database note
  in §6. It reminded that the advisory-lock row is in §6/§7 for /pm, not in BACKLOG yet (by design: the board is
  /pm's at the merge).

## 5. Deviations from the plan
- **No ingress rate limit on `GET /polls/current`** (plan D11 said the public reads' per-address limit): security
  review m2, carrier NAT. Proxied like `/v1/drops`; no 429 in the contract.
- **`drop_readonly` reads nothing of `poll_votes`** (plan D8 said every column but `user_id`): security review M1.
- **Two caps of 2 on the read** (plan D3 said one cap of `PUBLIC_LOG_MAX_IN_FLIGHT`): security review m1.
- **The 90-day bound is 2,160 hours in the database** (security review n1); the schema's `timedelta(days=90)` is
  the same span.
- **`drop_app`'s update grant on `polls` is `status` only**, not (status, opened_at, closed_at) as plan D8 said:
  `guard_poll` stamps both times itself from the database clock, so the app never writes them (a tightening).
- **No `CHECK (opened_at < ends_at)`** in 0026: `guard_poll` already refuses opening at or past `ends_at`, and the
  CHECK would stop the tests from moving an open poll's end into the past (they do it as the superuser in replica
  mode, which skips triggers but not CHECKs). `closed_at <= ends_at` stays.
- The contract and the code went in one commit (`0edc7c3`) after the plan, not a contract commit first; the
  contract was edited first.

## 6. Follow-ups
- **Owed runs (BACKLOG §3):** `make gate` (DRY=1: every perf test, the wide slow selection) and `make perf
  AB=main` on every perf test (`api.py` mounts the router; `shared_reads.py`, the cache middleware, gains a row;
  0026 references `users`, in `BID_TABLES`); `make verify` at the owner's word.
- **B34b** (spec written: `docs/tasks/B34b/spec.md`): the vote, `ALREADY_VOTED` / `POLL_CLOSED`,
  `Me.openPollChoice`, the vote's nginx location; contract 0.13.44. F81 starts after it.
- **Doc conflict 1 (plan §8):** CLAUDE.md calls `api.py` "and its middlewares" a perf path; `tools/selection.py`
  `HTTP_STACK` leaves out `app/shared/shared_reads.py`. A BACKLOG row: add it there (or narrow CLAUDE.md's words).
- **The TDD has no polls section** (plan §8 item 3): the owner's to extend; B34's spec and the joint plan are the
  sources.
- **A BACKLOG row (concurrency review MINOR 2):** if votes ever pass ~500 a second, move the poll's row share
  locks to fair advisory locks (`pg_advisory_xact_lock_shared` for votes and the vote guard,
  `pg_advisory_xact_lock` for close and open's ended-poll close): it needs a migration (the guard is 0026's).
- **A dev database migrated on this branch before `9c4800b`** has 0026's first version (the vote guard reading the
  clock before its lock, `drop_readonly` reading three `poll_votes` columns): downgrade and upgrade 0026 there
  (clear `polls` first as the superuser: the downgrade refuses while a poll exists). Staging and main never had it.
- **Staging deploy:** migrate 0026 first, between drops, then the code (on 0025 `GET /polls/current` and the admin routes would
  fail with 42P01). 0026 creates tables only, but its `REFERENCES users` takes a brief lock on `users` (2 s
  `lock_timeout`) that the join's first-time entry-fee tick would queue behind: apply it between drops (0026's
  docstring, concurrency review NIT 4). Re-import the Postman collection.

## 7. Board changes for the merge (for /pm's board commit)
(pending: the project lead's close)
