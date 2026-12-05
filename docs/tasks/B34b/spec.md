# B34b — Polls, part b: the vote and the voter's choice on `GET /me`

**Status:** split from B34 at its plan gate (5 Dec 2026; B34a's plan §1). The owner's word, in /pm's session (5 Dec
2026): "Yes, start B34", covering both halves. drop-frontend's F81 (the Home's vote section) starts after this part.
The whole task, its why and its acceptance criteria are in `docs/tasks/B34/spec.md`; this file says which part is
here and what B34a left in place.
Done: merged into main `2c9ed5b` (5 Dec 2026): the vote and `Me.openPollChoice`; contract 0.13.44, migration 0027
(security review m1: `drop_readonly` reads nothing of `idempotency_keys`). `make gate`, `make perf AB=main` (every
perf test, B13d) and the full `make verify` owed (BACKLOG §3). B35 next, on the owner's go.
**Depends on:** B34a (migration `0026_polls`, the `polls` module, `GET /polls/current`, contract 0.13.43).
**Read first:** `docs/tasks/B34/spec.md` (§3, §4, §6; criteria 2, 3, 5), B34a's plan and report
(`docs/tasks/B34a/`), `app/modules/polls/README.md`, migration `0026_polls` (the vote guard, the keys, the grants),
`app/modules/users/router.py` (the `/me/*` writes: the check order, `limits_of(request).me_writes`, the consent
gate), the contract's `GET /polls/current` and `Poll`.

## What B34a left in place (no migration here)
- `poll_votes (poll_id, option_id, user_id, created_at)`: primary key (poll_id, user_id), so two first votes by one
  player leave one row (the second is 23505); a composite foreign key (poll_id, option_id) → poll_options, so an
  option of another poll is 23503; insert-only (UPDATE, DELETE and TRUNCATE refused); `created_at` stamped by the
  database clock.
- The vote guard (`guard_poll_vote`, BEFORE INSERT): it takes the OPEN poll's row `FOR SHARE`, then reads the
  clock, and refuses a vote unless `opens_at <= clock_timestamp() < ends_at` (SQLSTATE 55000,
  `object_not_in_prerequisite_state`). It is the backstop: the route decides first, under the poll row's lock.
  Tested under concurrency in `tests/concurrency/test_b34a_poll_races.py` (a vote against a close in flight, both
  orders).
- `polls_one_open`, the status guard, `drop_app`'s grants (SELECT, INSERT on `poll_votes`); **`drop_readonly`
  reads nothing of `poll_votes`** (B34a security review M1: a vote's time matched with the vote's
  `idempotency_keys` row would name the voter). Keep `drop_readonly` off `idempotency_keys.request_hash` too (0011
  revokes it, `tests/integration/test_b10_db_guards.py` pins it): it is an unsalted hash of `{optionId}`, reversible
  by trying the ≤ 6 options.
- `modules/polls` `interface.py`: `current_poll(conn)` (the poll `GET /polls/current` shows, or None),
  `public_poll(poll)` (its `Poll` JSON), `Poll` (with `.status_at(now)`); `core.polls.percents` and
  `core.polls.is_current(status, opens_at_ms=, ends_at_ms=, now_ms=)` (OPEN and inside its times).

