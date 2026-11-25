# B09l — Wallet bounds: what B09c's review found — report

**Dates:** 24–25 Nov 2026 · **Branch:** `task/B09l` from `main` 5221653 · **Decisions:** D1–D4 = A (plan, 24 Nov
22:45); review finding M: the gate comes first (A, 25 Nov) · **Contract:** 0.12.0 → 0.12.1 (patch, wording only)

## What changed

- **The join gate (finding 1, D1 = A).** `join()` first takes `pg_try_advisory_xact_lock(0x4A4E,
  hashtext('<drop>:<user>'))` (`registrations.repo.try_lock_join`), before `lock_key`, the replay and the drop. If
  another join of the same user to the same drop holds it, the join answers 503 `INTERNAL` + `Retry-After: 1` at
  once, with any key. Nothing is charged or stored, and the drop is never touched.
  - One user's joins now hold the drop for one 50 ms wallet wait, not one each.
  - No join waits holding a connection.
  - A same-key retry gets the stored answer once the first join has finished.
- **Busy retries count (finding 3, D2 = A).** `place_bid(may_retry=…)` is awaited after a busy try that has tries
  left, outside any transaction and before the pause. The router passes one more hit of the per-user cap across
  drops (`bid_user`, 10/s). If it's refused, the bid answers its busy 503 at once, and that try's timing carries
  reason `RETRY_LIMITED`.
  - Every drop-lock take of a bid request now costs one hit.
  - `may_retry` has no default, so a new caller can't leave the count out by accident.
- **Timings per try (finding 7).** `BidTimings` gains `try_number` (1–3) and `request_ms` (from the request's
  first try to this try's end, pauses included).
- **Findings 4, 5, 8.**
  - Finding 4: the tight join test reports `wallet_wait_max_ms` and `rest_max_ms` next to `max_ms`, and its 75 ms
    guard is unchanged.
  - Finding 5: versions are compared as numbers.
  - Finding 8: three restore tests use the join's real options. They pass on `main` too, so they pin existing
    behaviour. They showed the wallet docstrings were too broad: a miss inside a savepoint rolls back only the
    savepoint. The docstrings are corrected.
- **Docs.**
  - ADR-015 states the bound: 10 tries a second per account across drops, busy or not; 20 around a window edge;
    per process while Redis is down; a fresh window per store switch; a few more takes than hits in a one-second
    interval. It also states the join gate.
  - ADR-011 fixes its "one extra hit" line.
  - TDD §5.2 gets one line. §5.5's sketch gets the gate, plus the two steps it lacked since B05 (`lock_key` and the
    unlocked peek).
  - The bids and registrations READMEs are updated.
  - B12's spec gets the metrics and capacity items from the reviews.
- **Contract 0.12.1.**
  - The join's description: a second join of the user to the drop gets 503 at once, whatever its key. The 50 ms is
    the wallet wait.
  - The bid's 503: each try counts against the per-user cap across drops.
  - The changelog says what a double tap's retry gets. That includes the 409 `JOIN_CLOSED` it can get in the last
    second before the start, where the frontend should trust the 201 or `GET /drops/{dropId}/me`.
  - The app's version follows. `test_reports` now reads the version from the contract instead of pinning it.

No migration, no dependency, no golden change.

## Criteria ↔ evidence

