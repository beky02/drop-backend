# modules/public_log

The public bid log, the drop result and the daily roots (TDD §7.4, §8.1). **Task:** B11, B19b (the result's V2
fields, the log newest first; contract 0.13.9) · **Status:** done.
Import `app.modules.public_log.interface` only. Owns `daily_roots` and `daily_root_drops` (migration 0012,
append-only); reads `drops`, `bids`, `awards`, `registrations`, `audit_log` the way `modules/invariants` does (plan
D5): never written, always inside the caller's REPEATABLE READ snapshot.

| Route | What |
|---|---|
| `GET /drops/{dropId}/bids?afterSeq=&limit=` · `?order=desc&beforeSeq=&limit=` | `PublicBid` items, 1–500 (default 100): oldest first with `seq > afterSeq` (exclusive), or newest first (B19b) with `seq < beforeSeq` (exclusive; none: the newest page), one fixed statement each on `UNIQUE (drop_id, seq)`. Any `afterSeq` with `order=desc` (even 0), or `beforeSeq` without it → 422 `VALIDATION` before a connection is taken (plan D2). The handle hashed with the bid, `bidNumber`, `acceptedAt`, `prevHash`, `hash`; `phoneMask` by the bidder's **current** opt-in (`users.public_identities`). No session; any public drop; 404 unknown/DRAFT. |
| `GET /public/drops/{dropId}/log.csv` | `seq,handle,bid_number,accepted_at,prev_hash,hash`, row 0 the genesis (`0,,,,,<hash_0>`), CRLF (plan D3, the golden file's layout). Header only before the start. |
| `GET /drops/{dropId}/result` | `DropResult` for AWARDED, NO_WINNER, FULFILLED, FORFEITED, CANCELLED, POSTPONED; 409 `INVALID_STATE` otherwise (D4). `finalHash` = `last_bid_hash` or the genesis. B19b: `code`; `endedAt` by the daily roots' rule (`closed_at`, or the first `drop.cancelled` audit time for a drop cancelled with a chain, else null); `winningBid` (the award's bid: seq, the hashed handle, `acceptedAt`); `bidderCount` (distinct `bids.user_id`); `winnerBidsUsed` and `winnerSpentSantim` from the winner's registration (entry fee + `spent_santim`, as their `mine`); `winnerPhoneMask` read now through `users.public_identities` (opt-in, current choice). Optional session: `mine` (any registration status) and `refundedSantim` (`wallet.drop_refunds`, CANCELLED / POSTPONED). Not capped: the drop, the award joined with its bid and the winner's registration, the bidder count (only with bids), the cancel time (only for a drop cancelled after its start), the winner's identity, then the caller's own rows. |
| `GET /public/hash/daily/{date}` | The stored root of an Addis day; 404 until published; `YYYY-MM-DD` only (422). |

**Publishing** (`publish_daily_roots(engine, *, alert, max_days, now)`, the worker's job every 5 minutes):
- The next day is the day after the last published one, or the Addis day of the first drop that ended.
- It waits until the day's end + `PUBLISH_DELAY` (5 min: 00:05 Addis), and while a LIVE drop's deadline is before
  the day's end (it will close into it). The overdue check runs before the drops are read.
- A day's drops (`day_drops`, D1): closed ones by `closed_at`; CANCELLED ones that had started by the time of their
  `drop.cancelled` audit row. POSTPONED drops and drops cancelled before the start have no chain.
- `verified_heads` recomputes every chain with `core.hashchain.verify_chain` (genesis from the frozen terms, links,
  hashes, times) and checks it against `last_bid_hash` / `genesis_hash` / `last_seq`. A failure logs ids only,
  alerts Sentry and stops at that day; the next run tries again.
- Root = `core.hashchain.daily_root` (sorted hex joined with `|`; empty day `sha256("")`), inserted with its drops in
  one transaction. A session advisory lock keeps runs apart; the day's PRIMARY KEY backs it.

The nightly invariants `daily_root_mismatch` and `genesis_mismatch` (modules/invariants) re-check published days and
every genesis.
