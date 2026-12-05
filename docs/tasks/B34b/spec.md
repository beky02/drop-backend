# B34b — Polls, part b: the vote and the voter's choice on `GET /me`

**Status:** split from B34 at its plan gate (5 Dec 2026; B34a's plan §1). The owner's word, in /pm's session (5 Dec
2026): "Yes, start B34", covering both halves. drop-frontend's F81 (the Home's vote section) starts after this part.
The whole task, its why and its acceptance criteria are in `docs/tasks/B34/spec.md`; this file says which part is
here and what B34a left in place.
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
- The vote guard (`guard_poll_vote`, BEFORE INSERT): a vote is refused unless its poll is OPEN and
  `opens_at <= clock_timestamp() < ends_at` (SQLSTATE 55000, `object_not_in_prerequisite_state`). It is the
  backstop: the route decides first, under the poll row's lock.
- `polls_one_open`, the status guard, `drop_app`'s grants (SELECT, INSERT on `poll_votes`), `drop_readonly` reading
  `poll_votes` without `user_id`.
- `modules/polls` `interface.py`: the poll as `GET /polls/current` shows it (`current_poll`, `poll_view`), the
  shares (`core.polls.percents`), `status_at` / `is_current` by the database clock.

## Scope
1. **`POST /polls/{pollId}/votes`** with `{optionId}` and an `Idempotency-Key` (B34's §4):
   - the `/me/*` writes' order: the session (401; 403 `FORBIDDEN` for a suspended or closed account) → the body
     and the Idempotency-Key → the consent (403 `CONSENT_REQUIRED`) → the rate limit (recommended: the `/me/*`
     writes' bucket, `limits_of(request).me_writes`, so `app/shared/ratelimit.py`, a perf path, doesn't change);
   - in one transaction: the key's lock, the replay (a replay returns the stored answer), the poll row
     `FOR SHARE` (an admin close takes `FOR UPDATE`, so it waits for the vote), then `clock_timestamp()`:
     unknown or DRAFT → 404; CLOSED, or OPEN past `ends_at` → 410 `POLL_CLOSED`; OPEN before `opens_at` → 404
     (not shown yet); an option of another poll → 422 `VALIDATION`; then the insert
     (`ON CONFLICT (poll_id, user_id) DO NOTHING`: nothing inserted → 409 `ALREADY_VOTED`, the choice unchanged);
   - the answer: `{poll: Poll, choice: {pollId, optionId}}`, the poll as `GET /polls/current` shows it, read in
     the vote's transaction;
   - new `ErrorCode`s `ALREADY_VOTED` (409) and `POLL_CLOSED` (410), in the contract and `app/shared/errors.py`;
   - the public nginx template proxies the vote's path (B34a added only `location = /v1/polls/current`;
     `tests/ingress/test_ingress.py` lists `/v1/polls/{id}/votes` among the edge's 404s until then).
2. **`Me.openPollChoice`** (B34's §3): `{pollId, optionId}` for the current poll if the caller voted, else null;
   `users` reads it through `polls`' `interface.py`; one indexed lookup on the primary key (poll, user).
3. **Privacy** (B34's §6): no answer shows who voted for what, but the voter's own `GET /me` and vote answer; no log
   line or audit row per vote names the user and the option. The stored idempotent answer holds the voter's
   choice (rule 5 as written; `drop_readonly` can't read stored answers): security-privacy judges whether that is
   enough. If the plan wants a replayed vote not to store the choice, that adds a rule 5 exception to CLAUDE.md,
   which is the owner's edit.
4. **Contract 0.13.44** (patch, additive) and its CHANGELOG: what F81 builds against.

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