| # | Criterion | Evidence | `main` 5221653 | B09l |
|---|---|---|---|---|
| 1 | N concurrent joins of one user to one drop, each with a busy wallet, hold the drop for about one 50 ms bound in total | `test_one_users_joins_hold_the_drop_once[keys, one_key]`: 20 joins at once with the wallet held, and a `FOR UPDATE` probe on the drop. It requires the longest wait under 500 ms (`perf`: 75 ms) and at least 10 of the 20 turned away by the gate. `test_second_join_of_a_user_to_a_drop_is_503_at_once`: deterministic. The test holds the gate and the key lock, and the drop row `FOR UPDATE`. The same key and another key both answer 503 at once, with no `db_busy` and nothing left. Another user or another drop gets 201, and after the release, 201 | **1,294–1,322 ms** (fails both caps); the gate test fails (no gate) | **59.1–64.3 ms** over 12 runs (10 with their own keys, 2 with one key), **19 of 20** turned away in each of the 6 runs that count them, both variants. The gate test passes. With the gate after `lock_key` (the first version, re-checked by a scratch edit), `[one_key]` fails: **0 of 20** turned away, 73.6 ms longest. The gate test fails too |
| 2 | A busy wallet's 503 can't take a drop's lock more than a bounded number of times per second per account, and ADR-015 states the bound | `test_busy_tries_count_against_the_bid_limit[sequential, same_key_burst]`: the HTTP rig with `bid_user` at 10 per 60 s and the wallet held; it counts the tries that took the drop. `test_refused_retry_answers_busy_at_once`. ADR-015's "A bid never waits for money" and Consequences; ADR-011 | **30** takes for 10 requests (fails) | **exactly 10** in both variants, every answer 503 + `Retry-After: 1` or 429, nothing recorded. A refused retry: one try, then `RETRY_LIMITED`. Allowed: asked twice, three tries |
| 3 | B09c's chain tests fail if no wallet miss happens | B13a H1: `MIN_BUSY_TRIES` and `MIN_MISSES` | — | met by B13a |
| 4 | Finding 4: the tight join guard's two parts reported apart, the guard unchanged | `test_join_wallet_wait_is_a_true_50_ms_under_a_chain_tight` writes `wallet_wait_max_ms` and `rest_max_ms` | — | **implemented, no numbers yet:** they come from `make perf`, which wasn't run (below) |
| 5 | Finding 5: version order is numeric | `test_versions_compare_as_numbers` and the 0.10.0 check in `test_b09j_bodies.py` | text order | numeric |
| 6 | Finding 7: each `BidTimings` names its try and the request's total | `test_wallet_freed_during_a_pause_is_accepted`: try numbers 1, 2, … in order, and the accepted try's `request_ms` > the sum of all tries' `tx_ms` | `AttributeError` (fails) | passes |
| 7 | Finding 8: the restore holds with the join's options, and a miss inside the savepoint leaves the transaction usable | `test_join_options_restore_the_timeout[booked, replayed]`, `test_a_miss_inside_the_savepoint_keeps_the_transaction` | pass | pass |
| 8 | Gate | `make verify` (below); `make perf AB=main` **not run**; the three reviews | | |

The `main` column comes from the tests-first commit 45d05cd, run on `main`'s code with `--runxfail`. Each test
failed on the behaviour (the time measured or the count), or, where the feature didn't exist yet, on the missing
name.

## make verify

One run on the final code, **9a57ddb**, 25 Nov 07:28 → 07:57 (29 min). The Mac was on battery, at load
1.5–2.4 (Spotlight had finished). **Exit 0, all 8 steps passed:**

| Step | Result | Time |
|---|---|---|
| ruff, format, mypy | ok | 1.5 s |
| pytest | **4,063 passed, 1 skipped**, 18 deselected (`perf`), none failed. `app/core` coverage 100 % | 1,721.6 s |
| contract drift, import-linter | ok | 1.0 s |
| bandit, pip-audit | ok, no known vulnerabilities | 30.6 s |

The 4 warnings are arq's `close()` deprecation in the worker tests, which predate B09l. `make check` was green
before it too: 2,305 passed. The new coarse burst test is listed in `tests/meta/timed_in_verify.py` at 500 ms
against 62.7 ms seen (8×). The meta gate and `tools.timing_scan` both pass.

## make perf: not run

`make perf AB=main` wasn't run. On 24 Nov the Mac was on battery, where `make perf` refuses to start, and you said
to skip it for now. B13's rule asks for it on any change to `bids`, `registrations` or the gateway, so this is
still owed before merging or before `PAID_BIDDING_ENABLED`. What it would show:
- **The hot path is unchanged by construction.** `_accept` is untouched, the accepted bid still takes 14
  statements (`test_accepted_bid_statement_count`), and the new Redis call runs only between the tries of a busy
  bid.
- **The join gains one statement**, the gate. The join isn't the bid's hot path.
- **Finding 4's split** (`wallet_wait_max_ms`, `rest_max_ms`) only shows up in a `make perf` run.

## Reviews (one pass each, read-only, on `5221653..task/B09l` at 30d5a29)

**concurrency-clock.** Lock order, deadlock freedom, the retry loop and the bid bound were checked and found
correct. One Medium, two Low, seven Info:

| # | Finding | Done |
|---|---|---|
| M | Same-key joins still queued on `lock_key` (it waits, and came before the gate). A failed join stores nothing, so each later one took the gate and its own 50 ms while holding a connection: about 1.1 s for 20 | **Fixed (A, your call):** the gate comes first. `test_same_key_concurrent_one_entry` and `test_same_key_retries_when_already_registered_both_replay` now expect a 503 at once, then the replay. The burst test has a one-key variant, and the gate test also holds the key lock |
| L1 | The burst test's longest wait can't tell the gate from a waiting lock | **Fixed:** it requires at least 10 of 20 turned away by the gate (19 seen; 0 with the gate after `lock_key`) |
| L2 | The many-keys resend lost B13a M-d's retry | **Fixed:** each key is sent up to `JOIN_TRIES` times again after its `Retry-After` |
| I1 | `may_retry` defaults to None | **Fixed** (also security L3) |
| I2 | ADR-015's "N × 10" leaves out the edges | **Fixed** |
| I3 | `request_ms` leaves out the router's limit calls and the pre-checks | B12 line |
| I4 | A refused retry sends `Retry-After: 1`, not the limiter's value | Kept: equal at the default 1 s window, and a longer window gets the 429 with the right value |
| I5 | The gate's 503 is `INTERNAL`, so a 5xx SLO counts double taps | B12 line: a label-free counter |
| I6 | Many accounts' joins, each with a busy wallet, can overlap `FOR SHARE` and starve a postpone or cancel during registration | B12 capacity line. Out of scope here: the criterion is about one user |
| I7 | README and docstring step numbers differ | The gate is step 0 in both now; the rest keep each file's own numbering |

