# B21e plan — a repeat while its key's first request runs answers 503 at once (part 1)

**auto-approved** (chain mode, /pm). The recommended answers below are taken under **the owner's standing approval
(27 Nov 2026)**, "Yeah lets accept there recommendations": the split and D2 included. D1 (the top-up, payments) is
the owner's and part 2's: not decided here.

Scope from the project-lead (`scope B21e`, 29 Nov 2026): READY TO PLAN yes, M (top end: ~2 h + gates). Part 1 of 2:
the helper and the user and admin keyed routes of five families. Part 2 is **B21h** (proposed, its spec written
here: `docs/tasks/B21h/spec.md`). No migration, no golden change, no perf path. Contract: patch **0.13.22** (after
B22c's 0.13.21). Parallel with B21f (its own worktree: migrations, lifecycle, bids, `core/clock.py`, invariants);
no file shared.

## 1. What changes

### 1.1 The helper (spec scope 1)
`app/shared/idempotency.py`:
- `lock_key_nowait(conn, owner_id, key, *, scope="user")`: `SELECT pg_try_advisory_xact_lock(:ns, hashtext(:k))`
  in `lock_key`'s lock space (`IDEMPOTENCY_LOCK_NS`, the same `"scope:owner:key"` text, lower-cased). Granted → held
  until the transaction ends, as `lock_key`. Not granted → `ProblemError(INTERNAL, 503, KEY_IN_PROGRESS,
  retry_after=1)` at once: nothing was written (it is the transaction's first lock) and the transaction rolls back.
  One statement, as `lock_key`: no extra round trip where a route took `lock_key`.
- One private `_lock_name(scope, owner, key)` builds the text for both, so the join's waiting `lock_key` and a
  same-key consent's `lock_key_nowait` can't drift apart (criterion 3 depends on it; a test pins it).
- `lock_key` and its `_LOCK` stay as they are (the join and the leave in `registrations/*`, a perf path, and the
  top-up keep calling it: B21h). Its docstring says who still waits and why.
- `KEY_IN_PROGRESS = "a request with this Idempotency-Key is still in progress, retry shortly"`: the 503's detail.
  No key, owner or personal data in it; not logged (the join's `JOIN_IN_PROGRESS` isn't either).
- The module docstring is rewritten: step 1 is now "the key first, without waiting (`lock_key_nowait`), before any
  row lock"; the row lock no longer serialises same-key retries; `store`'s `ON CONFLICT DO NOTHING` → 422 stays as
  the net for a route that doesn't take the key (B21h's).
- **No 57014 fold** (§4 "No task yet"): the try-lock raises no SQLSTATE, so `app/shared/db.py` isn't touched; the
  row's third file (`bids/service.py`) is B21f's and a perf path. Left for the next task that changes `db.py`.
- Hash collisions: two unrelated keys whose texts collide in `hashtext` (2⁻³² per pair held at the same moment) now
  get a 503 for the second instead of a short wait. Its retry works. Documented in the docstring.

### 1.2 The routes (spec scope 2, criteria 1–2)
Each takes `lock_key_nowait` as its transaction's first lock (17 paths in 8 files):

| Route | Today | After |
|---|---|---|
| `POST /me/consent` (`users/router.py:86`) | `lock_user` → replay | key (nowait) → `lock_user` → replay |
| `PATCH /me/preferences` (`:116`) | `lock_user` → replay | key (nowait) → `lock_user` → replay |
| `PATCH /me/handle` (`:148`) | `lock_key` | `lock_key_nowait` |
| `POST /me/notifications/read` (`:196`) | `lock_key` | `lock_key_nowait` (B22a; not in the spec's list: lead's gap 1) |
| `PUT /me/limits` (`limits/router.py:40`) | `lock_limits` → replay | key (nowait) → `lock_limits` → replay |
| `POST /me/break` (`:75`) | `lock_limits` → replay | key (nowait) → `lock_limits` → replay |
| `POST /support/cases` (`support/router.py:28`) | `lock_key` | `lock_key_nowait` |
| `POST /awards/{dropId}/claim`, `/callback` (`claims/router.py:50`, `:68`) | `winner_award` (an unlocked read: the 403 first, plan D5 of B10) → `lock_key` | → `lock_key_nowait` |
| `POST /admin/drops` (`admin/router.py:116`) | `lock_key` | `lock_key_nowait` (scope admin) |
| `POST /admin/drops/{dropId}/{action}`: publish `:174`, request `:207`, approve `:250` | `lock_key` | `lock_key_nowait` |
| `POST /admin/claims/{dropId}/attempts`, `PATCH /admin/claims/{dropId}` (`claims_router.py:68`, `:85`) | `lock_key` | `lock_key_nowait` |
| `POST /admin/users/{userId}/test-credit`, `/sessions/revoke` (`users_router.py:128`, `:170`) | `lock_key` | `lock_key_nowait` |

- Lock order: the key (an advisory lock) before any row lock, as the join and the rename already do. Moving it ahead
  of `lock_user` / `lock_limits` adds no cycle: nothing holds a `users` or `user_limits` row and then waits for a key
  (the join waits for its key before the drop and the user row; the top-up takes its key first in each transaction).
- `admin/router.py`'s pause / resume / cancel call lifecycle: only the key line changes there, lifecycle isn't touched.
- The busy-after-commit rule (B12): the try-lock is each request's first lock in its first transaction (only
  `winner_award`, a read, comes before it on the claims routes), so a 503 here always means nothing was changed.
