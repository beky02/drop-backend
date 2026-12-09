# B38 — Each bid's clock in the bid log

**Status:** built on `task/B38` (9 Dec 2026; report.md), waiting for /pm's merge. Proposed 9 Dec 2026 by /pm. drop-frontend's PM asked for it for the owner's Winner detail page (F103,
phone and desktop). /pm proposed the shape on 9 Dec. Their contract request is
`../drop-frontend/docs/contract-requests/029-bid-clocks.md` (their main `3ec83970`), which uses that shape unchanged.
Match it, and list any difference in `plan.md`. It starts on the owner's go in /pm's session.
**Depends on:** B19b (the results and the bid log), B21b (the players-only bid log, paused times), B26a (no hard
stop).
**Read first:**
- CLAUDE.md: rules 2, 4 and 7, the architecture boundaries, "Don't edit applied migrations".
- `contracts/openapi.yaml`: `PublicBid`, `GET /drops/{dropId}/bids` (the players-only log while live, B21b),
  `GET /public/drops/{dropId}/log.csv`, `DropResult`, and the bid log's end note on pauses and the engine's start.
- Migration 0001's `bids` (`accepted_at`, `deadline_after`) and `drops` (`paused_total_ms`, `paused_at`). How
  pause and resume move `deadline_at` (`app/modules/lifecycle`), and what they record: audit rows, outbox events.
- `app/core/clock.py` (`bid_now`, the time floor), B21b's and B21f's specs.

## Why
The Winner detail page's bid log shows each bid's clock, "0:03 → 0:10": the time left when the bid was accepted,
then the reset it gave. The clock turns red at 0:01 or less. `PublicBid` has no clock. The app can't work it out
from `startAt` and the phases, because pauses and a late engine start move them.

## Scope
Additive. Contract 0.13.47 (patch, or the next free patch after B37's 0.13.46). No money moves, and no flag is
needed.
1. **`PublicBid.resetS`:** integer ≥ 1, the reset this bid gave: `deadline_after − accepted_at` in whole seconds.
   Both columns are stored, so it's exact. The plan shows the division is exact (both are ms-aligned; the engine
   sets `deadline_after` from a whole-second reset) and says what happens if a row's isn't.
2. **`PublicBid.clockLeftMs`:** integer ≥ 0, the time left on the deadline in force when the bid was accepted.
   - For bid n > 1, that's the previous bid's `deadline_after`, moved by any pause between the two bids, minus this
     bid's `accepted_at`.
   - For bid 1, it's the drop's first deadline, from its start and the first phase's reset, moved by any pause
     before it.
   - **Pauses are the work.** `drops` keeps only `paused_total_ms` and the current `paused_at`, not each pause.
     The plan finds where each pause and resume and its times are recorded: `audit_log`, the outbox, or the
     resume's own deadline move. It picks one of:
     - **(a)** Derive at read from records that already exist. This is preferred: no migration, and old drops get
       it too.
     - **(b)** Store it going forward: a new nullable column on `bids`, written in the bid's transaction. That's a
       migration on a table the bid transaction uses, so B13d's perf rule applies. Old rows are null, or filled
       where (a) can.
   - If neither gives an exact value for a row, the field is null for that row, never a guess. In that case the
     contract makes `clockLeftMs` integer|null.
3. **Where:** on `GET /drops/{dropId}/bids` (the players-only log while live, the public one after) and wherever
   `PublicBid` is served. **`log.csv` and the hash chain don't change:** the fields aren't hashed, so
   `tools/verify_hash_chain.py` and the golden files are untouched.
4. **Privacy:** clocks are times, not personal data. The rows keep today's handle and phone-mask rules.

## Out of scope
- `log.csv` columns, the hash inputs, golden files.
- Public delivery steps or dates (request 022, the owner's call: public `deliveryStatus` is DELIVERED or null).
- A staff block (BACKLOG, "Staff and insider block before real users").

## Acceptance
- `resetS` matches the phase in force for bids in each phase, and for the LAST phase's 10 s.
- `clockLeftMs` is right:
  - for bid 1, bid n and back-to-back bids;
  - for a bid after a pause and resume (the pause doesn't count as time left used);
  - for a bid at the very edge (the time floor, B15), which gives 0 or a small value, never negative.
- Null only where the plan says it can't be exact, and tested.
- The log's existing tests, its CSV and the hash chain are unchanged.
- Contract with the CHANGELOG entry, and `make openapi` clean. Tests related to the task plus `make check`.
  `make gate` (and perf under option b) are owed per the standing rule.

## Size
S–M: about 2–3 h plus tests. Option (b) adds a migration and the perf rule.
