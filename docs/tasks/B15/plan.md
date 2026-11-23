# B15 — Bids keep their order when the database clock steps back — plan

Branch `task/B15` from `main` at 396db4a. Spec approved 23 Nov 2026 with **D1 = A** (a drop's time never goes
back). **Plan approved 23 Nov 2026, readings as written.** Time limit 1.5 h, counted from the approval.

## In short
Under the drop lock, a bid's `now` becomes the later of the database clock and the drop's last bid time (before
the first bid: the drop's `started_at`). That one `now` is used for every check, `accepted_at`, the phase and the
new deadline, as today. The last bid time is read **in the statement that already reads the clock** (the
registration lock), so the hot path keeps its 14 statements. When the clock is behind, the bid's timings carry
by how many ms, and one log line is written after the transaction.

No contract, golden, migration or dependency change.

## 1. Readings (say if you want another)
1. **Where the last bid time comes from.** The registration lock statement gains
   `(SELECT accepted_at FROM bids WHERE drop_id = :d ORDER BY seq DESC LIMIT 1)`: one probe of the
   `UNIQUE (drop_id, seq)` index. That statement starts after the drop lock is held, so under READ COMMITTED its
   snapshot sees every committed bid, and no bid can commit while we hold the drop.
   - **Not in the drop's `FOR UPDATE` statement:** after waiting for the lock, Postgres re-reads the locked row
     but runs a subquery with the snapshot taken before the wait, so it would miss the bid it waited for.
   - **Not a new `drops.last_bid_at` column:** it would need a migration, a backfill and a projection
     invariant, for the same result.
   - Trade-off: `registrations/repo.py` reads `bids` in SQL. It's a read of an append-only table, piggybacked
     on the clock read that was already there to save a round trip; no Python import crosses a boundary.
2. **Before the first bid, the floor is `started_at`.** "A drop's time never goes back" covers its start too:
   without it, a step back right after the start could give bid 1 a time before the drop started (accepted
   today, phase 0). One line, no extra read (`started_at` is in the locked drop row).
3. **The floor is pure core:** `core.clock.bid_now(clock_ms, floor_ms) -> (now_ms, behind_ms)`, with unit and
   Hypothesis tests first. No golden rows: the frontend never computes a bid's time, so `contracts/golden/` stays
   untouched and drop-frontend has nothing to update.
4. **What uses the floored `now`:** everything that uses `now` today in the locked transaction: `check_drop`
   (TOO_LATE, `lateByMs`), `check_play`, the token and the spend, `new_deadline`, `phase_index`, `accepted_at`,
   and `decided_at` of a rejection. `received_at` stays the raw clock (when the request arrived). A floored
   `now` is the last bid's time, which is always before the drop's deadline, so the floor can never make a bid
   TOO_LATE.
5. **Log and metric.** `BidTimings` gains `clock_behind_ms: int = 0` (a default, so existing observers keep
   working), set on every outcome once the statement has run. `log.warning("bids.clock_behind", drop_id=…,
   behind_ms=…, outcome=…)` after the transaction ends, never inside it. No personal data. B12 wires the metric.
6. **Contract unchanged.** `acceptedAt` is described as "Server (database) time the bid was decided", which
   stays true under the amended ADR-002. Say if you want it to add "never earlier than the previous bid" (a
   doc-only patch bump, and drop-frontend told).
7. **Out of scope:** the engine's close and the sweeper keep the raw clock (a step back only delays a close by
   up to Δ). A step back after a resume can lower a bid's phase index for up to Δ; the deadline can't go down
   (`new_deadline` takes the max), and the chain rules aren't affected.

