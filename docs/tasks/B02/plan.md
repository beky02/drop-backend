# B02 — app/core: pure domain rules — plan

**Branch:** `task/B02` · **Depends on:** B01 (merged) · **Status:** awaiting approval

Read for this plan: `CLAUDE.md`, `spec.md`, TDD v1.2 §0, §1.1, §3.3–3.4, §4 (`drops`, `user_limits`, `spend_counters`,
`topup_orders`), §4.1, §5.1–5.5, §6.2, §8.1–8.2, §10.3, §12.1; PRD §4.2–4.3 and §8; ADR-002, -003, -007;
`contracts/openapi.yaml` (`ErrorCode`, `Phase`, `DropDetail`, `MyTicket`), `contracts/ws-events.schema.json`
(`snapshot`, `phase.soon`, `paused`); all 7 files in `contracts/golden/`; `tools/gen_golden.py` (the reference
implementation that generates them); `app/core/README.md`; `.importlinter`.

## 1. Acceptance criteria → tests

| # | Criterion | Test(s) | Evidence in report |
|---|---|---|---|
| 1 | 100% of rows in all 7 golden CSVs pass | `tests/golden/test_clock_cases.py::test_clock_case[<case>]` (11) · `test_phase_cases.py::test_phase_case[<elapsed_ms>]` (9) · `test_fee_ladder_cases.py::test_fee_ladder_case[<bid_number>]` (10) + `::test_max_spend_matches_last_row` · `test_ladder_validation_cases.py::test_ladder_validation_case[<case>]` (13) · `test_limits_cases.py::test_limits_case[<case>]` (6) · `test_refund_alloc_cases.py::test_refund_alloc_case[<case>]` (5) · `test_hash_chain_cases.py::test_hash_chain_case[<seq>]` (4) + `::test_chain_links` · **guard:** `test_golden_coverage.py::test_every_golden_csv_has_a_test_module`, `::test_every_golden_csv_has_rows` (an empty parametrize is a *skip*, not a failure — this makes it fail) | `pytest tests/golden -v`: 58 row tests passed, 0 skipped |
| 2 | Hypothesis properties pass, ≥ 500 examples each | `tests/property/test_clock_props.py::test_deadline_never_decreases`, `::test_deadline_never_after_hard_stop`, `::test_reset_is_one_of_the_phase_resets` · `test_fees_props.py::test_cumulative_fees_never_exceed_max_spend` · `test_refunds_props.py::test_allocation_sums_to_amount`, `::test_allocation_never_exceeds_room` · **parity with the reference** (`test_reference_parity.py`): `test_parity_reset_seconds`, `test_parity_phase_index`, `test_parity_new_deadline`, `test_parity_validate_ladder`, `test_parity_limit_check`, `test_parity_allocate_return`, `test_parity_h0`, `test_parity_hn` · **guard:** `tests/meta/test_core_purity.py::test_property_tests_use_at_least_500_examples` | `pytest tests/property --hypothesis-show-statistics` excerpt (passing-example counts) |
| 3 | `app/core` has zero imports from `app.*` or I/O libs (import-linter) | existing `core-is-pure` contract in `.importlinter` (run by `make check` / `make verify`) and its B01 self-tests `tests/meta/test_gates_catch_violations.py::test_import_linter_rejects_core_importing_{shared,io}` · **new:** `tests/meta/test_core_purity.py::test_core_imports_only_allowlisted_modules`, `::test_core_has_no_wall_clock_calls` + self-tests `::test_purity_check_rejects_os_import`, `::test_purity_check_rejects_datetime_now`, `::test_purity_check_rejects_time_time` | `lint-imports` output ("core-is-pure KEPT"), pytest |
| 4 | mypy --strict clean; 100% line coverage for `app/core` | `make verify` → `mypy app tools tests migrations/env.py` (strict per `pyproject.toml`) · `pytest --cov=app/core --cov-branch --cov-fail-under=100` (new, in `make verify`) | mypy "Success", coverage table (100% lines and branches) |

### Scope items → unit tests (`tests/unit/core/`)

