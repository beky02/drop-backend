# The database clock decides

**Status:** accepted · 19 Nov 2026

## Decision
All deadline maths uses clock_timestamp() inside the transaction that holds the drop row lock.

## Why
Several app processes have drifting clocks; one authority avoids ambiguous 'late' bids and makes the bid-vs-close race decidable.

## Consequences
Every bid/close/join path needs a DB round trip for time (it already has one).

## Amendment · 23 Nov 2026 (B15, D1 = A): a drop's time never goes back
A bid's time is **the database clock, never earlier than the drop's last bid**: under the drop lock, the later
of `clock_timestamp()` and the last bid's `accepted_at` (the drop's `started_at` before the first bid). That one
time is the bid's `accepted_at` and is used for every check in it (TOO_LATE, the phase, the limits, the new
deadline). The same millisecond as the previous bid is allowed.

Why: when the database host's clock steps back during a drop (seen on 22 Nov 2026 in dev: macOS stepped back
120–330 ms, and Docker's VM followed), the next bid would get an earlier time than the bid before it. The public
bid log (TDD §8.1) would show a later bid with an earlier time, and the `bid_hash_chain` invariant fails.

Consequences:
- After a step back of Δ, the drop's time stands still for up to Δ: bids carry the last bid's millisecond, none
  is refused, and the clock can't run out until the database catches up. Times along a drop's chain never go
  down.
- The last bid time is read in the statement that already reads the clock (the registration lock, which starts
  after the drop lock is granted, so its snapshot has every committed bid): no extra round trip.
- `BidTimings.clock_behind_ms` and a `bids.clock_behind` log line say by how much the clock was behind.
- The engine's close and sweeper keep the raw clock: a step back only delays a close by up to Δ.
- The database host must slew its clock, not step it (`infra/README.md`).
- Rejected alternatives: refuse bids while the clock is behind (503 in what may be the final second), or accept
  the backward time (the public log shows a later bid with an earlier time).

## Amendment (B21b, 28 Nov 2026): a pause on the drop's time, a resume never before its pause
A pause is a moment in the drop's time too: under the drop lock it takes `bid_now(clock, last bid's accepted_at)`
(`started_at` before the first bid), read in its own statement after the lock is granted (so it sees a bid it waited
behind). After a step back of the database clock a pause can't be stamped before the last bid (the resume would give
the step as extra time and could use an earlier phase's reset: B26a concurrency-clock NIT 2). A resume read while the
clock is behind its pause answers 503 with `Retry-After` and changes nothing (the approval stays PENDING; approve
again): resumed at the pause instead, the next bids, on the floor above (the last bid), could be stamped before the
resume, at a live time before the pause's, and take an earlier phase's reset (B21b concurrency-clock MINOR 2). Before,
that resume was `resume_deadline`'s precondition failure, a 500. Both log `lifecycle.clock_behind` (drop, command,
`behind_ms`), as a bid logs `bids.clock_behind`. The command is still checked against the raw clock first; it decides
the same, since every writer of `deadline_at` leaves it after the last bid (a new one must too). The approval's own
times (expiry, `approved_at`), the cancel and the engine's start, close and `phase.soon` keep the raw clock.
Left (BACKLOG): a step back **after** a resume. A bid or a pause then takes the floor above (the last bid, or the
start), which a resume doesn't move, so it can be stamped before the resume, at a live time before the pause's, and
take an earlier phase's reset (up to the difference between two resets of extra clock). Closing it needs one stored
time floor (a `drops` column every bid, pause and resume sets, read by the bid lock and the pause instead of the last
bid): a migration on a bid table.

## Amendment (B21f, 29 Nov 2026): one stored time floor
Closes "Left" above. **`drops.time_floor_at`** (migration 0020) is the drop's time floor: the time of its latest
start, bid, pause or resume.
- **Writers.** The engine's start, every bid, pause and resume set it, in the UPDATE each already runs. None moves
  it back, and the bid's and the resume's UPDATE never lower `deadline_at` either (WHERE guards; a miss is a caller
  bug). A live join and a cancel write none.
- **Readers.** A bid, a pause, a cancel and a live join take `bid_now(clock, floor)`. They read the floor as
  `greatest(time_floor_at, started_at)` in their own drop lock statement. In READ COMMITTED a `FOR UPDATE` that
  waited re-reads the row's newest version, and expressions of its columns with it, so the floor is current after
  the wait. That is why it can sit in the lock statement, where B15's last-bid subquery could not: a subquery keeps
  the statement's snapshot from before the wait.
- **What closes.** After a resume, a step back stamps no bid or pause before the resume, so it can't take an earlier
  phase's reset. B21d's nightly `bid_hash_chain` then places every resume exactly by time.
- **What stays.** A resume still answers 503 + `Retry-After` while the clock is behind its pause (B21b). The engine's
  start, close and `phase.soon` keep the raw clock.
- **The cancel** decides at the floored time, logs `lifecycle.clock_behind` and writes that time as the audit row's
  `cancelledAt`. Its public `endedAt` is still the audit row's own time (the owner's call: BACKLOG).
- **Ops.** Migrate and roll out the code between drops (0020 refuses while a drop is LIVE or PAUSED), with no drop
  starting in between. Roll the code back or forward only between drops too: old code doesn't move the floor, so a
  drop it started or bid on keeps a floor behind its bids. A clock step back could then stamp a bid before an earlier
  one, which only the nightly `bid_hash_chain` would catch (review MINOR 1). To undo 0020, roll the code back first
  (the new code selects the column).
