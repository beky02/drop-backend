# B12d plan — part A: the first bid's deadline and `deadline_after` recomputed

**auto-approved** (`/task B12d auto`, started by /pm, 3 Dec 2026; the owner: "Start both", B16g alongside). The
D-answers (§4) are the recommended ones (the project-lead's scope brief and this plan), taken under **the owner's
standing approval (27 Nov 2026)**. No D-decision needs the owner: no money policy, no removed protection, no golden
file, no contract change, no long run.

Branch `task/B12d` from `main` `81e8842` (contract 0.13.36, migration head 0024). **No contract change** (0.13.37 is
B16g's; this task needs none), **no migration**, no golden file, no flag, no `ErrorCode`, no WS event, no perf path
(`app/modules/invariants` is on neither `PERF_PATHS` nor the HTTP stack). Detection only: nothing is written; the
checks run read-only in `snapshot()` as `drop_readonly`.

**Gates** (the owner's rule for this run: no `make gate` / `make perf` / `make verify`): `make check`, the unit and
property files, and by file the slow tests the diff reaches plus BACKLOG §3's seven fixture files (§5). `make gate`
is **owed** (BACKLOG §3, with the `EXTRA=` list). Review: **concurrency-clock** (deadlines, the start seed, the
resume placement, the paused total, the snapshot rule after the single read). No ledger-money: no money check is
taken (D6).

## 0. Scope: part A, not all of B12d

The project-lead's scope (3 Dec 2026): part A is M (~2 h) with the start's audit row as the seed (D1), M–L with
`drops.started_at` because of the fixture fallout; all of B12d would be L. **In:** scope items 1 and 3 (criteria 1
and 3), criteria 4 and 5 for what they touch, B12c concurrency-clock NIT 1 (one read of the clock audit rows per
run). **Out (part B, rows left in BACKLOG §4 "### B12d"):** criterion 2 (the placement's order checks before the
first bid and after the last), the `resumedAt` ≠ `pausedAt + pausedMs` warning kind, the optional
`registrations_user_drop_idx` invariant. **Left (the lead's advice):** the optional check of the old gate's refunds
by count and sum (D6).

## 1. Criteria → tests

| # | Criterion | Tests |
|---|---|---|
| 1 | A first bid accepted at or after its deadline in force (the start's, or a resume's before it) is flagged; an honest first bid never is | unit `tests/unit/test_b12d_bid_chain.py`: `test_a_first_bid_at_the_start_deadline_is_late`, `test_a_first_bid_before_the_start_is_flagged`, `test_a_resume_before_the_first_bid_sets_its_deadline`, `test_without_a_start_row_the_first_bid_seeds_the_chain`, `test_an_unreadable_start_row_is_flagged`; property `tests/property/test_b21d_bid_chain_props.py`: `test_the_recomputed_chain_is_exact` (every honest first bid in time, from the start or a resume before it), `test_a_late_first_bid_is_flagged`; integration `tests/integration/test_b15_clock_step.py`: `test_an_engine_started_first_bid_is_checked[1 ms before it, at it]`, `test_a_first_bid_after_a_long_pause_before_it[…]` |
| 2 | (part B) | — |
| 3 | A raised `deadline_after` on an earlier bid no longer excuses a re-hashed later bid | unit `test_a_raised_deadline_after_excuses_nothing` (the recompute alone finds the later bid late; the raised value is flagged on its own too, D3); property `test_a_raised_earlier_deadline_excuses_nothing`; integration `test_b15_clock_step.py::test_a_raised_deadline_after_no_longer_excuses_a_forged_bid` |
| 4 | The property tests stay exact on honest histories (B21d's, B21i's, B12c's `deadline_now`), on B21f's rows and on rows from before B21f | `tests/property/test_b21d_bid_chain_props.py` (all four existing properties unchanged in meaning, the rows drawn in both shapes; the new ones above); `tests/unit/test_b21d_bid_chain.py`, `tests/unit/test_b12c_invariants.py` (the resume's new `pausedTotalMs`, D2) |
| 5 | `make invariants` green on the seed, on `make seed-drop`'s data and on the B15/B21 clock-step suites' states | `tests/integration/test_invariants.py::test_seeded_db_has_zero_violations` (`tools/seed.py`), `tests/integration/test_b27b_dev_data.py` (`make seed-drop`'s data through `check_all`), `tests/integration/test_b15_clock_step.py` (every test: the pay rig's teardown runs `check_all`), the B21 suites the selection reaches (§5). `make invariants` against `make dev`'s database if the stack is up (report says which) |

## 2. Design

`app/modules/invariants/service.py` only (plus its README rows). The bid chain's deadlines come from the drop's
terms and history, never from a bid's stored `deadline_after`:

- **The chain's seed (bid 0).** The ENGINE `drop.started` audit row's `startedAt` (hash-chained; `lifecycle.start_drop`
  writes it, the only way to LIVE since B07) is the start: the first deadline is `start_deadline(startedAt, phases)`
  and the first bid must be accepted at or after `startedAt` and before the deadline in force, `_deadline_in_force`
  with the start as bid 0 (a resume with `lastSeq` 0, or by time before the first bid, can raise it). A drop with no
  start row (a test's stand-in start, `tools/seed.py`, `tools/seed_drop.py`) is seeded from its first bid's stored
  `deadline_after`: its first bid is not checked against a deadline, its later bids are (D1). `phases` from
  `drops.phases` (frozen by `genesis_mismatch` once started); the start time for phases is the start row's
  `startedAt`, else `drops.started_at`.
- **Each `deadline_after` recomputed** as `new_deadline(started, paused_total, in_force, accepted_at, phases)`, where
  `in_force` is `_deadline_in_force` over the *recomputed* previous deadline and `paused_total` is the
  `pausedTotalMs` of the last resume before the bid (D2). The stored value must equal it (D3); the next bid's bound is
  the recomputed one, so raising a stored value excuses nothing (criterion 3).
- **A late bid** (at or after its recomputed deadline in force), a bid before the previous one (the start for the
  first), unreadable terms (no start time, phases that don't parse or that `require_phases` refuses) or an unreadable
  start row flag the drop (`bid_hash_chain`) and stop its recompute: no tail (D4).
- **`deadline_not_last_bid`** compares `drops.deadline_at` with `_deadline_now` over the recomputed tail (the last
  bid's recomputed `deadline_after`); a drop without a tail (D4) or whose tail isn't bid `last_seq` keeps B12c's stored
  value (it is flagged by `bid_hash_chain` or `drop_head_mismatch` anyway).
- **One read** (B12c concurrency NIT 1): `check_all` reads the bids, then the drops' clock audit rows once (`drop.started`
  by the ENGINE, `drop.paused`, `drop.resumed`), then the drops for `_deadlines`. `_bid_chain` becomes pure over the
  rows read (unit-testable). The bids are still read before the audit rows, so the chain keeps B21d's argument (a
  resume committed between the two reads is after every bid read); `_deadlines` still needs `snapshot()` (as today),
  which every caller of `check_all` uses (documented).
- `Resume` gains `paused_total_ms` (from `pausedTotalMs`, default 0 for tests' hand-made resumes); `_deadline_in_force`
  reads it by name.

## 3. Files

- `app/modules/invariants/service.py`: `_CLOCK_SQL` (was `_PAUSES_SQL`: + `drop.started`, `pausedTotalMs`,
  `startedAt`), `Resume.paused_total_ms`, `_pair_resumes` (reads `pausedTotalMs`; skips start rows), `_starts`,
  `_paused_total`, `_phases` (not shared with `_genesis`, whose verdicts stay as they were: report §5), `_recompute`
  (the pure walk of one drop), `_bid_chain` (pure), `_deadlines` (tails), `check_all` (one read).
- `app/modules/invariants/README.md`: `bid_hash_chain`, `deadline_not_last_bid`.
- Tests: new `tests/unit/test_b12d_bid_chain.py`; changed `tests/property/test_b21d_bid_chain_props.py` (rows with
  `pausedTotalMs`, a start row, the new properties), `tests/unit/test_b21d_bid_chain.py` (8-column rows, 4-field
  resumes), `tests/integration/test_b15_clock_step.py` (criterion 1 and 3's database runs; `_forge_accepted_at` keeps
  the forged bid's `deadline_after` and the drop's deadline consistent where the test is about the bound, D3).
- No migration, no contract, no golden file, no new dependency.

## 4. D-decisions (recommended answers, taken under the standing approval)

- **D1 — the first deadline's source: the start's audit row, not `drops.started_at` (doc conflict 1).** The spec says
  "against `started_at` + the first reset". `drops.started_at` is a projection outside every hash; the ENGINE
  `drop.started` row is in the audit chain and names the same time. And the stand-in start (`tests/_bidders.start_drop`,
  used by most bid tests, the B15 suite among them) sets `deadline_at = now + deadline_in`, which disagrees with
  `start_deadline(started_at)`: seeding from `drops.started_at` would flag honest fixture states in
  `test_b15_clock_step.py` (two helpers set `deadline_at = started_at + 1210 s`), `test_bid_perf.py` and
  `test_engine_close_latency.py` (the last two perf-only, unrunnable now). Cost: a drop with no start row has no
  first-bid check. In production none exists (every LIVE drop went through `start_drop`); an invariant that a started
  drop has its start row (as `cancel_unaudited` for a cancel) would need the stand-ins and the seeds to write one: a
  follow-up row (part B's neighbour), not here.
- **D2 — the paused total at a bid: the last resume's `pausedTotalMs` (the spec), placed as `_deadline_in_force` places
  a resume, with a by-time rule for rows from before B21f (doc conflict 2).** A resume counts before bid `seq` if its
  time is at or before the bid's `accepted_at` and, since B21f, its `lastSeq` < `seq`; on rows from before B21f by time
  alone. A resume by time in the bid's own millisecond that followed the bid had its pause in that millisecond too (no
  bid while paused), so `pausedMs` 0 and an unchanged total, and its deadline is that bid's `deadline_after` — the
  property test proves both. `pausedTotalMs` is in every resume row since B07 (`c3bf604`), so the running sum of
  `pausedMs` isn't needed; a resume row without a readable one (not ASCII digits) is unreadable and extends nothing,
  as a missing `pausedMs` already is.
- **D3 — equality, not only the bound.** Each stored `deadline_after` must equal the recomputed one (it replaces "never
  decreases": the recomputed value never decreases). Exact on honest histories (criterion 4 needs that anyway), and it
  flags a raised or lowered value directly. Consequence: a forged `accepted_at` that keeps its bound but leaves the
  bid's `deadline_after` as it was is flagged too; the B21d tests about the bound (`test_the_resumes_deadline_is_the_one_in_force`)
  forge consistently (the bid's `deadline_after` and the drop's deadline set to what the forged time gives), and
  `test_a_resume_before_the_previous_bid_extends_nothing` is now flagged for the lowered value itself (its docstring
  says so). The flags go to `bid_hash_chain` (no new kind: the spec's kind for both items).
- **D4 — a late bid stops the drop's recompute.** `new_deadline`'s precondition (`now < current`) is checked first; a
  late bid flags the drop and leaves it without a tail, so `deadline_not_last_bid` falls back to B12c's stored value
  for it. Never an exception out of `check_all` (unparseable phases, `require_phases`' ValueError, an unreadable start
  row: flagged).
- **D5 — NIT 1's single read** keeps the bids before the audit rows (above). `_deadlines` was and stays a
  `snapshot()`-only check.
- **D6 — the old gate's refunds by count and sum: left in BACKLOG §4 "### B12d"** (the lead's advice): rows nothing
  has written since B25a, the window check of B12c already bounds them, and it would bring ledger-money onto the
  panel. About S if a later task takes it (its data shape is `tests/_drops.legacy_gate_postpone`'s audit row).

**Doc conflicts listed (not picked silently):** (1) the spec's `started_at` vs the hash-chained start row (D1); (2) the
spec's paused total names only `lastSeq` placement while criterion 4 wants rows from before B21f exact (D2).

## 5. Gates and runs

- `make check` (ruff, mypy, unit, golden, import-linter).
- Fast: `tests/unit/test_b12d_bid_chain.py`, `tests/unit/test_b21d_bid_chain.py`, `tests/unit/test_b12c_invariants.py`,
  `tests/property/test_b21d_bid_chain_props.py` (500 examples, as verify runs them).
- Slow, by file, one batch at a time (B16g's session told before each, never two slow runs at once): the files
  `make gate DRY=1` selects for the diff, plus BACKLOG §3's seven fixture files (`EXTRA=`): `test_b15_clock_step.py`,
  `test_bid_wallet_wait.py`, `test_bid_ceiling.py`, `test_payment_webhook.py`, `test_b09g_no_returns.py`,
  `test_admin_claims_api.py`, `test_claim_jobs.py`.
- Known failures not on this code: `test_join_live_races.py`'s two (since B20c, a BACKLOG row), `test_bid_soak.py`'s
  503s under load.
- **Owed** (BACKLOG §3): `make gate` with `EXTRA=` the seven files; the perf-marked tests that run `check_all`
  (`test_bid_perf.py`, `test_engine_close_latency.py`, the two `_due_now` perf tests in `test_bid_wallet_wait.py`):
  they run B12d's checks on their states only under `make perf`.

## 6. Risks

- Fixture states that move a drop's deadline between bids, or a bid's `deadline_after`, are now flagged where the
  stored value no longer equals the recomputed one (D3). The slow runs find them; each is either a test of a forgery
  (expected kinds adjusted, with why) or a fixture made consistent.
- `test_bid_wallet_wait.py`'s `_due_now` (B12c MAJOR 2's fix) moves the last bid's `deadline_after` with `deadline_at`:
  clean only while that bid is a stand-in drop's first (the seed, D1). Its two tests are perf-marked: owed.
- Rows written before B26 (the hard stop capped a deadline) or during a clock step back before B21f may be flagged
  (concurrency review NIT 2: between B15 and B21f the floor was the last bid only, so a step back after a resume could
  stamp a bid before it, placed by time without that resume's total; and a pause/resume pair straddling B21f's deploy
  is unreadable, so its total drops out for the bids after it until the next resume). Dev databases only: staging
  started 1 Dec 2026, after B21f (29 Nov) and B26; the shared dev database is clean (report §3).