| Function (spec) | Unit tests (edge cases and error paths, beyond golden rows) |
|---|---|
| `money`: `Santim`, `etb`, `format_etb` | `test_money.py`: `etb(10) == 1000`; `format_etb(125000) == "ETB 1,250"`, `format_etb(1250) == "ETB 12.50"`, `0`, negatives, millions; `TypeError` for `float` / `bool` / `Decimal` |
| `clock`: `elapsed_ms`, `reset_seconds`, `phase_index`, `hard_stop`, `new_deadline`, `next_phase_at`, `to_ms`, `from_ms` | `test_clock.py`: exact boundaries (1 199 999 / 1 200 000 ms), negative elapsed → phase 0, empty phases → `ValueError`, negative pause → `ValueError`, `next_phase_at` in the last phase → `None`, pause shifts `next_phase_at`, `to_ms` floors µs (`…12.345999Z` → `…12.345`), naive datetime → `ValueError` |
| `fees`: `fee_for`, `next_fee`, `max_spend`, `validate_ladder` | `test_fees.py`: bid 0 / 11 → `ValueError`, `next_fee(10) is None`, `next_fee(-1)` → `ValueError`, short ladders, the first broken guardrail wins (order matches the reference) |
| `limits`: `limit_check`, `addis_date`, `addis_day_key`, `addis_month_key` | `test_limits.py`: daily checked before monthly; negative charge → `ValueError`; `20:59:59.999Z` → same Addis day, `21:00:00Z` → next day; month rollover at `…-31T21:00Z`; naive datetime → `ValueError`; fixed UTC+3 cross-checked against `zoneinfo("Africa/Addis_Ababa")` for every day 2020–2035 (test-only; skipped if no tz database) |
| `refunds`: `allocate_return`, `InsufficientRefundable` | `test_refunds.py`: newest first, skip full orders, exact fit, `amount <= 0` / `refunded > paid` / negative values / duplicate `order_id` → `ValueError`; exception carries `shortfall_santim` |
| `hashchain`: `h0`, `hn`, `iso_ms` | `test_hashchain.py`: `iso_ms` truncates µs and converts to UTC `Z`; malformed ISO (`+00:00`, no ms, µs) → `ValueError`; handle with `\|` or empty → `ValueError`; bad `prev` hex → `ValueError` |
| `phone`: `mask_msisdn`, `public_phone_mask` | `test_phone.py`: `"+251912345142" → "+251 9•• ••• •42"`; `+2517…` keeps `7`; `0912…`, `251912…`, too short/long, letters → `ValueError`; `public_phone_mask(msisdn, show_masked_phone=False) is None`; output never contains more than 3 of the input's 9 national digits (Hypothesis) |

## 2. Design

All functions are pure, fully typed, stdlib-only (`dataclasses`/`typing`, `hashlib`, `json`, `re`, `datetime`
for types and arithmetic only — never `.now()`). Money is `Santim = NewType("Santim", int)`. Times are integer
epoch milliseconds in `clock.py` (callers convert DB timestamps with `to_ms` / `from_ms`). Every function's
behaviour is identical to `tools/gen_golden.py` on the reference's valid input domain (proved by the parity
properties); where the reference silently accepts nonsense, core raises `ValueError` instead (see §5, D3).