- Module docs that name the waiting `lock_key` or "lock the row first" are corrected: `idempotency.py`, the three
  routers' docstrings, `app/modules/admin/README.md:25`, `app/modules/users/README.md:21` and `:77`.

### 1.3 The join's row (BACKLOG §4 `### B21e` row 2, criterion 3)
Consent and preferences take the key first. A ticked live join with the same key holds the key (its waiting
`lock_key`, before the drop row): a same-key consent or preferences answers 503 at once. If the consent got the key
first, the join waits at `lock_key`, still before the drop row, so no bid queues behind it (its wait is bounded by its
2 s `lock_timeout` and answered 503, as today). Its `store()` can no longer meet an uncommitted same-key row.

### 1.4 Contract (spec scope 3) — contract first, patch 0.13.22
- **A new shared response `KeyBusy`** (`components/responses`): `Busy`'s text plus "or a request with this
  Idempotency-Key is still in progress (answered at once, without waiting for it)", nothing changed or stored by this
  request, retry with the same key: the first's stored response or a fresh evaluation. `Busy` can't carry it: 7
  unkeyed operations use it (lead's gap 4).
- **15 operations' 503 → `KeyBusy`**: 9 swap `Busy` (handle, support cases, claim, callback, admin drop action, admin
  claims attempts and patch, test credit, sessions revoke); 6 gain a 503 (consent, preferences, limits, break,
  notifications read, admin create). They could already answer 503 under the conventions' "any operation may return
  503": the addition is documentation, additive.
- **Conventions:** "Until B21e some routes may make the repeat wait for the first one instead (the join already
  answers at once, 0.12.1)" → the routes that still differ until B21h are named: the leave, the top-up (D1), and the
  sign-in and sign-up (their own rule, as each says). Bids and the join keep their sentences.
- **Root `x-pending`**: B21e's entry → B21h ("… on the leave, the top-up and the sign-in routes"). The top-up's 503
  prose "B21e, D1" → "B21h, D1".
- CHANGELOG 0.13.22 under **Frontend (mini-app)** and **Frontend (admin)**; "Marks moved: B21e → B21h"; request 020
  answered in part (its status stays `accepted`: B21h answers it in full).
- `tests/contract/test_b17_v2_contract.py`: C28's `()` row → B21h; `test_no_b21c_mark_left`'s B21e checks → B21h;
  new `test_no_b21e_mark_left`.

### 1.5 Two existing tests change by design (lead's gap 5)
- `tests/concurrency/test_admin_credit_races.py::test_same_key_twice_at_once_books_once`: both requests waited on the
  held key, then one booked and one replayed. Now both answer 503 at once while the holder holds it, nothing booked;
  after it lets go, the retry books once and the next replays. Renamed `…_is_503_at_once_then_books_once`.
- `tests/integration/test_review_fixes.py::test_same_key_raced_across_routes_is_422_not_500`: the second answer can
  now be 503 (the key held) as well as 422 (after the first committed); still never 500.

## 2. Criteria → tests