**security-privacy.** Nothing High or Medium. Checked and found correct: every drop-lock take by a bid is counted;
no new lever against other users; no ids, keys or PII in logs, metrics or problem details; bandit clean. Three
Low, six Info:

| # | Finding | Done |
|---|---|---|
| L1 | The ADR's "20 around a window edge" counts hits; a try runs a pause and a pool wait after its hit | **Fixed** in ADR-015 (the code is kept: the impact is 3–5 ms per extra take) |
| L2 | A store switch (Redis ↔ memory) gives a fresh window, not "one extra hit" | **Fixed** in ADR-011 and ADR-015 |
| L3 | `may_retry` fails open by default | **Fixed:** required keyword; the 9 direct test callers pass `None` |
| I1 | Gate collisions (32-bit `hashtext`) can't be aimed: the user picks neither id; worst case one 503 | Kept; ADR and repo comment say so |
| I2 | Same-key joins queue on `lock_key`, each holding a connection | Gone with M's fix (the gate first) |
| I3 | An unexpected exception in `may_retry` turns the 503 into a 500 (as `enforce` does) | Kept, as today's behaviour |
| I4 | A slow Redis adds up to ~100 ms per retry | In ADR-015 (about 270 ms instead of 70, holding nothing) |
| I5 | Other routes that touch a live drop's row (a support case's FK, 5/h) | In ADR-015 |
| I6 | ADR wording N × 20; no metric for gate refusals | **Fixed**; B12 line |

**contract-keeper.** No blocking mismatch. Patch is right, `make openapi` would pass, and nothing else in
`contracts/` needed a change:

| # | Finding | Done |
|---|---|---|
| L1 | "answers the same 503 after at most 50 ms": the 50 ms is the wallet wait | **Fixed** |
| L2 | "gets its stored answer" holds only if the first join succeeded | **Fixed** (rewritten with M's fix) |
| L3 | A double tap's retry can be 409 `JOIN_CLOSED` in the last second | **Fixed:** the changelog tells the frontend to trust the 201 or `GET /drops/{dropId}/me` |
| I1 | "the per-user bid limit" is ambiguous | **Fixed:** "the per-user cap across drops (see Rate limits)" |
| I2 | No closing line on ErrorCode, golden and WebSocket | **Added** |
| I3 | The join declares no `"503"` response (covered by the contract-wide rule) | Kept for a later contract pass: declaring it regenerates the frontend's types |
| I4 | "about 70 ms" now includes a Redis hit before each retry | In ADR-015 |

`ledger-money` wasn't run (plan §6): no money statement changed, and the "nothing charged on a 503" checks are
unchanged.

## Deviations

- **The gate comes before `lock_key`**, not after the unlocked peek as plan §3.1 said. This follows the review's
  Medium finding, on your decision. A same-key duplicate in flight now gets 503 at once and replays on its retry,
  where it used to wait for the first one.
- **Tests changed for the new behaviour:**
  - `test_many_keys_one_user_one_registration`: the gate's 503s, resent after `Retry-After`;
  - `test_same_key_concurrent_one_entry` and `test_same_key_retries_when_already_registered_both_replay`: a 503,
    then the replay (never 422);
  - the 9 direct `place_bid` callers pass `may_retry=None`;
  - `test_reports` reads the contract version.
- **`make perf AB=main` wasn't run** (your call), so criterion 4 has no numbers yet.
- **The first `make verify` run was stopped at 24%**, about 25 minutes in, at load 15 while Spotlight indexed. The
  review fixes were going to change the code anyway. The run above is on the final code.
- Finding 8's three tests pass on `main` too: they pin existing behaviour, as the plan expected.

## Follow-ups

- **`make perf AB=main` on AC power**, for B13's rule, criterion 4's numbers and the launch numbers. It blocks
  `PAID_BIDDING_ENABLED`, together with B09c's quiet A/B (finding 6, D4: out of this task).
- **B12** (added to its spec): `request_ms` for bid latency; alerts on `BUSY` and `RETRY_LIMITED`; a label-free
  counter for join-gate refusals; the capacity line for many accounts' joins on one SCHEDULED drop.
- **Later contract pass** (contract I3): declare the join's 503.
- **No PR:** this repository has no remote and no `gh`. I'll merge `task/B09l` into local `main` on your word, as
  with earlier tasks.
