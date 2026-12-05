# B34a plan — polls: the tables, the admin routes, the shared read

**auto-approved** (`/task B34 auto`, started by /pm on the owner's "Yes, start B34", 5 Dec 2026). The open choices
take the recommended answers under the owner's standing approval of 27 Nov 2026: no money moves, the contract change
is additive, no protection is removed, no golden file changes.

## 1. The split (B34 → B34a + B34b)
The project lead's close of B33 proposed it, drop-frontend's PM agreed, and the lead's scope confirmed it with four
adjustments, all taken:
- **B34a (here):** the `polls` module, migration `0026_polls` with all three tables and **every** database rule both
  halves need (B34b has no migration: the vote guard, the composite key and `poll_votes`' key land here), admin
  create / open / close / results, audited; the shared, token-less `GET /polls/current`; contract 0.13.43. B34's
  criteria 1, 4, 5's first sentence, 6.
- **B34b:** `POST /polls/{pollId}/votes`, `Me.openPollChoice`, `ALREADY_VOTED` and `POLL_CLOSED`; criteria 2, 3, 5's
  privacy sentences, 6; contract 0.13.44. Spec: `docs/tasks/B34b/spec.md` (Depends on: B34a).
- No new `ErrorCode` in B34a: 404 `NOT_FOUND`, 422 `VALIDATION` and 409 `INVALID_STATE` (as the drops' admin
  routes) cover it. If B34a ran long, the admin results read would move first (it didn't).

## 2. Acceptance criteria → tests

| Criterion | Test(s) |
|---|---|
| 1a. With a poll OPEN, `GET /polls/current` shows its options in order, `totalVotes`, `endsAt` | `tests/integration/test_b34a_polls_api.py::test_current_shows_the_open_poll_with_its_totals`, `::test_current_is_null_without_a_current_poll` (none, a DRAFT, CLOSED, OPEN before `opensAt`, OPEN past `endsAt` by the database clock) |
| 1b. Percentages add to 100 (property test over many vote counts) | `tests/property/test_polls_props.py` (4 properties, 500 examples in verify); `tests/unit/core/test_polls.py` (examples, ties, bounds); `test_b34a_polls_api.py::test_current_shows_the_open_poll_with_its_totals` (the route uses them) |
| 1c. Shared token-less; the same answer with or without a token | `test_b34a_polls_api.py::test_current_is_the_same_with_or_without_a_token` (same body; `s-maxage=30` without, `no-store` with; `Vary`), `::test_current_is_served_from_the_shared_copy` (a second anonymous read within N doesn't read the database); `tests/unit/test_shared_reads.py` and `tests/unit/test_api_headers.py` (the table gains `/v1/polls/current`, 30) |
| 4a. Admin creates, opens and closes a poll; every change audited | `tests/integration/test_b34a_admin_polls_api.py::test_create_open_close_and_results`, `::test_every_change_is_audited_without_text`, `::test_create_validates_the_body`, `::test_roles`, `::test_create_replays_by_key` |
| 4b. Opening a second poll while one is OPEN is refused | `test_b34a_admin_polls_api.py::test_a_second_open_poll_is_refused`, `::test_open_closes_an_ended_poll_first`; `tests/integration/test_b34a_migration.py::test_one_open_poll_at_a_time` (the index); `tests/concurrency/test_b34a_poll_races.py::test_two_opens_at_once_leave_one_open` |
| 5 (first sentence). `poll_votes` refuses UPDATE and DELETE | `test_b34a_migration.py::test_poll_votes_is_insert_only` (UPDATE, DELETE, TRUNCATE as the app and as the owner); also `::test_poll_options_is_insert_only`, `::test_the_vote_guard`, `::test_one_vote_per_player`, `::test_an_option_of_another_poll_is_refused` (B34b's backstops) |
| 6. Contract drift passes; CHANGELOG says what the mini-app sees | `make check`'s drift step / `tests/contract/test_b34a_contract.py` (operations, schemas, the rules' sentences), `tests/contract/test_b34a_responses_match_contract.py` (live answers against the schemas) |

## 3. Decisions (D), recommended answers taken
- **D1 Routes and shapes** (told to drop-frontend's PM at this gate):
  - `GET /polls/current`, public, tag `polls`: always **200 `{poll: Poll | null}`** (never 404/204: B31's rule makes
    errors `no-store`, so a 200 with null keeps "no poll" shared too).
  - `Poll`: `{id, title, endsAt, totalVotes, options}`; `PollOption`: `{id, label, votes, percent}`, in the poll's
    order (the array order is the position). `percent` is an integer 0–100; the options add to exactly 100 when
    `totalVotes` > 0, all 0 with none. `title` and `label` are one language (English default), like product names.
  - Admin (ADMIN, OPS; one admin; audited): `POST /admin/polls` (`AdminPollCreate` `{title, opensAt, endsAt, options:
    [{label}]}`, Idempotency-Key) → 201 `AdminPoll`; `POST /admin/polls/{pollId}/open` and `/close` (Idempotency-Key,
    no body) → 200 `AdminPoll`; `GET /admin/polls` → the 20 newest `AdminPoll`s, newest first (the results: totals per
    option; also how staff find a poll's id with no admin UI). `AdminPoll` = `Poll`'s members plus `status`,
    `opensAt`, `openedAt`, `closedAt`, `createdAt`.
- **D2 Cache age N = 30 s** (drop-frontend asked 30–60): the freshest totals and admin changes within their range,
  and one database read per 30 s per API process for every anonymous reader. A shared copy may show a poll up to
  30 s after its end or an admin's close (the vote decides by the database clock: B34b's 410). No eviction on an
  admin change (B31a's channel is for drops; 30 s is within what the app asked).
- **D3 Counting at 10,000 voters: one grouped count, served from the shared cache.** The read is one statement: the
  current poll by the partial index, its options, and each option's count by an index-only scan of
  `poll_votes (poll_id, option_id)`. No counter row: every vote of the 8 PM burst would update the same row (a hot
  row lock in the vote's transaction) and it would be a second copy of the truth. A request with an Authorization
  header isn't served from the cache (B31's rule), so the route has `/winners`' guards: a per-process cap on reads in
  flight (`PUBLIC_LOG_MAX_IN_FLIGHT` in size, made on the first read, so `api.py`'s startup doesn't change) and a
  statement time limit; over either, 503 + `Retry-After: 1`.
- **D4 Shares:** `core.polls.percents`, the largest remainder method; ties go to the larger count, then the earlier
  option, so the same counts always give the same shares. Pure, property-tested, no golden file (no clock, fee or
  limit maths; `tools/gen_golden.py` unchanged).
- **D5 Times and status, no job.** `opensAt` and `endsAt` are set at create; `open` makes a DRAFT OPEN (stamps
  `opened_at` by the database clock). The poll is current, shown and votable, while OPEN and
  `opens_at <= clock_timestamp() < ends_at`, so staff may open a poll ahead of its time. From `ends_at` on, the read
  and the vote treat it as closed (`core.polls.status_at`; `AdminPoll.status` shows CLOSED). **No status sweep**:
  nothing waits on the stored status but the one-OPEN index, so `open` first closes an ended OPEN poll in its own
  transaction (`closed_at` = its `ends_at`, audited `poll.closed` with `ended: true`). Every `closed_at` is
  `least(clock_timestamp(), ends_at)`.
- **D6 Close:** an OPEN poll (early, or after its end) or a DRAFT (set aside: a typo can't be edited, so staff make a
  new one) → CLOSED; a CLOSED poll → 409 `INVALID_STATE`. Open: only a DRAFT whose `ends_at` is still ahead by the
  database clock, and only while no other poll is OPEN and not ended → else 409 `INVALID_STATE`.
- **D7 Create's rules:** title and labels are `Name`s (B29/B33: 1–120 characters, one line, a letter or a digit, no
  personal data, links or control characters); 2–6 options with distinct labels (ignoring case) → else 422;
  `opensAt < endsAt <= opensAt + 90 days`; `endsAt` after the database clock at create (422 at `[body, endsAt]`).
  Times are kept to the millisecond (`UtcMs`, as other admin times).
- **D8 The database (migration `0026_polls`)**, the lead's shape:
  - `polls`: id (UUIDv7), title (CHECK 1–120, one line), status (CHECK DRAFT/OPEN/CLOSED, default DRAFT),
    opens_at, ends_at (CHECK `opens_at < ends_at`), opened_at, closed_at (CHECKs: OPEN has `opened_at`, CLOSED and
    only CLOSED has `closed_at`, `closed_at <= ends_at`; times to the millisecond), created_by (the admin's id, as
    approvals store it: admins aren't users), created_at. **`polls_one_open`**: a unique index on `((true))` where
    status = 'OPEN'; two racing opens: the second gets 23505 → 409. **`guard_poll`** (BEFORE INSERT, UPDATE or
    DELETE): a poll is born a DRAFT; no delete; only status, opened_at and closed_at change; DRAFT → OPEN (only while
    `clock_timestamp() < ends_at`), DRAFT → CLOSED, OPEN → CLOSED; plus a no-truncate trigger.
  - `poll_options`: id, poll_id, label (CHECK 1–120, one line), position (CHECK 1–6); UNIQUE (poll_id, position),
    UNIQUE (poll_id, id). **Insert-only** (`forbid_mutation` + no truncate) and **`guard_poll_option`** (BEFORE
    INSERT): only into a DRAFT poll, so options never change once a poll is OPEN.
  - `poll_votes`: poll_id, option_id, user_id → users, created_at; **PRIMARY KEY (poll_id, user_id)** (one vote per
    player; B34b's `/me` lookup); FOREIGN KEY (poll_id, option_id) → poll_options (poll_id, id); an index on
    (poll_id, option_id) for the count. **Insert-only** (`forbid_mutation` for UPDATE/DELETE + no truncate, as
    0001's append-only tables) and **`guard_poll_vote`** (BEFORE INSERT): refused (55000) unless the poll is OPEN
    and `opens_at <= clock_timestamp() < ends_at`; `created_at` is the database clock, whatever the insert says.
  - Grants: `drop_app` SELECT, INSERT on all three and UPDATE (status, opened_at, closed_at) on `polls` only;
    `drop_readonly` SELECT on `polls` and `poll_options`, and on `poll_votes` without `user_id` (counts, never who).
  - No lock on a table the bid uses; `CREATE TABLE … REFERENCES users` takes a brief SHARE ROW EXCLUSIVE on `users`
    (an empty new table: no scan). Downgrade drops the three tables and their functions.
- **D9 Audit** (last in each write, the global audit lock): `poll.created` (`optionCount`, `opensAt`, `endsAt`; no
  text, as `product.created`), `poll.opened` (`opensAt`, `endsAt`), `poll.closed` (`closedAt`, `totalVotes`,
  `ended`, `fromStatus`). Never a vote, never a user id.
- **D10 Locking** (outside both lock orders: no drop, registration, wallet or money lock). Open and close: the key's
  lock (`lock_key_nowait`) → replay → the poll row `FOR UPDATE` (the default 2 s `lock_timeout`, 503 on 55P03) →
  the database clock → checks → (open: close an ended OPEN poll) → update → store → audit. B34b's vote will take the
  poll row `FOR SHARE`, so a close waits for a vote in flight.
- **D11 The ingress:** `location = /v1/polls/current` in the public nginx template, under the public reads' limit
  per client address (`drop_log_reads`, as `/v1/winners`); the contract's rate-limit sentence names it. B34b adds
  the vote's location.
- **D12 Postman:** the four admin requests in `docs/postman/drop-staging-admin.postman_collection.json` (the admin UI
  waits on the owner).

## 4. Files
- Add: `app/core/polls.py`; `app/modules/polls/{__init__,README.md,interface.py,repo.py,service.py,router.py}`;
  `app/modules/admin/polls_router.py` (included by `admin/router.py`, as `products_router.py`); admin poll schemas in
  `app/modules/admin/schemas.py`; `migrations/versions/0026_polls.py`; the tests in §2.
- Change: `app/entrypoints/api.py` (one import, one `MODULE_ROUTERS` entry); `app/shared/shared_reads.py`
  (`SHARED_READS` row, `_PREFIXES`); `contracts/openapi.yaml`, `contracts/CHANGELOG.md`; `tests/_db.py`
  (`DATA_TABLES`), `tests/integration/test_db_roles.py`, `tests/integration/test_migrations.py`;
  `infra/deploy/nginx/templates/drop-public.conf.template` (+ its ingress test's path lists); the Postman collection;
  `app/core/README.md`, `app/modules/admin/README.md`; B34's spec (a split line).
- No change: `tools/selection.py` `BID_TABLES` (polls aren't in the bid transaction), golden files, flags, the WS
  schema, `app/shared/errors.py`.

## 5. Contract (first): 0.13.43, a patch
Additive: one public operation (`GET /polls/current`, tag `polls`), four admin operations, schemas `Poll`,
`PollOption`, `AdminPollCreate`, `AdminPoll`. Text: the `Cache-Control` rule adds `GET /polls/current` (N = 30; "all
five" → six; the poll's sentence on ends and closes), the admin roles sentence adds polls, the ingress rate-limit
sentence adds the read. No `ErrorCode`, WS event or golden change. drop-frontend has no contract request on polls
(their newest is 026). The README "contract" line is /pm's at the merge (§7 of the report).

## 6. Gates and review panel
- Run (the owner's standing rules): `make check`; the task's tests; the slow files it touches, by file:
  `test_b34a_migration.py`, `test_b34a_polls_api.py`, `test_b34a_admin_polls_api.py`, `test_b34a_poll_races.py`,
  `test_migrations.py`, `test_db_roles.py`, `test_b31_shared_reads.py`, the contract response tests, the ingress test
  if Docker's nginx rig runs here.
- Owed (BACKLOG §3): `make gate`; **`make perf AB=main`, every perf test** — `api.py` changes (the router's mount),
  the shared-read middleware changes, and 0026 references `users` (in `BID_TABLES`, so the table rule picks every
  perf test). No load or chaos.
- Reviews: **contract-keeper** (routes, schemas, the rules' sentences, CHANGELOG), **concurrency-clock** (one OPEN
  poll under concurrent opens, the read's and the guards' `clock_timestamp()`, the ended-OPEN close, the lock
  order), **security-privacy** (admin input, the shared read carrying nothing personal, `drop_readonly` on
  `poll_votes`, the ingress limit, the read's guards). No ledger-money: no money moves.

## 7. Backlog rows
Taken: none (no BACKLOG row names B34 or the polls files). Left: §4 B12i (the `/me` index invariant), §4 the edge
`proxy_cache`, §4 B12g (the `/config` single-flight).

## 8. Conflicts between docs (listed, not picked)
1. CLAUDE.md names "`app/entrypoints/api.py` and its middlewares" a perf path, but `tools/selection.py` `HTTP_STACK`
   leaves out `app/shared/shared_reads.py` (the cache middleware). It changes nothing here: `api.py` changes too, so
   `make perf AB=main` is owed either way. For the board: a BACKLOG row to add `shared_reads.py` to `HTTP_STACK`
   (or to say in CLAUDE.md that only the listed files count). Not decided here.
2. B34's spec says `GET /polls/current` "carries nothing personal, and an Authorization header doesn't change it";
   B31's rule says a request with an Authorization header gets `no-store`, never a shared answer. They agree read as
   `/winners` does: the **body** is the same, the headers are private. Taken that way; a test pins both.
3. Gap, not a conflict: the PRD and the TDD say nothing about polls ("poll" in the TDD is the top-up polling). B34's
   spec and `docs/v3-joint-plan.md` (Q4) are the sources. The TDD is the owner's to extend; no TDD edit here.
4. The spec's "Read first" `docs/drop-handoff-v3/` is untracked in the main checkout only (not in git): read there;
   its names are the designer's sketch (`label_am`/`label_en`, `PL-2026-12` ids, `viewerChoice` on the poll), kept
   to our conventions as the joint plan says (one-language labels, UUIDs, the choice on `/me`).

## 9. Risks
- A shared copy shows a poll up to 30 s after its end or a close: said in the contract; the vote decides (B34b).
- Clients that send a token to the read bypass the cache: guarded by the cap and the time limit (D3).
- Tests never wait on a real deadline (B13a): an ended or not-yet-open poll is made by moving its times as the
  container's superuser with `session_replication_role = replica` (the guards would refuse the change: they stop
  even the owner), as the cleanup already does.
- The owed `make gate` is wide (every perf test, the API slow tests through `tests/_api.py`).
