# B02 — app/core — pure domain rules

**Depends on:** B01  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
All auction maths in pure, typed functions that reproduce `contracts/golden/*.csv` exactly. The frontend ports the same functions and tests against the same CSVs.

## Scope
- `app/core/money.py`: `Santim = NewType('Santim', int)`, `etb(n)`, formatting helper `format_etb(santim) -> "ETB 1,250"`.
- `app/core/clock.py`: `reset_seconds(elapsed_ms, phases)`, `phase_index(elapsed_ms, phases)`, `new_deadline(started_at, paused_total_ms, current_deadline, now, phases, max_duration_s) -> (reset_s, deadline)`, `hard_stop(...)`, `next_phase_at(...)`. Inputs/outputs in integer ms (callers convert DB timestamps).
- `app/core/fees.py`: `fee_for(bid_number, ladder)`, `next_fee(bids_used, ladder)`, `max_spend(entry, ladder)`, `validate_ladder(ladder_etb, entry_etb) -> "OK" | <code>` (codes as in CSV).
- `app/core/limits.py`: `limit_check(daily_limit, today_spent, monthly_limit, month_spent, charge) -> "OK" | "LIMIT_REACHED_DAILY" | "LIMIT_REACHED_MONTHLY"`; `addis_day_key(ts)`, `addis_month_key(ts)`.
- `app/core/refunds.py`: `allocate_return(topups_newest_first, amount) -> list[(order_id, santim)]` or raise `InsufficientRefundable`.
- `app/core/hashchain.py`: `h0(drop_id, start_at_iso, ladder_santim, phases)`, `hn(prev, drop_id, seq, handle, bid_number, accepted_at_iso)`; ISO format with milliseconds and `Z`.
- `app/core/phone.py`: `mask_msisdn("+251912345142") -> "+251 9•• ••• •42"`.
- Tests: `tests/golden/test_*.py` parametrized over each CSV (skip `#` comment line). Hypothesis properties: deadline never decreases; deadline ≤ hard stop; reset ∈ {phase resets}; cumulative fees never exceed `max_spend`; allocation sums to amount and never exceeds per-order room.

## Acceptance criteria
1. 100% of rows in all 7 golden CSVs pass.
2. Hypothesis properties above pass with ≥ 500 examples each.
3. `app/core` has zero imports from `app.*` or I/O libs (import-linter).
4. mypy --strict clean; 100% line coverage for `app/core`.
