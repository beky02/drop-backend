# B21c — The bid decision ceiling, and a repeat while the first request runs

**Status:** split from B21 by the project-lead (28 Nov 2026, the owner's standing approval); part 3 of 3 (B21a: the
players-only room; B21b: the bid log while live and `paused`). Not approved yet.
**Depends on:** B21a (contract order; the joint plan §6 runs no two of these parts, or another bid-path task, at
once). Either order with B21b.
**Blocks:** M2 (drop-frontend's V5 shows "Still checking" from `bid.decisionCeilingMs`)
**Read first:** `docs/v2-joint-plan.md` Appendix A6; drop-frontend's request 020 (repeat while in progress) and its
Appendix B row; `contracts/openapi.yaml` conventions ("A repeat while the first request with its key is still
running", the root `x-pending`), `POST /drops/{dropId}/bids` (its B21 `x-pending`), `Config.bid`;
`app/modules/bids` (router, service), `app/shared/idempotency.py`; ADR-012 (bid timing); B18's contract-keeper
review (`Config.bid`'s `x-pending`); B24's report Follow-ups 2

## Goal
A bid always gets a decision within a written ceiling, and every keyed route answers a same-key repeat at once.

## Scope
**Part 1, the ceiling:**
1. A bid is decided within `bid.decisionCeilingMs` (3000, `settings.bid_decision_ceiling_ms`, served today) of
   arriving, or answered 503 `INTERNAL` + `Retry-After` with nothing stored (no `bid_attempts`, `bids`,
   `ledger_entries` or projection row): the bid's transaction carries a `statement_timeout` from the time left
   (PostgreSQL 16 has no `transaction_timeout`), set without an extra round trip on the hot path. The bid's own
   deadline comparisons stay on `clock_timestamp()` / `bid_now`; the ceiling bounds work, it decides nothing.
2. A same-key repeat while the first runs gets the first's decision (UNIQUE on the key), and a fresh evaluation if
   the first timed out.
3. Contract: the bid's B21 `x-pending` and `Config.bid`'s `x-pending` removed (B18 contract-keeper).
4. **Fold-in** (BACKLOG §4, B24 Follow-ups 2 and its contract-keeper NIT): remove `bids.interface.bid_labels`,
   `BidLabel` (`app/modules/bids/labels.py`), their two exports in `app/modules/bids/interface.py` and the B09 line
   in `app/modules/bids/README.md:86` ("for wallet history labels").

**Part 2, 020** (see "Split line"):
5. Every keyed route answers a repeat while its key's first request runs with 503 `INTERNAL` + `Retry-After` at
   once (no wait, nothing stored, the first goes on), through one helper in `app/shared/idempotency.py`; joins
   keep their own (0.12.1). The root `x-pending` removed; the text names the routes. Request 020 answered.

## Criteria
1. A bid held past the ceiling (a forced lock wait on the drop row, both before and inside the transaction)
   answers 503 with `Retry-After`; afterwards the tables hold no row for it and the wallet is unchanged. A
   concurrency test; ledger invariants green.
2. A same-key repeat during the first: the first's decision when it commits; a fresh decision when it timed out.
   A test, forced both ways.
3. A bid that isn't held is unaffected: `make perf AB=main` shows `test_bid_tx_p95_under_5ms_at_200_per_s` and
   `test_bid_http_p95_reported` within the noise of `main` (numbers in the report).
4. `bid_labels` and `BidLabel` are gone; `lint-imports` and every test green; no caller left (`git grep`).
5. Part 2: for each keyed route, a repeat while the first holds its key answers 503 at once (a test per route
   family) and a repeat after it replays the stored response.
6. No `x-task: B21` mark or B21 `x-pending` is left in the contract after B21a–c (a mark test).

## Split line (proposed at scope: the whole is ~3 h)
Part 1 (B21c): scope 1–4, criteria 1–4, 6 (part 1's marks). Part 2 (B21e, proposed, no spec yet): scope 5,
criterion 5 and the root `x-pending`. The plan gate decides.

## Out of scope
The room, the lobby, the bid log and `paused` (B21a, B21b). The top-up route's in-progress answer (see D1).

## Gates
`make gate`. **`make perf AB=main`** (the bid path, B13): `test_bid_perf.py`, `test_bid_wallet_wait.py`,
`test_b09d_flood.py` and what else `make gate DRY=1` names. Reviews: concurrency-clock (the timeout, lock waits,
the try-lock), ledger-money (nothing stored on a timeout; keys on money routes), contract-keeper.

## Open decisions (plan gate)
- **D1** (part 2) `POST /wallet/topups` is keyed, but top-ups are phase 2 (parked: B09f, B09i, B09k, B09m). A: it
  takes the helper with every other keyed route (the shared module reaches it anyway). B: it keeps today's
  answer and its contract line ("still in progress: B21") is re-tagged to its phase-2 task. The owner's call
  (payments).
