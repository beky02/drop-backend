# B02 — app/core: pure domain rules — report

**Branch:** `task/B02` (7 commits on top of `main` 3facd60) · **Status:** done; `make verify` green.
**PR:** not opened, because the repo has no git remote yet (B01 follow-up). Title when it is opened:
`B02: app/core — pure domain rules`.

## What changed

- **`app/core/`**: seven pure, typed, standard-library-only modules.
  - `money` (`Santim`, `etb`, `format_etb`, `require_int`)
  - `clock` (phases, reset, hard stop, `start_deadline`, `new_deadline`, `next_phase_at`, ms conversions)
  - `fees` (ladder lookups, `validate_ladder`, `validate_ladder_santim`)
  - `limits` (`limit_check`, Addis day and month keys)
  - `refunds` (`allocate_return`)
  - `hashchain` (`h0`, `hn`, `iso_ms`, `is_canonical_handle`)
  - `phone` (`mask_msisdn`, `public_phone_mask`)

  `app/core/README.md` documents the API and the rules callers must follow.
- **Tests** (353 new):
  - `tests/golden/`: 64 new tests, one per CSV row (58) plus guards (B01's freshness test stays).
  - `tests/unit/core/`: 236 tests for edge cases and error paths.
  - `tests/property/`: 19 Hypothesis properties, including 8 that check core gives the same answers as `tools/gen_golden.py`, plus a defaults check.
  - `tests/meta/test_core_purity.py`: 33 tests. It allowlists the standard-library modules core may import, bans clock and host-timezone calls, and self-tests both checks.
- **Tooling**:
  - `pytest-cov` added as a dev dependency, with a `[tool.coverage]` section.
  - `make verify` fails if `app/core` drops below 100% line or branch coverage, and always runs properties at 500 examples.
  - `make check` runs properties at 100 examples (`DROP_FAST_PROPERTIES=1`) to stay within its time budget.
  - `empty_parameter_set_mark = "fail_at_collect"`, so an empty golden CSV fails instead of skipping.
- **Not changed:** `contracts/` (no CHANGELOG bump), the golden CSVs, `tools/gen_golden.py`, and migrations.

## Acceptance criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | 100% of rows in all 7 golden CSVs pass | `pytest tests/golden -vv`: **58/58 row tests PASSED**, 0 skipped. That is clock 11, phase 9, fee ladder 10, ladder validation 13, limits 6, refund alloc 5, hash chain 4. Guard tests check that every CSV has a test module and at least one row. The contract reviewer changed one expected cell at a time in every row: all 107 mutants failed. |
| 2 | Hypothesis properties pass with ≥ 500 examples each | `pytest tests/property --hypothesis-show-statistics`: **all 19 properties report "500 passing, 0 failing"**. These cover the 5 spec properties plus parity with the reference, the phone mask, the refund shortfall, and ladders capped at ETB 200. `test_property_tests_use_at_least_500_examples` fails if a `@given` test lacks the 500-example settings. |
| 3 | `app/core` has zero imports from `app.*` or I/O libs (import-linter) | `lint-imports`: "app.core is pure: no app.* and no I/O libraries **KEPT**" (6 kept, 0 broken). Import-linter can't see the standard library, so the new AST test allowlists it: `decimal`, `os`, `time` and `pathlib` are all rejected, and self-tests prove it. |
| 4 | mypy --strict clean; 100% line coverage for `app/core` | `make verify`: mypy "Success: no issues found in 93 source files". Coverage: **288 statements, 104 branches, 0 missed, 100.00%** ("Required test coverage of 100% reached"). |

**Full gates**
- `make verify`: exit 0. 406 passed, 36 xfailed (contract operations not implemented yet, from B01). Contract drift OK, bandit clean, pip-audit "No known vulnerabilities found".
- `make check`: 4.9 s (3.4 s on `main`).
- `make golden`: no diff.

**Mutation check:** I injected 14 bugs by hand, one at a time, and all 14 were caught:
- a bid shortening the clock
- a phase boundary off by 1 ms
- exactly 1.7× rejected
- reaching the daily limit rejected
- zero-room refunds
- the mask showing 3 digits
- ms rounded instead of floored
- the TOO_LATE guard removed
- the past-hard-stop guard removed
- a truthy opt-in gate
- whitespace allowed in handles
- negative counters allowed
- part-ETB fees floored
- a one-shot iterator consumed twice

## Reviews

All four reviewers ran: ledger-money, concurrency-clock, security-privacy and contract-keeper. None found a blocker. Fixed in B02 (commit 2f7adbd):

| Finding | Fix |
|---|---|
| `Santim` is a NewType, so floats, `Decimal`s and bools passed through `limit_check`, `allocate_return` and `validate_ladder` (e.g. a `[('T1', 0.5)]` refund) | `require_int` on every money, time and index argument (`TypeError`) |
| Converting admin santim to ETB with `// 100` lets ETB 50.99 fees and a > ETB 200 ladder pass | `validate_ladder_santim` raises on part-ETB values |
| A negative spend counter gives extra headroom | `limit_check` rejects negative inputs; the docstring says counters are read **before** the charge |
| `fee_for` / `next_fee` returned a negative fee from a bad ladder (that would become a credit) | `require_ladder`: 1–10 fees, each > 0 |
| `allocate_return` read its input twice (a one-shot iterator gave a false "insufficient") | Input is turned into a tuple first |
| `new_deadline` extended a TOO_LATE bid, and with an uncapped start or resume deadline the next bid **shortened** the clock | Raises in both cases; new `start_deadline` caps the start deadline at the safety stop |
| `next_phase_at` could point past the hard stop, and with duplicate boundaries it announced the wrong reset | Takes `max_duration_s`; picks the nearest boundary |
| Pause semantics, µs vs ms column alignment, and the SQL rounding cast were undocumented | `clock.py` docstring (rules for B06, B07 and B08) |
| Clock properties were mostly vacuous (368/500 runs had no bids; the never-shorten branch was hit 8 times) | Runs start mid-drop and bid at a fraction of the time left: never-shorten is hit in 5–9% of runs, the hard-stop cap in about 15%, multi-phase runs in about 10% |
| `public_phone_mask(..., show_masked_phone="false")` showed the mask | Only the bool `True` opts in. A malformed stored number now shows as hidden instead of breaking the feed |
| Handles had no canonical form (NFD/NFC, `\n`, BOM, zero-width and RTL characters, spaces) | `is_canonical_handle`, enforced by `hn` |
| `seq=True`, `bid_number=1.0`, float phases and bool ladders hashed differently from their int forms | Int checks in `h0` / `hn` |
| Guardrail order wasn't fully pinned (swapping ENTRY and TOTAL passed every test) | New unit rows, plus a parity strategy that breaks exactly one guardrail of a valid ladder |
| `make verify` would quietly run 100 examples if `DROP_FAST_PROPERTIES=1` leaked in | `verify` sets it to 0 |

## Deviations from the plan

- **API additions beyond the spec:** `start_deadline`, `validate_ladder_santim`, `is_canonical_handle`, `require_int`, `require_ladder` and `require_phases`. Also, `next_phase_at` takes `max_duration_s`. All of them come from the review.
- **Stricter than the reference, on invalid input only.** Golden rows and parity on the valid domain are unchanged. Core now raises where `tools/gen_golden.py` does not:
  - a TOO_LATE bid or a past-hard-stop deadline passed to `new_deadline`
  - resets below 1
  - non-int values
  - empty or invalid ladders in `fee_for`, `next_fee` and `max_spend`

  The frontend port (clock + fees) should mirror these guards or ignore them; its golden rows don't change.
- **`make check` runs properties at 100 examples.** The plan said I'd propose this if the budget broke. At 500 it took 8.2 s against ~5 s. `make verify` and CI still run 500. Revert by deleting `DROP_FAST_PROPERTIES=1` from the `check` target.
- The plan's helper name `elapsed_ms` became `elapsed_since_start_ms`. The plan's §9 addendum records this and the citation fixes.

## Decisions waiting on you

These are the plan's conflicts table plus the review addendum (§6 and §9 of `plan.md`):

- **C2, before B03:** should `drops.paused_total_s` become `paused_total_ms bigint`? I recommend yes.
- **C4, for B05:** are fees that aren't whole ETB allowed? Until decided, `validate_ladder_santim` rejects them.
- **C6, for B06:** do free-token bids skip the spend limits? I recommend yes.
- **C7, for B05:** guardrail reason codes need a field in `Problem`. That's an additive contract change.
- **C8, for B07:** TDD §5.3's resume rule must be capped at the hard stop.
- **C9, for product, B03/B06 and B11:** the public log needs `bidNumber` and a handle snapshot. Separately, should h0 also commit to the entry fee and the safety stop? That would mean a generator change, new golden files and a notice to the frontend.
- **D4:** the mask shows the real first digit, so `7` reveals Safaricom. TDD and CLAUDE.md write `+251 9••…` literally. Confirm, or mask that digit too.

## Follow-ups

- **Sentry can capture full MSISDNs** (security review, outside B02's files). `sentry_sdk.init` keeps `include_local_variables=True`, and `_scrub_sentry_event` only scrubs `request`. Any exception raised in a frame holding `msisdn` ships the number. No code handles MSISDNs yet, but this must be fixed before B04: set `include_local_variables=False` or scrub frame variables, and add a test.
- **B03:**
  - ms-aligned clock columns (`date_trunc('milliseconds', …)` / CHECK constraints)
  - `CHECK (0 < ALL(fee_ladder_santim))`
  - a handle snapshot on `bids`
  - `paused_total_ms` (C2)
- **B04:**
  - create handles that pass `is_canonical_handle`
  - normalise MSISDNs to E.164 at login
  - don't derive handle digits from the MSISDN
- **B06:**
  - use `next_fee(bids_used)` (not `fee_for`)
  - read `now` once after the lock
  - convert with `to_ms`, or with `floor(extract(epoch …)*1000)` in SQL
  - apply the C6 rule
- **B07:**
  - resume maths in core with golden rows (C8)
  - compute h0 when the drop goes LIVE, with the final `start_at`
- **B08:**
  - read DB time for snapshots
  - pass `now = paused_at` while PAUSED
  - only `public_phone_mask` for other users (consider a meta-test that limits `mask_msisdn` to the users module)
- **B09:**
  - reserve refund room on `topup_orders` in the return transaction, locked after the wallet
  - decide whether "newest" means `created_at` or `paid_at`
- **B11:**
  - `bidNumber` / `prevHash` in `log.csv`
  - `acceptedAt` exactly as `iso_ms`
  - the verifier lowercases `dropId`
- **Nits not done:**
  - `NewType`s for epoch-ms and durations
  - ms overloads for the Addis key functions
  - a `paid_at`-ordered `RefundableTopup`