## 2. Shadowing `clock_timestamp()` in tests (spec criterion 1)
**Confirmed with a probe** on `postgres:16-alpine` with SQLAlchemy's asyncpg dialect (scratchpad, not
committed): a schema `fakeclock` with `clock_timestamp()` returning `pg_catalog.clock_timestamp()` minus the ms
in `fakeclock.skew`, and an engine with `server_settings={"search_path": "fakeclock, pg_catalog, public"}`. One
query text was prepared once (it sat in the dialect's prepared-statement cache) and run five times while the
skew changed 0 → 300 → 300 → 0 → 1000 ms: each run was behind by exactly that skew (±1 ms). An engine without
the setting got the real clock with the skew at 5000. Postgres resolves the function when it prepares, by the
session's `search_path`; setting it at connect means every statement the app prepares sees the fake.

The test fixture creates the schema as the container superuser, grants the app role `USAGE`, `EXECUTE` and
`SELECT`, and drops the schema afterwards. Only the test's own engine sets the `search_path`, so no other test
sees it. The function has `SET search_path = pg_catalog, pg_temp` (as the migrations' functions do).

## 3. Criteria → tests
New `tests/integration/test_b15_clock_step.py` and `tests/unit/test_core_bid_now.py`. Failing tests first,
committed as strict xfails that fail on the behaviour.

| # | Criterion | Test(s) | Fails today because |
|---|---|---|---|
| 1 | A 300 ms step back mid-bidding: the chain verifies, `bid_hash_chain` clean, bids accepted, times non-decreasing | `test_bids_stay_in_time_order_across_a_step_back`: three users bid in turn; after bid 1 the fake clock steps back 300 ms; bids 2–4 go in; then it steps forward and bid 5 goes in. All 201; `accepted_at` non-decreasing; bids 2–4 carry bid 1's millisecond; `check_all` has no `bid_hash_chain` (it recomputes every hash) | bid 2 is ~300 ms earlier than bid 1: `bid_hash_chain` |
| 1 | (the rig) | `test_fake_clock_shadows_clock_timestamp`: the fake engine's prepared statement follows the skew; the rig's own engine doesn't | (guards the rig) |
| 1 | (the start) | `test_first_bid_never_before_the_start`: the drop starts, the clock steps back 300 ms, bid 1's `accepted_at` = `started_at` | bid 1 is before `started_at` |
| 2 | Deadline and phase use `accepted_at`; `deadline_after` never goes down | `test_deadline_and_phase_use_the_bid_time` (same scenario): each bid's `deadline_after` = `core.new_deadline` at its own `accepted_at`, its `bid` event's `phaseIndex` = `phase_index` at it, `deadline_after` non-decreasing | (guard: unchanged, as the spec says) |
| 3 | No extra round trip | `tests/integration/test_bid_round_trips.py::test_accepted_bid_statement_count` unchanged (14); `make perf AB=main` on AC power, numbers in the report | (guard) |
| 4 | Logged and counted, with its size | `test_step_back_is_logged_and_counted`: an observer gets `clock_behind_ms` in (0, 300] for bids 2–4 and 0 for bids 1 and 5; `structlog.testing.capture_logs` has one `bids.clock_behind` per stepped bid with that `behind_ms` | `BidTimings` has no `clock_behind_ms`; no log |
| core | `bid_now` | `test_bid_now_*`: ahead, equal, behind, no floor; Hypothesis: `now >= clock`, `now >= floor`, `behind == now - clock` | no `bid_now` |
| 5 | Docs say what D1 decides; golden untouched | the diff of CLAUDE.md rule 2, ADR-002, TDD §0 (a row), §5.1, §5.2, §8.1; `git diff main -- contracts/` empty; `make golden` clean | |
| 6 | `infra/README.md`: the database host's clock | the new section | |

## 4. Files
| File | Change |
|---|---|
| `app/core/clock.py` | `bid_now`; the "One now" rule in the docstring |
| `app/modules/registrations/repo.py`, `service.py`, `interface.py` (if the DTO is exported) | the lock statement also returns the last bid's `accepted_at`; `lock_for_bid` returns it with the clock |
| `app/modules/bids/service.py` | `now = bid_now(...)`; `clock_behind_ms` in the timings; the log after the transaction; docstring step 2 |
| `app/modules/bids/metrics.py` | `BidTimings.clock_behind_ms: int = 0` |
| `app/modules/bids/README.md`, `app/modules/registrations/README.md` | the floor, one line each |
| `CLAUDE.md` | rule 2: "the database clock, never earlier than the drop's last bid" |
| `docs/decisions/ADR-002-db-clock.md` | an amendment (23 Nov 2026, B15) |
| `docs/tdd.md` | §0 row 12, §5.1 "`now` is…", §5.2 the `accepted_at` line, §8.1 a bullet: times along the chain never go down |
| `infra/README.md` | "Database host clock (B15)": slew, don't step (chrony `makestep` at boot only, `maxslewrate`), one time source and one leap-smear policy, alert on a step and on `bids.clock_behind` |
| `tests/unit/test_core_bid_now.py`, `tests/integration/test_b15_clock_step.py` | new |
| `docs/tasks/B15/report.md` | at the end |

## 5. Risks
- **Hot path cost:** one index probe inside a statement that runs anyway, so no round trip; a few µs on the
  server. `make perf AB=main` measures it.
- **The subquery's snapshot** is the reason for reading 1; the concurrency-clock review checks it.
- **A large step back** (seconds) freezes the drop's time for that long: bids keep the same millisecond and the
  clock can't run out until the database catches up. That's D1 = A as approved; the log and the metric show it,
  and the infra guidance is there to keep it from happening.
- **`make perf` needs AC power.** If the Mac is on battery when I get there, I stop and ask.

## 6. Conflicts between docs
None. CLAUDE.md rule 2, ADR-002 and TDD §5.1 say "the clock" without saying what happens when it goes back;
D1 = A fills that in, and the edits say so.