| Module | Public API |
|---|---|
| `money.py` | `Santim`, `SANTIM_PER_ETB = 100`, `etb(n) -> Santim`, `format_etb(santim) -> str` |
| `clock.py` | `Phase(NamedTuple: from_s, reset_s)`, `DEFAULT_PHASES`, `DEFAULT_MAX_DURATION_S = 10_800`, `elapsed_ms(started_at, paused_total_ms, now)`, `reset_seconds(elapsed_ms, phases)`, `phase_index(elapsed_ms, phases)`, `hard_stop(started_at, paused_total_ms, max_duration_s)`, `new_deadline(started_at, paused_total_ms, current_deadline, now, phases, max_duration_s) -> (reset_s, deadline)`, `next_phase_at(started_at, paused_total_ms, now, phases) -> int \| None` (absolute ms the next phase starts, assuming no further pause; feeds `snapshot.nextPhaseAt` / `phase.soon`), `to_ms(dt)`, `from_ms(ms)` |
| `fees.py` | `DEFAULT_LADDER_SANTIM`, `DEFAULT_ENTRY_FEE_SANTIM`, `fee_for(bid_number, ladder)`, `next_fee(bids_used, ladder) -> Santim \| None`, `max_spend(entry, ladder)`, `validate_ladder(ladder_etb, entry_etb) -> LadderCheck` (`Literal["OK", "LADDER_LENGTH", "FEE_NOT_POSITIVE", "FEE_ABOVE_50", "NOT_NON_DECREASING", "STEP_ABOVE_1_7X", "ENTRY_OUT_OF_RANGE", "TOTAL_ABOVE_200"]`) |
| `limits.py` | `limit_check(...) -> Literal["OK", "LIMIT_REACHED_DAILY", "LIMIT_REACHED_MONTHLY"]`, `addis_date(ts) -> date`, `addis_day_key(ts) -> "D:2026-11-18"`, `addis_month_key(ts) -> "M:2026-11"` (exactly the `spend_counters.period` format in TDD §4) |
| `refunds.py` | `RefundableTopup(NamedTuple: order_id, paid_santim, refunded_santim)`, `allocate_return(topups_newest_first, amount) -> list[tuple[str, Santim]]`, `InsufficientRefundable(ValueError)` with `.shortfall_santim` |
| `hashchain.py` | `h0(drop_id, start_at_iso, ladder_santim, phases) -> hex`, `hn(prev, drop_id, seq, handle, bid_number, accepted_at_iso) -> hex`, `iso_ms(dt) -> "2026-12-01T17:00:12.345Z"` |
| `phone.py` | `mask_msisdn(msisdn) -> str`, `public_phone_mask(msisdn, show_masked_phone) -> str \| None` (the one place the opt-in gate lives, so B08 can't forget it) |

## 3. Files

**Add**
- `app/core/{money,clock,fees,limits,refunds,hashchain,phone}.py`
- `tests/golden/_golden.py` (CSV loader: skips the `#` line, parses the header comment for `drop_id`/`start_at`) and `tests/golden/test_{clock,phase,fee_ladder,ladder_validation,limits,refund_alloc,hash_chain}_cases.py`, `tests/golden/test_golden_coverage.py`
- `tests/unit/core/__init__.py`, `tests/unit/core/test_{money,clock,fees,limits,refunds,hashchain,phone}.py`
- `tests/property/__init__.py`, `tests/property/_settings.py` (`PROPERTY = settings(max_examples=500, …)`), `tests/property/test_{clock,fees,refunds,phone}_props.py`, `tests/property/test_reference_parity.py` (imports `tools.gen_golden`; also asserts core `DEFAULT_*` == reference defaults)
- `tests/meta/test_core_purity.py` (AST allowlist of imports + ban on `now()` / `utcnow()` / `today()` / `time.time()` / `time.monotonic()` calls in `app/core`, with self-tests proving it fails)
- `docs/tasks/B02/report.md` (at the end)

**Change**
- `app/core/README.md` — public API table and the purity rules
- `pyproject.toml` + `uv.lock` — dev dependency **`pytest-cov`** (needed to measure criterion 4's 100% coverage; pulls in `coverage`, no runtime deps) and a `[tool.coverage]` section (source `app/core`, branch on)
- `Makefile` — `verify`'s pytest run gets `--cov=app/core --cov-branch --cov-report=term-missing --cov-fail-under=100`. `make check` is unchanged (it stays fast); CI already runs `make verify`

**Not changed**
- No migrations, no `contracts/` changes (no `CHANGELOG.md` bump), golden CSVs and `tools/gen_golden.py` untouched (`make golden` stays clean).
- `.importlinter` is unchanged: the `core-is-pure` contract already forbids every `app.*` package and the I/O libraries. Grimp doesn't model the standard library, so `os`/`socket`/`time` etc. are covered by the new AST test instead.

## 4. Order of work (tests first)

1. Branch `task/B02`; add `pytest-cov`, `uv lock`.
2. Golden tests + guard → commit (red: modules missing).
3. Unit tests + property/parity tests + purity meta-test → commit (red).
4. Implement `money`, `clock`, `fees`, `limits`, `refunds`, `hashchain`, `phone` → green, one commit per module or two.
5. README, Makefile coverage gate → `make check`, `make verify`, `make golden`.
6. Reviewers: **ledger-money** (fees, limits, refunds, money), **concurrency-clock** (clock maths, µs→ms truncation, Addis day keys), **security-privacy** (phone mask, hash-chain canonical form), **contract-keeper** (golden/contract alignment). Address findings.
7. `report.md`. **There is no git remote yet** (B01 follow-up), so I can commit on `task/B02` but can't open the PR until one is added.

## 5. Decisions I'm making (say if you disagree)

- **D1 · Addis time = fixed UTC+03:00**, not `zoneinfo`. Ethiopia has had no DST or offset change since 1936; a fixed offset is pure (no tz-database file read), and a test cross-checks it against `zoneinfo("Africa/Addis_Ababa")` for 2020–2035.
- **D2 · ms truncation.** `to_ms` and `iso_ms` **floor** microseconds (same as `date_trunc('milliseconds', …)` in Postgres). B06/B07 must use these helpers, never `round()`.
- **D3 · Stricter than the reference on invalid input** (golden rows unaffected; parity tests use the valid domain): `allocate_return` raises `ValueError` for `amount <= 0`, negative values, `refunded > paid`, or a duplicate `order_id` (the reference would skip or double-count); `hn`/`h0` reject non-canonical ISO strings, an empty handle or one containing `|` (that would make the `|`-joined canonical form ambiguous), and `prev` that isn't 64 lowercase hex; `etb`/`format_etb` reject `float`/`bool`/`Decimal` at runtime too.
- **D4 · `mask_msisdn`** accepts only E.164 `+2519XXXXXXXX` / `+2517XXXXXXXX` and keeps the real first national digit (`+251 7•• ••• •42` for a 7-prefix number). Anything else raises `ValueError` — it never falls back to showing the input. B04 normalises MSISDNs to E.164 at login.
- **D5 · `format_etb`**: whole ETB → `"ETB 1,250"`; fractional → `"ETB 12.50"`; negative → `"-ETB 5"`. It's for backend text (SMS, admin CSV); the mini-app formats its own (localised) strings.
- **D6 · Phase lists are not validated in B02** (sorted, first `from_s = 0`, reset ≥ 30 s per PRD §4.3). Core follows the reference's "last matching phase in list order" semantics and only rejects an empty list. Phase guardrails belong with the admin drop-create task (they need an error code in the contract).

## 6. Conflicts between docs (not resolved silently)

| # | Conflict | Where | What B02 does | Needs |
|---|---|---|---|---|
| C1 | Limit rejection code: `LIMIT_REACHED` vs `LIMIT_REACHED_DAILY` / `LIMIT_REACHED_MONTHLY` | TDD §3.3, §5.2, §5.5 say `LIMIT_REACHED`; `openapi.yaml` `ErrorCode`, `limits_cases.csv` and `spec.md` use the split codes | Follows contract + golden + spec (split codes) | Confirm; TDD §3.3/§5.x text should be updated |
| C2 | Pause total units: `paused_total_s int` vs milliseconds | TDD §4 `drops.paused_total_s`, §5.1, §5.3 use seconds; `clock_cases.csv` (`paused_total_ms`), `spec.md` and WS `paused.pausedTotalMs` use ms | Core takes ms | **Settled 20 Nov 2026 → ms (ADR-008).** Was: decide before B03: I recommend `drops.paused_total_ms bigint` — seconds would shift phase boundaries and the hard stop by up to 1 s per pause and couldn't fill `pausedTotalMs` |
| C3 | Per-drop ceiling: ladder ≤ ETB 200 (max spend 158) vs entry + ladder ≤ ETB 200 (max 168) | PRD §4.2, §8 vs TDD §0 #1, §3.4, `ladder_validation_cases.csv` | Follows TDD + golden (entry included), as the PRD status note says | Nothing for B02 — the PRD update is pending |
| C4 | Ladder validation units: ETB vs santim | `spec.md` / golden `validate_ladder(ladder_etb, entry_etb)` take whole ETB; admin `CreateDrop` sends `ladderSantim` / `entryFeeSantim` (any integer, DB allows 0–5000) | Implements the ETB function per spec | **Open question for the admin task:** are non-whole-ETB fees (e.g. 250 santim) allowed? If not, the admin path rejects them as `LADDER_INVALID` before calling `validate_ladder`; if yes, the golden rules need a santim version (generator change + frontend notice) |
| C5 | Hash-chain canonical form | TDD §8.1 writes `‖` (concatenation) and §4 stores phases as `[{"from_s":…,"reset_s":…}]` and `last_bid_hash` as `bytea`; the golden generator joins fields with `\|`, serialises phases as `[[0,300],…]` and uses hex strings | Follows golden (law): `\|` join, `[[from_s,reset_s],…]` JSON, lowercase hex. Callers convert `bytea` ↔ hex | Note for B06/B11 and the public verifier; TDD §8.1 wording could say "`\|`-joined" |

## 7. Risks

- **Reference drift.** If `tools/gen_golden.py` changes rules, the golden rows *and* the parity properties catch it; core `DEFAULT_*` constants are asserted equal to the reference's.
- **`make check` time.** ~15 properties × 500 examples of pure maths should add ≈ 1–2 s; I'll measure, and if it breaks the ~5 s budget I'll propose a lower example count for `check` (500 stays in `verify`) rather than mark them slow silently.
- **`uv lock` needs network** to add `pytest-cov`. If it's blocked I'll stop and ask.
- **Out-of-domain stricter checks (D3)** could surprise a caller that passes e.g. a `+00:00` ISO string; that's intended — failing loudly beats a hash the public verifier can't reproduce.

## 8. Follow-ups (outside B02)

- Phase guardrails + santim ladder entry point (admin drop-create task) — see D6, C4.
- Resume maths `deadline = now + max(remaining_at_pause, reset_s)` capped at the hard stop (TDD §5.3) — B07; can be added to `clock.py` with golden rows via the generator.
- Daily root hash `sha256("|".join(sorted(final_hashes)))` — B11.
- `drops.paused_total_ms` naming — B03 (C2).

## 9. Review addendum (after implementation)

The four reviewers (ledger-money, concurrency-clock, security-privacy, contract-keeper) found no blockers.
What changed in B02 because of them is in `report.md`. This section corrects the plan and adds the doc
conflicts they found, so the record stays in one place.

**Corrections to §1–§6**
- The helper is `elapsed_since_start_ms`, not `elapsed_ms` (§2). §1 cites `MyTicket`; the schemas are
  `MyDropState` and the WS `you` event.
- `next_phase_at` now also takes `max_duration_s` (it never points past the safety stop), and core gained
  `start_deadline`, `validate_ladder_santim`, `is_canonical_handle`, `require_int`, `require_ladder`,
  `require_phases`.
- C2: the WS field is `snapshot.pausedTotalMs` / `resumed.pausedTotalMs` (there is no `paused.pausedTotalMs`).
- C3: the PRD's ETB 200 ceiling is §4.2; the "ETB 158" statements are PRD §1.1, §4.1, §7.2, §11.3.
- C4: the admin schema is `AdminDropCreate`; the admin drop task is B05. Until C4 is decided,
  `validate_ladder_santim` raises on non-whole-ETB amounts (B05 maps that to `LADDER_INVALID`).
- C5: TDD §5.2 has a third form, `sha256(drops.last_bid_hash || canonical(...))` (raw bytea). Core follows
  golden: `|`-joined, lowercase hex.
- §8: TDD §5.3's resume rule is **not** capped at the hard stop (see C8). The plan wrongly said it was.

**New conflicts and open questions**

| # | Conflict / gap | Where | What B02 does | Needs |
|---|---|---|---|---|
| C6 | Do free-token bids go through the spend limits? | TDD §5.2 runs the limit check in the balance branch only. `limit_check(charge=0)` is still "OK" at exactly the limit but "LIMIT_REACHED_DAILY" over a just-lowered limit | Documents "spent **before** this charge"; leaves the token rule to B06 | B06 decision. Recommendation: token bids skip `limit_check` (no ETB moves); a token bid that falls back to balance is checked with the real fee |
| C7 | Guardrail reasons have no place on the wire | `validate_ladder` returns 7 reason codes; `ErrorCode` has only `LADDER_INVALID`; `Problem` has no reason field (`errors` is VALIDATION-only); B05 spec says "422 LADDER_INVALID with reason" | Nothing (no contract change in B02) | B05: additive contract change (e.g. `Problem.reason`), patch bump + frontend note |
| C8 | Resume can push the deadline past the hard stop | TDD §5.3 `deadline = now + max(remaining_at_pause, reset_s)` is uncapped. Then the next bid's `min(…, hard_stop)` *shortens* the clock (now refused: `new_deadline` raises when `current_deadline > hard_stop`) | Guard in `new_deadline`; resume maths not in B02 | B07: cap resume at the new hard stop; add golden rows via the generator |
| C9 | The public log can't reproduce the chain on its own; h0 omits two published rules | `log.csv` / `PublicBid` have no `bidNumber` (hashed in every `hn`) or `prevHash`; `bids` has no handle snapshot, so a handle rename breaks old chains; h0 covers ladder + phases but not `entry_fee_santim` or `max_duration_s`; the golden header doesn't list row 0's ladder/phases | Pins the canonical strings in a test; rejects non-canonical handles | B03/B06: handle snapshot on `bids`. B11: add `bidNumber`/`prevHash` to the log contract. Product: should h0 commit to entry fee and safety stop? (generator change + golden regen + frontend/verifier notice) |
