# modules/public_log

The public bid log, the drop result, the winners list, the share page and the daily roots (TDD §7.4, §8.1). **Task:** B11, B19b
(the result's V2 fields, the log newest first; contract 0.13.9), B23a (`GET /winners`; contract 0.13.10), B23e (the
share page; contract 0.13.14) ·
**Status:** done.
Import `app.modules.public_log.interface` only. Owns `daily_roots` and `daily_root_drops` (migration 0012,
append-only); reads `drops`, `bids`, `awards`, `registrations`, `audit_log` the way `modules/invariants` does (plan
D5): never written, always inside the caller's REPEATABLE READ snapshot.

| Route | What |
|---|---|
| `GET /drops/{dropId}/bids?afterSeq=&limit=` · `?order=desc&beforeSeq=&limit=` | `PublicBid` items, 1–500 (default 100): oldest first with `seq > afterSeq` (exclusive), or newest first (B19b) with `seq < beforeSeq` (exclusive; none: the newest page), one fixed statement each on `UNIQUE (drop_id, seq)`. Any `afterSeq` with `order=desc` (even 0), or `beforeSeq` without it → 422 `VALIDATION` before a connection is taken (plan D2). The handle hashed with the bid, `bidNumber`, `acceptedAt`, `prevHash`, `hash`; `phoneMask` by the bidder's **current** opt-in (`users.public_identities`). No session; any public drop; 404 unknown/DRAFT. |
| `GET /public/drops/{dropId}/log.csv` | `seq,handle,bid_number,accepted_at,prev_hash,hash`, row 0 the genesis (`0,,,,,<hash_0>`), CRLF (plan D3, the golden file's layout). Header only before the start. |
| `GET /drops/{dropId}/result` | `DropResult` for AWARDED, NO_WINNER, FULFILLED, FORFEITED, CANCELLED, POSTPONED; 409 `INVALID_STATE` otherwise (D4). `finalHash` = `last_bid_hash` or the genesis. B19b: `code`; `endedAt` by the daily roots' rule (`closed_at`, or the first `drop.cancelled` audit time for a drop cancelled with a chain, else null); `winningBid` (the award's bid: seq, the hashed handle, `acceptedAt`); `bidderCount` (distinct `bids.user_id`); `winnerBidsUsed` and `winnerSpentSantim` from the winner's registration (entry fee + `spent_santim`, as their `mine`); `winnerPhoneMask` read now through `users.public_identities` (opt-in, current choice). Optional session: `mine` (any registration status) and `refundedSantim` (`wallet.drop_refunds`, CANCELLED / POSTPONED). Not capped: the drop, the award joined with its bid and the winner's registration, the bidder count (only with bids), the cancel time (only for a drop cancelled after its start), the winner's identity, then the caller's own rows. |
| `GET /public/hash/daily/{date}` | The stored root of an Addis day; 404 until published; `YYYY-MM-DD` only (422). |
| `GET /share/{code}` (and HEAD) | B23e (contract 0.13.14): the share page, served by the share host's ingress as `https://<SHARE_HOST>/d/<code>` (`share_page.py`, pure). `code` is read by `core.drop_codes.parse`; a non-code is 404 HTML without a database read. A **link-preview crawler** (`share_page.is_preview_agent`, a fixed list on `User-Agent`) gets 200: Open Graph and Twitter tags from the drop read through `drops.interface.get_public_by_code` (a DRAFT or unknown code: 404 HTML), English, the product's name and image (`imageMedium`, else the main one, https only), the start and entry fee or the state's line, never the winner or anything about the sharer or the visitor (O25), and a link to the app. **Anyone else** gets 302 to `https://<WEB_HOST>/drop?code=<canonical>` with no database read. Every answer is HTML with `share_page.HEADERS` (a CSP that lets nothing load or run, `nosniff`, `no-referrer`, `Vary: User-Agent`) and the app's `no-store`: the share host makes its 200 and 302 cacheable 60 s (plan D2). Crawler reads have their own cap (`router.SHARE_MAX_IN_FLIGHT`, 2: one indexed lookup each, and the three public caps leave half the pool to bids; made on the first one: 503). |
| `GET /winners?cursor&q=` | B23a: `Winner` items, pages of 20: drops won (AWARDED, FULFILLED, FORFEITED: O23), newest `closed_at` first, ties by id descending; one of four fixed statements (`repo._WINNERS`: with or without the cursor, with or without `q`) joining the product, the award, its bid and the winner's registration (an award without one is left out: the invariants report it). `winnerHandle` = the handle hashed with the winning bid (= the result's); `winnerBidsUsed` / `winnerSpentSantim` = the registration's, as the result reads them (gross, before any refund); `winnerPhoneMask` through `users.public_identities` (current opt-in); `deliveryPhotoUrl` null until B23c. The cursor is base64url JSON `{c: closed_at ms, i: id}`, not bound to `q`. `q` (trimmed, 1–60, no control character) = the product name (ILIKE, `\ % _` escaped) or the exact code (`core.drop_codes.parse`); it reads no `users` column (no search by phone). Bad cursor or `q` → 422 before a connection. Public (no auth dependency); under the log reads' cap (`PUBLIC_LOG_MAX_IN_FLIGHT`, 503). No index serves the order yet (fine at demo scale). |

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