## Scope
1. **`POST /polls/{pollId}/votes`** with `{optionId}` and an `Idempotency-Key` (B34's §4):
   - the `/me/*` writes' order: the session (401; 403 `FORBIDDEN` for a suspended or closed account) → the body
     and the Idempotency-Key → the consent (403 `CONSENT_REQUIRED`) → the rate limit (recommended: the `/me/*`
     writes' bucket, `limits_of(request).me_writes`, so `app/shared/ratelimit.py`, a perf path, doesn't change);
   - in one transaction: the key's lock, the replay (a replay returns the stored answer); then, **before any
     lock**, the poll's row read plainly: unknown, a DRAFT, or a DRAFT that was set aside (CLOSED with no
     `opened_at`: never shown) → 404; CLOSED, or OPEN past `ends_at` by `clock_timestamp()` → 410
     `POLL_CLOSED` at once (B34a concurrency review MINOR 2: share locks let a vote stream keep an admin's close
     waiting, and Home copies up to 30 s old keep voting after the end; an ended poll's votes never lock it);
     then the poll row `FOR SHARE` (an admin close takes `FOR UPDATE`, so it waits for the vote) and the clock
     again, after the lock: the same answers; OPEN before `opens_at` → 404 (not shown yet); an option of
     another poll → 422 `VALIDATION`; then the insert (`ON CONFLICT (poll_id, user_id) DO NOTHING`: nothing
     inserted → 409 `ALREADY_VOTED`, the choice unchanged);
   - **a 55000 from the insert is 410 `POLL_CLOSED`** (B34a concurrency review MINOR 4): with the row held
     `FOR SHARE` only the clock can have moved between the route's check and the guard's (a vote right at
     `ends_at`). asyncpg's `ObjectNotInPrerequisiteStateError` arrives as a `DBAPIError`, not an
     `IntegrityError`: unmapped it is a 500. The guard runs before `ON CONFLICT`, so a repeated vote after the end
     is 410, not 409: the contract says so;
   - the answer: `{poll: Poll, choice: {pollId, optionId}}`, the poll as `GET /polls/current` shows it, read in
     the vote's transaction under the read's statement limit, set **after the insert**, right before the
     answer's read (set earlier it would also cap the insert's lock wait, racing the 2 s `lock_timeout`: B34a
     concurrency re-read NIT 1), and its 57014 mapped to 503 + `Retry-After: 1` in the route (no global mapping;
     nothing has committed then); `no-store`, never a shared read;
   - new `ErrorCode`s `ALREADY_VOTED` (409) and `POLL_CLOSED` (410), in the contract and `app/shared/errors.py`;
   - the public nginx template proxies the vote's path with an exact pattern (B34a added only
     `location = /v1/polls/current`; `tests/ingress/test_ingress.py` lists `/v1/polls/{id}/votes` among the edge's
     404s until then); no per-address read zone (it is authenticated and in the `me_writes` bucket);
   - the `polls` tag's description ("the current poll, shared and token-less") gains the vote.
2. **`Me.openPollChoice`** (B34's §3): `{pollId, optionId}` for the poll `GET /polls/current` shows (OPEN and
   inside its times) if the caller voted, else null; the contract defines it that way, since its name says "open";
   `users` reads it through `polls`' `interface.py`; one indexed lookup on the primary key (poll, user).
3. **Privacy** (B34's §6): no answer shows who voted for what, but the voter's own `GET /me` and vote answer; no log
   line or audit row per vote names the user and the option. The stored idempotent answer holds the voter's
   choice (rule 5 as written). B34a's security review judged that acceptable without a rule 5 exception: only
   `drop_app` and the migrator can read `idempotency_keys.response_json`, and they can read `poll_votes` itself;
   it holds while `drop_readonly` reads neither `poll_votes` (B34a's grant) nor `request_hash`.
4. **Contract 0.13.44** (patch, additive) and its CHANGELOG: what F81 builds against. As 0.13.43's entry did,
   spell out drop-frontend's sync work: the new user-facing write (an area, its errors, the NETWORK and LOST
   scenarios, the counts in `contract.test.ts`), the two new `ErrorCode`s (their `ERROR_CODES` equality check) and
   `Me.openPollChoice`.

## Acceptance criteria
B34's criteria 2 and 3, whole; criterion 5's privacy sentences and `Me.openPollChoice`'s (null before a vote and
with no current poll: a test); criterion 6 for 0.13.44. "Past `ends_at`" is decided by `clock_timestamp()` in the
transaction, tested by moving the database's times (set `ends_at` in the past as the migrator, or B15's
database-clock step), never by a real wait (B13a).

## Gates
`make check`, the task's own tests, the slow files it touches by file; `make gate` owed (BACKLOG §3). No perf path
if the router is mounted next to B34a's (`modules/polls/router.py`, already in `MODULE_ROUTERS`) and the bucket is
`me_writes`. Reviews: contract-keeper, concurrency-clock (410 by the database clock, one vote under concurrency, a
close against a vote), security-privacy (votes private, consent, 401/403, rate limit, logs, the stored answer).

**Size:** S–M (~1.5 h + gates).
