# B12i — `bid_hash_chain`'s placement in full, and a started drop's start row

**Status:** listed from B12d's close (3 Dec 2026): B12d's part B (its spec's placement scope, the optional items,
criterion 2), left at its plan, plus its report §6 item 1. Not approved yet.
**Depends on:** B12d (part A, merged `<merge>`: the start row as bid 0, `_recompute`, `_CLOCK_SQL`)
**Read first:** CLAUDE.md, `app/modules/invariants/README.md` (`bid_hash_chain`, `deadline_not_last_bid`),
`docs/tasks/B12d/` (spec, plan D1–D6, report §4–§6), the B21i plan §1.3–§1.4 and report §6,
`tests/property/test_b21d_bid_chain_props.py`, `tests/unit/test_b12d_bid_chain.py`, BACKLOG §4 "### B12i"

## Goal
The nightly chain checks each resume's place and time separately, and every started drop has the hash-chained start
row that its first bid is checked against, so no dev or test fallback remains. Detection only (no migration, no
contract, no perf path).

## Scope
- **The placement, the rest** (B21i plan §1.3–§1.4): flag each disagreement between a resume's `lastSeq` and its
  time: bid k's `accepted_at` ≤ its following pause's `pausedAt`, and the resume's time ≤ bid k + 1's `accepted_at`,
  including before the first bid (the start as bid 0) and after the last. Optionally, a warning kind for
  `resumedAt` ≠ `pausedAt + pausedMs`.
- **A started drop has its start row** (B12d report §6 item 1): an invariant like `cancel_unaudited`. The stand-in
  start (`tests/_bidders.start_drop`), `tools/seed.py`, `tools/seed_drop.py` and the tests that move drops to LIVE
  with `move_status` write the row; then B12d's D1 fallback (`_STAND_IN_ENVS`) goes.
- **Optional:** the `registrations_user_drop_idx` validity check (B22e); the old gate's refunds by count and sum
  (B12c ledger FYI, B12d D6); B18a's two invariants if the owner says yes (BACKLOG §3).

## Acceptance criteria
1. A resume whose `lastSeq` and time disagree is flagged (its own kind or `bid_hash_chain`, the plan decides),
   including before the first bid and after the last. An honest history never is: the property file, on B21f's
   rows and on rows from before B21f.
2. A drop with `started_at` and no ENGINE `drop.started` row (or with two, or with one off `drops.started_at`) is
   flagged in every environment, and the dev/test fallback is gone. The seed, `make seed-drop`'s data and every
   fixture state stay clean. The plan decides how the shared dev database's ~143 older drops without a start row
   are handled (re-seed, or the fallback kept for them).
3. `make invariants` is green on the seed, on `make seed-drop`'s data and on the B15/B21 clock-step suites' states.

**Size:** criterion 1 alone is S–M (~1–1.5 h): one file (`service.py`, 943 lines) and its unit and property tests.
Criterion 2 adds a wide gate: the stand-in reaches most slow files, so `make gate` is near-full and needs the
owner's word under the no-gate rule. Split there if L, criterion 1 first. **Panel:** concurrency-clock;
ledger-money if the refund count is taken. **Owner decisions:** none expected (B18a's invariants are the owner's
call, BACKLOG §3).