New file `tests/concurrency/test_key_in_progress.py` (slow). The first is a real request held inside its
transaction after its key by a holder connection (the global audit lock, or the row the route locks after the key),
seen waiting in `pg_locks`; the holder lets go only after the repeat answered. No clock read or deadline (B13a): "at
once" is shown by outcome — the 503 comes back while the first still holds the key, with the key's own detail
(`KEY_IN_PROGRESS`), never the 2 s `lock_timeout`'s "busy, retry shortly" that a wait would end in.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Per family (users, limits, support, claims, admin), a repeat while the first holds its key → 503 + `Retry-After: 1` at once, nothing stored by it, the first completes | `test_key_in_progress.py::test_a_repeat_while_the_first_runs_is_503_at_once[<route>]` for all 17 paths (consent, preferences, handle, notifications-read, limits, break, support, claim, callback, admin create, publish, request, approve, claims attempt, claims patch, test-credit, sessions-revoke); the 503 checked against the contract (`check`) |
| 2 | After the first committed → its stored response; after it failed → a fresh evaluation | the same test, its last step (a third send replays the first: status and body); `::test_a_repeat_after_the_first_failed_is_decided_afresh[user, admin]` (the first cancelled while held → 500, rolled back; the repeat → 2xx, stored once) |
| 3 | A ticked live join and a same-key consent / preferences: the join never waits under the drop; the drop's bids don't queue | `::test_a_same_key_write_first_keeps_the_join_off_the_drop[consent, preferences]` (the write holds the key, waiting on the holder; the join waits for the key, the drop row free and another player's bid 201 meanwhile; then the write 2xx, the join 422 `VALIDATION`); `::test_a_same_key_write_during_a_live_join_is_503_at_once` (the join holds the key: consent 503 at once) |
| 3 | The lock space is `lock_key`'s | `tests/unit/test_idempotency_nowait.py` (fast: both helpers send the same lock text and namespace; not granted → the 503 with `Retry-After` 1 and the detail) and criterion 3's tests (the join's `lock_key` vs consent's `lock_key_nowait`) |
| 4 | The join's and the bid's in-progress answers unchanged | no change in `app/modules/registrations` or `app/modules/bids`; their existing tests: `tests/concurrency/test_join_concurrency.py`, `test_bid_ceiling.py::test_same_key_repeat_during_the_first_gets_its_decision` (run in the slow batch) |
| 5 (part) | No `x-pending` names B21e | `tests/contract/test_b17_v2_contract.py::test_no_b21e_mark_left` (and the root mark and the top-up 503 name B21h); B21h owns criterion 5 in full |
| — | The 15 operations document the 503 | `tests/contract/test_b17_v2_contract.py::test_b21e_keyed_routes_document_the_key_busy_503` |
| — | The changed tests | `test_admin_credit_races.py::test_same_key_twice_at_once_is_503_at_once_then_books_once`, `test_review_fixes.py::test_same_key_raced_across_routes_is_422_or_503_not_500` |

## 3. Files
- Change: `app/shared/idempotency.py`; `app/modules/users/router.py`, `app/modules/limits/router.py`,
  `app/modules/support/router.py`, `app/modules/claims/router.py`, `app/modules/admin/router.py`,
  `app/modules/admin/claims_router.py`, `app/modules/admin/users_router.py`; `app/modules/admin/README.md`,
  `app/modules/users/README.md`; `contracts/openapi.yaml`, `contracts/CHANGELOG.md`;
  `tests/contract/test_b17_v2_contract.py`, `tests/concurrency/test_admin_credit_races.py`,
  `tests/integration/test_review_fixes.py`.
- Add: `tests/concurrency/test_key_in_progress.py`, `tests/unit/test_idempotency_nowait.py`,
  `docs/tasks/B21e/report.md`, `docs/tasks/B21h/spec.md`.
- Not touched: migrations, `app/shared/db.py`, `app/modules/registrations`, `app/modules/bids`, lifecycle, auth,
  top-ups, `tests/conftest.py`, `tests/_db.py`, `pyproject.toml`, `uv.lock`. No new dependency.

## 4. Backlog rows (the lead's)
- §4 `### B21e` row 1 (020 for every keyed route): **in part** — the five families here; at close re-tagged **B21h**
  (the leave, the top-up, auth's verify and sign-up, criterion 5, 020 in full).
- §4 `### B21e` row 2 (the ticked live join's `store()`): **in full**, criterion 3.
- Left: §4 "No task yet" 57014 constant (condition not met, see §1.1).
- New at close: §4 rows under B23c (`PUT /awards/{dropId}/photo-consent`) and B25 (`POST
  /admin/drops/{dropId}/postpone`): "take `lock_key_nowait` and `KeyBusy`" (contract-only operations today).

## 5. Gates and reviews
- At the owner's word (27 Nov 2026): `make check` and the new and changed test files (with
  `-o faulthandler_timeout=600`, output to a file), the slow ones one session at a time with B21f (handshake). Plus
  criterion 4's existing join and bid files. `make gate` is owed (wide: `idempotency.py` reaches most slow tests).
- No perf: no file in `PERF_PATHS` or `HTTP_STACK`; `lock_key` / `_LOCK` unchanged.
- Reviews: concurrency-clock (the try-lock, the key ahead of `lock_user` / `lock_limits`, criterion 3, the rewritten
  races), security-privacy (admin scope; the 503 tells nobody about another owner's keys: the lock text holds the
  owner), contract-keeper (15 operations, `KeyBusy`, the marks, CHANGELOG). ledger-money: not on the panel (the
  test credit still books once; only a concurrent repeat's answer changes).

## 6. Risks
- The lock text drifting from `lock_key`'s: criterion 3 would fail silently → one `_lock_name` and a unit test.
- A client that used to get a replay for a concurrent same-key repeat now gets 503 then the replay: the contract has
  said so since 0.13.0 (the conventions); the admin desk resends only on its own retry.
- Parallel: B22b (preferences' consent gate, `users/router.py`) must not run alongside (the lead).

## 7. Doc conflicts and decisions
- No rule conflict between docs.
- Stale text naming the waiting `lock_key` for the test credit: `docs/decisions/ADR-018-phone-login.md:221` (B16a's
  "As built"). Recommendation (taken under the standing approval): leave the ADR as B16a built it; ADRs record what
  was decided and built then, the module docstring and README carry today's order. Listed for the owner.
- D1 (top-up) and D2 (auth) move to B21h's plan gate. The lead read auth's docstrings as "already 503 at once"
  (verify's number row and sign-up's token row `FOR UPDATE NOWAIT`); B21h checks it in code.
