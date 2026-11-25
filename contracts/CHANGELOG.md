# Contract changelog

## 0.12.2 — 2026-11-25
Patch bump (README rule: not breaking; the rest is additive). B12 (plan D5, D6; ADR-017): a database that can't be
reached answers 503 instead of 500; in staging and production the admin endpoints have an address of their own;
the answers the ingress gives itself are written down, and the three public log reads declare their 429. No route,
schema or `ErrorCode` changed.
**Frontend:** this version may be synced. **Mini-app:** nothing to change, as long as its public-log reads handle a
429 like any other (now declared there; the limit is per client address, so users behind one carrier NAT address
share it: back off, and keep the live view on the socket's snapshot). **Admin console:** in staging and
production, send `/admin/*` to the admin ingress's base URL (per environment, from ops) and everything else to
the public one: the admin ingress answers 404 to any other path, and 403 to an address outside its allowlist
(below). **Coming from 0.5.0** (the last sync): read 0.6.0 to 0.12.2, and where two entries differ the newer wins.

**Changed**
- **Any operation, 503 (was 500):** a request that can't reach the database for a moment (a refused or lost
  connection, a database failover or restart, a standby that refuses writes, too many connections, or every
  connection of the server busy for about 2 s, a server setting) answers 503 `INTERNAL` with `Retry-After`, like
  any other brief overload. Before 0.12.2 it answered 500 `INTERNAL`, and when every connection was busy it first
  waited up to 30 s. As with other 503s (top-ups, webhooks and `POST /auth/telebirr` keep their own notes), this
  request changed nothing: retry after the delay with the same Idempotency-Key. (A database address that stops
  answering altogether can still end in the ingress's 504: a lost answer.)
- **Any operation, 500:** a request that lost its database connection while saving a change, or after part of it
  was saved, answers 500 `INTERNAL`: the change may or may not have been saved, as when a response is lost. Retry
  with the same Idempotency-Key, which returns the stored response if it was saved (bids: a 500 is now named as an
  answer to retry with the same key). `POST /auth/refresh` keeps its own rule: after a 500, log in again.
- **Admin endpoints:** in staging and production they are served only by the admin ingress (an address of its own,
  through the VPN or an IP allowlist; ADR-010 already put them behind it). On the public address every `/admin/*`
  path answers 404 `NOT_FOUND`. The admin ingress serves `/admin/*` only (any other path: 404) and answers 403
  `FORBIDDEN`, without `detail`, to an address outside its allowlist. **Admin console:** `/admin/*` to the admin
  ingress's base URL, everything else to the public one. Locally one process still serves every path.

**Added (documented, not new behaviour of the API)**
- **The ingress's own answers** (conventions): 400 `VALIDATION` for an encoded `/`, `.`, `\` or NUL, `//`, a `.`
  or `..` segment, or a `#` in the path; 404 `NOT_FOUND` for a path it doesn't serve; 413 `VALIDATION` for a body
  over 16 KiB
  (8 KiB on the webhook, 64 KiB on the admin ingress); 403 `FORBIDDEN` for a webhook from an unknown sender or for
  the admin ingress from outside its allowlist; 429 `RATE_LIMITED` with `Retry-After`. All problem+json with
  `Cache-Control: no-store`. Its 502 and 504, and its 400 or 414 for a request line or header too long to read,
  are nginx's own pages without a problem body or `Cache-Control`: a 502 or 504 is a lost answer.
- **429 on the public log reads:** `GET /drops/{dropId}/bids`, `GET /public/drops/{dropId}/log.csv` and
  `GET /public/hash/daily/{date}` are limited per client address at the ingress (Rate limits) and now declare the
  429: retry after `Retry-After`.

No `ErrorCode` added. No golden CSV changed. No WebSocket message changed (a `/live` handshake over the sockets one
address may hold at once answers 429 at the ingress: reconnect as after any close).

## 0.12.1 — 2026-11-24
Patch bump (README rule: not breaking). B09l: wording only. No route, schema, status or header changed.
**Frontend:** this version may be synced. Nothing to change. **Coming from 0.5.0** (the last sync): read 0.6.0 to
0.12.1, and where two entries differ the newer wins.

**Changed (same statuses, same retry rule)**
- **`POST /drops/{dropId}/registrations`, 503:** while one join of a user to a drop is in progress, another join of
  the same user to the same drop, **with the same key or another**, answers 503 `INTERNAL` with `Retry-After` at
  once, without waiting: nothing charged or stored, retry with its key. Before 0.12.1 a same-key join waited for
  the first one, and a join with another key queued behind it. While registration is open the retry gets the
  stored answer (the same key, if the first one succeeded), 200 `ALREADY_JOINED` (another key, after the first one
  succeeded), or is evaluated again (the first one failed). A join that finds the user's wallet busy waits at
  most 50 ms for it, then answers the same 503, as since 0.10.1.
  **Frontend:** nothing to change; a double tap can see this 503. If the retry of a double tap answers 409
  `JOIN_CLOSED` (the start passed in that second), trust the first answer's 201, or `isRegistered` from
  `GET /drops/{dropId}/me`.
- **`POST /drops/{dropId}/bids`, 503:** each of a busy bid's tries counts against the per-user cap across drops
  (see Rate limits). Once that is used up, the bid answers its 503 `INTERNAL` with `Retry-After` without trying
  again. **Frontend:** nothing to change.

No `ErrorCode` added. No golden CSV changed. No WebSocket message changed.

## 0.12.0 — 2026-11-24
Minor bump (README rule: breaking while < 1.0). B11: the public bid log, the drop result, the daily root, support
cases, admin reports. The support request is exact (`additionalProperties: false`); the `PublicBid`, `DropResult`,
support 201 and daily-root responses are exact with every field required.
**Frontend:** this version may be synced. Check every item marked **Frontend**. **Coming from 0.5.0** (the last sync):
read 0.6.0 to 0.12.0, and where two entries differ the newer wins.

**Mini-app**
- **Frontend:** `GET /drops/{dropId}/bids` (public): `PublicBid` gains required `bidNumber` and `prevHash`; `hash`
  and `phoneMask` become required (`phoneMask` null unless the bidder opted in, their current choice). `afterSeq` is
  exclusive; page on with the last `seq`. 404 for an unknown or DRAFT drop, 422 for bad parameters, 503 with
  `Retry-After` when the server is busy with log reads (retry; the same holds for `log.csv`).
- **Frontend:** `GET /drops/{dropId}/result` (D1–D4) is implemented. It takes an optional session (like
  `GET /drops`): with one, `mine` and `refundedSantim` are the caller's; a token that doesn't verify → 401, a
  suspended or closed account → 403. Unknown or DRAFT → 404, a dropId that isn't a UUID → 422.
  `status` is one of AWARDED, NO_WINNER, FULFILLED, FORFEITED, CANCELLED, POSTPONED; **any other status → 409
  `INVALID_STATE`** (show the live screen, not a result). Every field is now present (nullable ones as null).
  `finalHash` is the genesis hash for NO_WINNER, null for a drop that never started. `refundedSantim` (CANCELLED,
  POSTPONED) is what came back to the caller's balance (0 with a session but no registration). **`mine.won` is
  also true on a FORFEITED drop**: check `status` before showing "You won".
- **Frontend:** `POST /support/cases`: the body is exact; `bidIds` at most 10, no repeats, each one of the caller's
  own bids (someone else's or an unknown id → 422, the same answer); with `dropId` the bids must be in that drop,
  and a `dropId` that isn't a published drop → 422; `message` 1–2000 characters, not only spaces, without
  control characters (line breaks and tabs are fine) or text-direction controls (U+202A–202E, U+2066–2069). 201 `{caseId (uuid), createdAt}`. Rate limited per user (429 with
  `Retry-After`), consent-gated (403), 503 with `Retry-After` (retry with the same key).
- **Frontend (fairness page, S8):** `GET /public/drops/{dropId}/log.csv` columns
  `seq,handle,bid_number,accepted_at,prev_hash,hash`, row 0 the genesis; header only before the start.
  `GET /public/hash/daily/{date}` adds required `publishedAt`, `drops[].status`, `drops[].endedAt`; 404 until the
  day is published (from 00:05 Addis the next day). The day's drops are those that **ended** that day (closed, or
  cancelled after the start), not only "closed"; `drops[].status` is one of AWARDED, NO_WINNER, FULFILLED,
  FORFEITED, CANCELLED. `contracts/README.md` has the formulas and the two verifier commands to link to: tell
  people to pass `--final` (an OK without it isn't anchored to anything published).
- **Golden:** new `golden/daily_root_cases.csv` (the daily root of a set of final hashes). Like every golden file,
  reproduce every row (README rule; it matters as soon as the fairness page checks a root). No other golden file
  changed.

**Admin console**
- **Frontend (admin):** `GET /admin/reports/drops/{dropId}` → `AdminDropReport` (ADMIN, OPS, FINANCE,
  COMPLIANCE): fees from the ledger, net of every refund; `costCountedSantim` only for AWARDED and FULFILLED.
- **Frontend (admin):** `GET /admin/reports/drops?month=YYYY-MM` (same roles) and
  `GET /admin/reports/compliance?month=YYYY-MM` (ADMIN, FINANCE, COMPLIANCE): `text/csv` downloads; the metrics
  are listed in the operation. Show `meta.complete`: a month that isn't complete can still change. Text cells
  that start like a spreadsheet formula (`= + - @`) come with a `'` in front.
- **Frontend (admin):** `GET /admin/support/cases?cursor=` (SUPPORT, OPS): newest first, 100 a page.
- `AdminDropRow.feesCollectedSantim` is unchanged (gross of dispute refunds, from the registrations); the reports
  use the ledger.

No `ErrorCode` added. No WebSocket message changed.

## 0.11.0 — 2026-11-24
Minor bump (README rule: breaking while < 1.0). B10: the prize claim by phone call (E1–E3, G7) and the admin call
desk. `Claim.contactPhone` and `AdminClaimRow.contactPhone` become nullable, and both schemas are now exact
(`additionalProperties: false`) with every field required.
**Frontend:** this version may be synced. Check every item marked **Frontend** (mini-app and admin console). **Coming
from 0.5.0** (the last sync): read 0.6.0 to 0.11.0, and where two entries differ the newer wins.

**Mini-app (`/awards/{dropId}`, `…/claim`, `…/callback`)**
- **Frontend:** **403 for everyone but the winner**, also for a drop without an award or an unknown id. Offer the
  claim entry when `GET /drops/{dropId}/me` says `isLeader` on an AWARDED, FULFILLED or FORFEITED drop (that
  means "you won"); a 403 from `GET /awards/{dropId}` means it isn't theirs.
- **Frontend:** `GET`: while UNCLAIMED, `recipientName` is the KYC name and `contactPhone` the account's own
  number: prefill E1 with it. Status → screen is in the `Claim` description.
- **Frontend:** `POST …/claim {contactPhone}`: the body is exact (a `recipientName` → 422). `contactPhone` is
  `+2519…` or `+2517…` with ASCII digits only (the same numbers as before; other digits used to fail the server
  with a 500). The first call → DETAILS_CONFIRMED; later calls change the number until DELIVERY_AGREED; a call
  while UNREACHABLE (a new number or the same) also asks for a call. 409 `INVALID_STATE` from DELIVERY_AGREED on,
  after the claim ended, or after `claimDeadline`.
- **Frontend:** `POST …/callback` (no body): UNREACHABLE or CALLING → CALLBACK_REQUESTED; DETAILS_CONFIRMED and
  CALLBACK_REQUESTED → 200, unchanged; 409 `INVALID_STATE` otherwise or after the deadline.
- **Frontend:** both writes can answer 401, 403 `CONSENT_REQUIRED` / `FORBIDDEN`, 409, 422, 429 `RATE_LIMITED`
  and 503 `INTERNAL` (retry with the same key).
- **Frontend:** a retry with the same key returns the stored response with `recipientName`, `contactPhone` and
  `agreedSlot.place` as they are now: the server keeps no personal data with a key.
- **Frontend:** `Claim` has new required fields `agreedSlot` (`place` null once deleted), `deliveredAt`,
  `lastAttemptAt`, `supportNumber`; **`contactPhone` is null** 90 days after the claim ended (DELIVERED or
  FORFEITED) and for an award forfeited before it was claimed: show "number deleted".
- **The 14-day deadline:** an UNCLAIMED or UNREACHABLE award is FORFEITED at `claimDeadline` (the drop's status
  becomes FORFEITED too). A claim that was confirmed and is waiting for a call is not forfeited by the deadline.

**Admin console (`/admin/claims…`)**
- **Frontend (admin):** roles: queue and attempts OPS and SUPPORT; `PATCH` OPS only. ADMIN, FINANCE and
  COMPLIANCE → 403 (the rows carry contact phones): hide the call desk for them.
- **Frontend (admin):** `GET /admin/claims`: the order and what is left out are described; at most 500 rows; new
  required `overdue`; `status` is an enum of the six open statuses; `contactPhone` may be null.
- **Frontend (admin):** `POST …/attempts`: the body is exact; `note` 1–500 characters without phone numbers
  (also spelled with Ethiopic numerals or letters for digits), emails or links. The two-unanswered-calls rule
  (2 h apart) and WRONG_NUMBER → UNREACHABLE are described; from UNREACHABLE, NO_ANSWER and WRONG_NUMBER leave
  it so. 404 without an award, 409 when UNCLAIMED or ended.
- **Frontend (admin):** `PATCH`: the body is exact; `status` required; `agreedSlot {at, place}` (both required)
  with DELIVERY_AGREED, `proof {photoUrl (https), idChecked: true}` with DELIVERED, `reason` (new, 5–500) with
  FORFEITED, each refused with another status. DELIVERED makes the award and the drop FULFILLED; FORFEITED (also
  from UNCLAIMED) makes them FORFEITED. While `PRIZE_FULFILLMENT_ENABLED` is OFF (the default),
  OUT_FOR_DELIVERY answers 409 `FLAG_OFF` (checked after the 404); recording the delivery of a prize already out
  still works.
- Replays on these routes also read the personal fields now (as above).

No `ErrorCode` added. No golden CSV changed. No WebSocket message changed.

## 0.10.2 — 2026-11-23
Patch bump (README rule: not breaking). B09d: wording only, about the telebirr webhook, which clients never call. No
route, schema, status or header changed.
**Frontend:** this version may be synced. Nothing to change. **Coming from 0.5.0** (the last sync): read 0.6.0 to
0.10.2, and where two entries differ the newer wins.

**Changed (`POST /webhooks/telebirr/payment` only)**
- **Copies:** once a message's 3 copies are stored and one was processed (or flagged, for a 400), later copies are
  answered again without being stored or processed. A copy that can be read when none of the stored ones could is
  stored once more and processed.
- **Spelling:** only the plain path reaches it. Percent-encoding, another case, an empty segment or a trailing slash
  is 404 (a trailing slash was a redirect).
- **400 and 429:** after a body that didn't arrive whole, the server closes the connection.
- **503:** also when the server has too many notifies in progress.

## 0.10.1 — 2026-11-23
Patch bump (README rule: not breaking). B09c: wording only. No route, schema, status or header changed.
**Frontend:** this version may be synced. Nothing to change. **Coming from 0.5.0** (the last sync): read 0.6.0 to
0.10.1, and where two entries differ the newer wins.

**Changed (same statuses, same retry rule)**
- **`POST /drops/{dropId}/bids`, 503:** a bid no longer waits for its bidder's busy wallet while it holds the drop.
  It lets the drop go and tries twice more within about 70 ms, then answers 503 `INTERNAL` with `Retry-After` as
  before: nothing stored, retry with the same key. The drop's other bids never wait for it. Each try is decided when
  it runs, so one that runs after the deadline is 409 `TOO_LATE`. **Frontend:** nothing to change.
- **`POST /drops/{dropId}/registrations`:** a join waits at most 50 ms in all for a busy wallet, then answers 503
  `INTERNAL` with `Retry-After` (the convention every operation has): nothing charged or stored, retry with the same
  key. No frontend change.

## 0.10.0 — 2026-11-23
Minor bump (README rule: breaking while < 1.0). B09j: a request body the server can't read gets one answer, the
422 of malformed JSON, and only UTF-8 is read. No route, schema or declared status changed: every operation that
takes JSON already declares 422.
**Frontend:** this version may be synced. Check every item marked **Frontend**. **Coming from 0.5.0** (the last
sync): read 0.6.0 to 0.10.0, and where two entries differ the newer wins. This entry replaces 0.9.1's item about a
body answered 400.

**Breaking for clients that send these (the mini-app doesn't)**
- **A JSON body must be UTF-8 without a byte-order mark.** One in UTF-16 or UTF-32 (with a byte-order mark or
  without), or in UTF-8 with one, was read and is now refused: 422 `VALIDATION` before the session is checked. So is
  a body with `NaN`, `Infinity` or `-Infinity`, or with a name twice in one object (the last value used to count).
  **Frontend:** nothing to change: `fetch` with `JSON.stringify` sends none of these. Never build a body by hand.
- **What was 400 `VALIDATION` is now 422 `VALIDATION`:** bytes that aren't UTF-8, nesting deeper than the parser
  allows, an integer of more than 4300 digits. Like malformed JSON, the problem has one error of type
  `json_invalid` whose `loc` starts with `body`, and it comes before the session is checked. The payment webhook
  reads its own body and keeps its 400. **Frontend:** treat it like any `json_invalid`: a bug in the client.

**Corrected (the server already did this)**
- **A body is read as JSON only when sent as `application/json` or `application/*+json`**, and a `charset`
  parameter is ignored (the body is read as UTF-8). A body with another content type (`text/json` too), or none,
  isn't read as JSON: it is refused with 422 after the session is checked. No frontend change.

## 0.9.1 — 2026-11-22
Patch bump (README rule: not breaking). B09h: wording only. No route, schema, status or behaviour changed.
**Frontend:** this version may be synced. Check every item marked **Frontend**. **Coming from 0.5.0** (the last
sync): read 0.6.0 to 0.9.1, and where two entries differ the newer wins. The entries of 0.7.0 to 0.9.0 were
corrected in place.

**Corrected (the server already did this)**
- **An order can become FAILED or EXPIRED after finance was told of a payment for it**, so neither proves that no
  money was taken. **Frontend:** never say that none was taken, and offer "contact support".
- **A payment that telebirr reported refunded before it was credited waits, also if it fits**, and is never
  credited. **Frontend:** it looks the same as one waiting for room (`notCreditedReason: BALANCE_CAP`), so word every
  waiting payment for both ("paid, waiting"), never promise that it will be added, and offer "contact support" when it
  doesn't clear.
- **A request body that can't be read as JSON for another reason is answered 400 `VALIDATION`** on every route that
  takes a JSON body, before the session is checked: bytes that aren't UTF-8, UTF-16 or UTF-32, nesting deeper than the
  parser allows, an integer of more than 4300 digits. It isn't declared per operation yet. A body that isn't JSON at
  all is 422, as before. **Frontend:** send UTF-8 without a byte-order mark, and treat a 400 as a bug in the client.
- **Three items of 0.7.0 are marked now.** **Frontend:** handle a null `dropId`, a top-up's 409 `FLAG_OFF` and
  `BALANCE_CAP`, and its 502 and 503.
- **When the server asks telebirr again, when a payment is flagged as late, when a top-up's key is bound, how long
  an order holds room, what the webhook judges and keeps, and who can make room for a cancel.** No frontend change.

## 0.9.0 — 2026-11-22
Minor bump (README rule: breaking while < 1.0). B09e: replayed payment sheets follow the rules (R9), and the
wallet, webhook and bid-503 text says what the server does.
**Frontend:** regenerate types, then check every item marked **Frontend**. **Coming from 0.5.0** (the last sync):
read 0.6.0 to 0.9.0, and where two entries differ the newer wins. Don't build anything older entries say about
returns, `refundableSantim` or a refund webhook: 0.8.0 removed them.

**Breaking for the mini-app**
- **A replayed `POST /wallet/topups` is no longer word for word** (R9): `telebirrPayload` is null unless the order
  is PENDING, before `payableUntil` and allowed now (flag, break, exclusion, final phase, cap). Still 201, with no
  reason: such a replay is never a 409. **Frontend:** to reopen a sheet, send the POST again with the same key and
  open only what it returns, never a payload you kept. On null say "this top-up can't be paid now" and poll the
  order: the replayed `status` can be old.

**Changed**
- `TopupOrder.telebirrPayload` values are strings (it was "any object"; the server always sent strings).
  **Frontend:** regenerate types.
- A payment made after `payableUntil` is handled like any other payment. It is flagged to finance as late only if the
  message that made the order PAID is timed after it (`paidAt`, or a fresh notify's `notifyTime`, which is when it was
  sent). telebirr hasn't yet confirmed that it refuses one. **Frontend:** a late payment is not a failure: show what
  the poll says.

**Corrected (the server already did this)**
- **`payableUntil` is server time.** **Frontend:** compare it on `pong.serverTime`, never on the device's clock, or
  don't compare and let the same-key POST decide.
- **A 409, 502 or 503 of `POST /wallet/topups` can leave an order**, which keeps its key and, while open, holds
  its room. **Frontend:** retry with the same key. A new key is for another amount or a new attempt, and can meet
  `BALANCE_CAP` until the old order is closed or 20 minutes old.
- **A4b:** top up at least max(100, shortfallSantim) **and at most `topupRoomSantim`**. **Frontend:** never round a
  preset above the room. If the room is too small, reopen the pending top-up or say what fills it.
- **`topupRoomSantim` is the cap's limit only.** **Frontend:** still handle the other refusals.
- **No time is promised for a credit**, and PENDING can outlast 24 hours. **Frontend:** don't say "within 5
  minutes". Stop polling after a few minutes without saying it failed, and offer "contact support". Do the same
  for a waiting payment that doesn't clear: nothing can settle those by hand yet.
- **A top-up's key is free for bids** (their keys are their own namespace). On every other user route it is 422.
  **Frontend:** keep one new key per action.
- **The bid 503:** more of its causes are listed, and the drop's other bids do wait briefly for a bidder's busy wallet.
  **Frontend:** retry with the same key after `Retry-After`.
- **Admin cancel 409 `BALANCE_CAP`:** the request stays pending until `expiresAt`. **Frontend (admin):** keep its
  Approve button, offer pause for a LIVE drop, and send the admin to finance.
- **telebirr's webhook:** what counts as verified (and is never limited), that the first 3 copies are each
  processed, that an old notify's amount is judged only if the order is PAID, and that a 400 can hold a credit
  and a 503 may have been applied. No frontend change.

## 0.8.0 — 2026-11-22
Minor bump (README rule: breaking while < 1.0). B09g: **DROP never sends money to telebirr** (ADR-016). There are
no returns and no payouts. Refunds of drops and disputes still go into the DROP balance.
**Frontend:** regenerate types, then check every item marked **Frontend**.

**Breaking for the mini-app**
- **Removed `POST /wallet/returns` and `GET /wallet/returns/{returnId}`** (404 now), with `WalletReturn` and the error
  code `INSUFFICIENT_REFUNDABLE`. **Frontend:** remove the return sheet, its status screen and every "returns still
  work" text on breaks and exclusions.
- **`Wallet.refundableSantim` is gone. `Wallet.waitingTopupSantim` is new and required.** **Frontend:** show it as
  "paid, waiting". It isn't spendable.
- **`TopupOrder.notCreditedReason: BALANCE_CAP` now means waiting**, not refunded: the order is credited later and the
  field becomes null, unless telebirr reported it refunded: see the next item. **Frontend:** replace "a refund was
  requested" with the waiting text. Don't treat it as final.
- **A waiting payment that telebirr reported refunded from its side** is never credited. It still counts in
  `waitingTopupSantim`, but takes up no room. **Frontend:** never compute the room yourself, and don't promise
  a time for a waiting payment.
- **Open top-ups use up `Wallet.topupRoomSantim`** until telebirr closes them or they are 20 minutes old.
  **Frontend:** reopen the pending order's sheet (same key) instead of creating another. If the room is used up by
  an open payment, say so.
- **`LedgerEntry.type` lost `RETURN_TO_TELEBIRR_DEBIT` and `RETURN_REVERSAL`.** **Frontend:** drop them from
  exhaustive switches.
- **Before the payment sheet, say that a top-up can't be returned to telebirr** (PRD S6). **Frontend:** new copy in
  am, en and om.

**Golden**
- **Removed `golden/refund_alloc_cases.csv`.** **Frontend:** delete the copy and its test. The others are unchanged.

**Removed for telebirr**
- `POST /webhooks/telebirr/refund`. The payment webhook is the only one. A signed refund notify sent to
  it is stored, flagged to finance and answered 400. The removed URL answers 404.

## 0.7.0 — 2026-11-22
Minor bump (README rule: breaking while < 1.0). B09 implements the wallet: top-ups, the telebirr webhooks, returns
to telebirr, the balance and the history. All amounts below are santim.
Edited in 0.9.0: what 0.8.0 removed (returns, the refund webhook) is marked, and false sentences are corrected.
More are corrected in 0.9.1.
**Frontend:** regenerate types, then check every item marked **Frontend**.

**Breaking for the mini-app**
- **New error code `TOPUP_CLOSED_FINAL_PHASE`** (409 on `POST /wallet/topups`, PRD §7.2): while the user is
  registered in a drop that is live or paused in the last of its phases, **every** new top-up of that user is refused,
  also from the wallet and from A4b of another drop. **Frontend:** handle it in exhaustive switches and on every
  screen that offers a top-up; don't offer the chips in that drop's final phase.
- **New top-ups answer 409 `ON_BREAK` (with breakUntil) or `EXCLUDED`** during a break or exclusion, as join and bid do.
  **Frontend:** hide top-up then. (Returns, which 0.7.0 kept open here, are gone in 0.8.0.)
- **The new `Wallet.topupRoomSantim` is required.** **Frontend:** it is the maximum of the top-up sheet: don't
  compute "cap - balance" any more. (`refundableSantim`, required in 0.7.0, is gone in 0.8.0.)
- **`TopupOrder`**: `payableUntil` (new: 15 minutes after the create), `telebirrPayload`, `balanceAfterSantim` and
  the new `notCreditedReason` are always present (null when they don't apply; `payableUntil` never is).
  **Frontend:** open the sheet only for a payload that isn't null and not after `payableUntil`; `GET` always sends
  null, so ask for it again with the POST (0.9.0). A PAID order with `notCreditedReason: BALANCE_CAP` was **not**
  added to the balance: show it as waiting (0.8.0).
- **`POST /wallet/topups` binds its key** to the order and amount from the first attempt that records an order
  (a 429 records none). **Frontend:** after a 409, 502, 503 or timeout retry with the **same** key and body
  (every check runs again before a payload goes out); for another amount use a new key.
- **FAILED and EXPIRED top-ups can become PAID, and PENDING can last** (a late confirmation has no time bound; a
  payment that can't be applied doesn't change the status by itself, but a later valid notify or answer can,
  and no tool lets finance settle one yet). **Frontend:** on G4, don't promise that no money was taken; poll
  with backoff for a few minutes, then stop; refresh the wallet when the screen is shown again.
- **`LedgerEntry.dropId` is required** (null where there is no drop). **Frontend:** handle null: such an entry
  links to no drop.
- **The request body of `POST /wallet/topups` is exact**, with a maximum of 100000. **Frontend:** send only
  `amountSantim`.
- **`GET /wallet/ledger`:** `nextCursor` is always sent (null on the last page); `cursor` is opaque, at most 64
  characters, and a malformed or empty one is 422. **Frontend:** leave the parameter out for the first page.

**Breaking for the admin console**
- `POST /admin/drops/{dropId}/cancel` can answer 409 `BALANCE_CAP` (rare: one participant's refund would pass the
  200000 ceiling; nothing was cancelled or refunded). **Frontend (admin):** show it and send the admin to finance.

**Added**
- The returns' status route and small returns: gone in 0.8.0. **Frontend:** don't build them.
- `POST /wallet/topups` 409 `FLAG_OFF` (top-ups switched off) and `BALANCE_CAP` (more than `topupRoomSantim`).
  **Frontend:** on `FLAG_OFF` say top-ups are unavailable. On `BALANCE_CAP` refetch the wallet and show the room.
- Declared answers: 401, 403, 404, 409 (with their codes), 422, 429, 502 and 503 on the wallet routes; 400 (now a
  problem+json body), 429 and 503 on the webhook, whose 200 has an empty body. **Frontend:** after a top-up's 502
  or 503, retry with the same key (503: after `Retry-After`) and don't say that the payment failed.
- Rate limits: top-ups (per user, plus 5 new orders per 15 minutes and 20 per Addis day).
  **Frontend:** respect `Retry-After`; for top-ups it can be hours, so show it as "try again later".
- `POST /drops/{dropId}/bids` can answer 503 when the bidder's own wallet is busy for more than a moment (more
  of its causes: 0.9.0).
  **Frontend:** retry with the same key after `Retry-After`, as for any 503.

**Clarified**
- `POST /wallet/topups`: the balance changes only after telebirr confirms and there is no live event.
  **Frontend:** poll `GET /wallet/topups/{orderId}`, refetch the wallet and send `sub` again to refresh `you`.
- A4b: the top-up has its own key; the join is retried with the join's original key, once the order is PAID and
  credited. **Frontend:** top up at least max(100, shortfallSantim) and at most `topupRoomSantim`.
- `GET /wallet/ledger`: 50 a page, newest first; labels follow the saved locale (om gets English for now);
  `dropId` is set for bid and entry fees and for their cancel and postpone refunds.
- The webhook takes no Idempotency-Key and answers 200 only after commit. What arrives unverified is
  stored up to its first KiB, an oversized body too, or not at all over the rate limit. The rest as 0.9.0 says.

**Dev stack:** the telebirr mock's `/simulate/*` routes need the header `X-Drop-Dev: 1` and a local Host, so a web
page can't call them. **Frontend (dev):** a fake payment sheet calls them through the dev server, not the browser.

## 0.6.0 — 2026-11-22
Minor bump (README rule: breaking while < 1.0). B08 implements the WebSocket gateway and `POST /live/ticket`.
**Frontend:** regenerate types, then check every item marked **Frontend**.

**Breaking for the mini-app**
- **Coalesced `bid` messages.** When bids come faster than about 5 per second, one `bid` message stands for
  several: `fromSeq` is the first bid it covers, `seq` (= `bid.seq`) the last, and `recentBids` holds the last 5 it
  covers (oldest first, ending with `bid`); every other field is the last bid's. **Frontend:** the gap rule is now
  "a `bid` whose `fromSeq` (or `seq`, without `fromSeq`) is more than 1 above the last bid seq you applied, or a
  lifecycle message whose seq is ahead of it" (with the 0.5.0 rule every coalesced message would trigger a
  re-`sub`); dedupe stays "skip a `bid` whose `seq` you already applied"; a message can overlap what you have
  (right after a snapshot): add to the feed only the rows of `recentBids` (or `bid`) whose seq is above your last.
- **A `you` or `registered` ahead of your last bid is not a gap.** A bidder's own `you` can arrive up to about
  200 ms before the coalesced `bid` it follows. **Frontend:** don't re-`sub` on one (0.5.0 said "another message's
  seq ahead of the last bid you applied" for every message).
- **New `error` message** `{type, code, dropId, serverTime}`: `NOT_FOUND` (no such drop: don't retry; after 5 on
  one connection the next unknown drop closes it with 1008) or `TOO_MANY_SUBSCRIPTIONS` (one connection follows at
  most 10 drops by default). These codes are the channel's own, not the REST `ErrorCode`. **Frontend:** handle it
  in exhaustive switches; `sub` only to drops the API listed.
- **Unasked snapshots.** The server sends a fresh `snapshot` for every drop you follow after it lost its event feed.
  **Frontend:** whenever a `snapshot` arrives, replace that drop's state, as after a `sub`.
- **Close codes.** 4401 (no valid ticket, or the session ended or the account stopped being active, checked at
  connect and about every minute: get a new ticket; if that answers 401/403, sign in again), 4409 (the same user has
  more than 5 connections on one server: this one, their oldest, was closed; don't reconnect automatically), 1008
  (more than 30 messages in 10 s by default, or more than 5 `NOT_FOUND` on one connection), 1009 (a message over
  4096 bytes: a client bug, don't resend it), 1012 (server restarting), 1013 (try again later: the server lost its
  event feed, is full, couldn't reach its database or Redis, or the client read too slowly). **Frontend:** after
  1008, 1012, 1013 or any other close (1000, 1006 on a network drop, 1011) reconnect with backoff and a **new**
  ticket; show "Reconnecting… Your bids are safe" meanwhile.
- **`POST /live/ticket`'s `url` is the URL to open, ticket included** (`wss://…/v1/live?ticket=…`). **Frontend:**
  open `url` as it is; don't append the ticket again (`ticket` alone is there if you build the URL yourself).
- **`snapshot.pausedAt`** (set only while PAUSED) and the clock fields per status: SCHEDULED, POSTPONED and
  CANCELLED have `deadlineAt`, `phaseIndex`, `resetS` and `nextPhaseAt` null; LIVE is as read, at most about a
  second before `serverTime`; PAUSED is frozen at `pausedAt` (time left = `deadlineAt − pausedAt`); AWARDED and
  NO_WINNER are frozen at the close. **Frontend:** show a paused clock from `pausedAt`, not from your own clock.

**Changed**
- `POST /live/ticket` works: no Authorization header → a spectator ticket; with a session → bound to it (no consent
  needed); a header that doesn't verify → 401 `UNAUTHENTICATED`; suspended → 403; 429 (per user, or per client IP
  without a session); 503 + `Retry-After`. It takes **no Idempotency-Key** (every call returns a new one-time
  ticket), now listed with `/auth/*` and webhooks in the conventions. **Frontend:** get a new ticket for every
  connection, right before connecting.

**Clarified**
- `you` goes only to the signed-in user it belongs to, for a drop they are registered in: right after each
  `snapshot` (same seq), after their bids and after they are outbid. A spectator (no session, or not registered)
  gets none. **Frontend:** after joining while watching, send `sub` again to get your `you`.
- `registered`: about one per second per drop at most, with the count read when it is sent.
- The rates and limits above (5 `bid` messages a second, 10 subscriptions, 30 messages in 10 s, 5 connections per
  user per server) are server settings and may change without a contract bump.
- `snapshot`: `recentBids` are the last 20 bids, oldest first; masks follow each bidder's current choice within
  about a second (one who opted out shows `null` on every bid, also earlier ones; `bid` messages already sent keep
  the mask they had); `leaderHandle` is null on a CANCELLED drop; a drop whose prize was delivered or forfeited
  still shows AWARDED.
- `serverTime` is the server's estimate of the database clock (which decides every deadline).
- **Frontend:** on `cancelled` and `postponed`, refetch `GET /drops/{id}/me` and the wallet after a random 0–2 s
  delay, so that thousands of clients don't refetch in the same instant.

## 0.5.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). B07 implements the drop engine (funding gate, start, close,
`phase.soon`) and the two-admin pause, resume and cancel. **Frontend:** regenerate types, then check every item marked
**Frontend**.

**Breaking for the admin console**
- `POST /admin/drops/{dropId}/{pause|resume|cancel}` now work (they answered 422). Roles ADMIN, OPS. **Two different
  admins:** the first command (no `approvalId`) answers **202 with an `AdminApproval`** (PENDING, `expiresAt` 15 min
  later); another admin sends the same command for the same drop with that `approvalId` → applied, 200
  `AdminDropRow`. **Frontend (admin):** show pending requests from `AdminDropRow.pendingApprovals` with an Approve
  button that re-sends the command with `approvalId` and the approver's own `reason` (their audit note).
- 409 `NEEDS_APPROVAL`: approving your own request, or approving the cancel of a drop you created (PRD §8: nobody
  both schedules a drop, in the scheduler form, and approves its cancellation). Whoever published it may approve, so
  two admins can always cancel a drop: its creator requests, the other approves. **Frontend (admin):** say that
  another admin must approve it; hide the Approve button on your own requests and on cancels of drops you created.
- 409 `INVALID_STATE` also for: a second request from the same admin while their first for that command and drop is
  pending (other admins may request it too, so nobody can hold a command for everyone; once one request is applied,
  the others for that command are set aside as `SUPERSEDED`); an expired, used or set-aside approval; pausing or
  cancelling a LIVE drop whose deadline has passed (it is being closed and its last bidder wins); resuming a drop that
  isn't PAUSED; cancelling a POSTPONED, DRAFT or finished drop. **Frontend (admin):** list every pending request, each
  with its own Approve button.
- 422 `VALIDATION` for an `approvalId` that is malformed, unknown, or for another drop or command. `approvalId` is
  now `format: uuid` (it was a string of up to 64 characters), on every action: a malformed one answers 422, also on
  `publish`, which otherwise ignores it. **Frontend (admin):** send the `approvalId` exactly as the 202 gave it.
- The route declares 503 `INTERNAL` + `Retry-After` (a lock wait). **Frontend (admin):** wait `Retry-After` seconds
  and retry with the same Idempotency-Key.
- **The requester's `reason` of a pause or cancel is public**: users see it in WS `paused` / `cancelled` and in
  `DropResult.cancelReason`. It is still refused if it holds personal data, now more strictly, on every action (422
  `VALIDATION`): 7 or more digits whatever separates them (commas, stars, runs of spaces; full-width digits count),
  emails also spelled "(at)", links (`://`, `www.`), and control or format characters (NUL, bidi overrides; a
  newline is fine). **Frontend (admin):** label the field as shown to users.
- `publish` needs `startAt` at least **30 minutes** away (409 `INVALID_STATE`), and `POST /admin/drops` needs `startAt`
  at least 30 minutes ahead and `registrationOpensAt` at least 30 minutes before `startAt` (422 `VALIDATION`,
  `errors[].type` `guardrail.start_too_soon` / `guardrail.registration_after_funding_gate`). The funding gate counts
  registrations at T−30 min. `publish` checks the schedule again, so a DRAFT made before 0.5.0 whose
  `registrationOpensAt` is later than `startAt` − 30 min answers 422 `guardrail.registration_after_funding_gate` (loc
  `["drop", "registrationOpensAt"]`): create a new draft. **Frontend (admin):** validate both in the scheduler form.
- `AdminDropRow.pendingApprovals` (required array, usually empty) and the new `AdminApproval` schema.

**Breaking for the mini-app**
- **Dedupe only `bid` messages on `seq`.** Every lifecycle message (`started`, `phase.soon`, `paused`, `resumed`,
  `closed`, `cancelled`, `postponed`) carries the seq of the last bid before it, the same seq as that bid, so the old
  blanket rule "clients dedupe on seq" would throw away a `closed`, `paused` or `cancelled` after any bid, a second
  `paused`, and a re-sent `phase.soon`. Delivery is at least once and, around an engine handover, not strictly in
  order. **Frontend:** dedupe and gap-check `bid` on seq only; apply every lifecycle message; send `sub` again when
  a message's seq is ahead of the last bid you applied or a lifecycle message disagrees with what you hold.
- **POSTPONED drops are listed under `results`** (with the other final statuses), no longer under `upcoming`, where
  their passed start would sort them first for good. **Frontend:** show a Postponed badge in Results.
- `MyDropState.isLeader` is **false on a CANCELLED drop** (it stayed true for the last bidder). **Frontend:** never
  show "you're leading" on a cancelled drop.
- WS gains **`postponed`** (`{type, dropId, seq, serverTime}`): the funding gate found too few registrations, every
  entry fee was refunded and the drop won't start (a new date is a new drop). **Frontend:** handle it in exhaustive
  switches; in the waiting room show "postponed, your entry fee is back" and refetch `GET /drops/{id}/me`.

**Clarified**
- `DropStatus`: POSTPONED is final. A drop that ends goes straight to AWARDED (it had bids) or NO_WINNER; CLOSED is
  reserved and not produced today.
- WS `closed.finalHash` is the head of the hash chain: the last bid's hash, or the genesis hash when there were no
  bids. `phase.soon` is sent once per boundary, 60 s ahead, and again if a pause moved the boundary. `resumed`:
  `deadlineAt` = now + the longer of the time left at the pause and the current reset, capped at the safety stop;
  phases and the safety stop count live time (`now − startedAt − pausedTotalMs`). `paused` / `cancelled` carry the
  admin's public reason; on `cancelled` every entry and bid fee is back and used free tokens are given back as new
  30-day tokens. **Frontend:** on `cancelled` / `postponed`, refetch `GET /drops/{id}/me` (no per-user `you` follows).
- Golden: new **`contracts/golden/resume_cases.csv`** (the resume rule above, from `tools/gen_golden.py`). The mini-app
  doesn't compute resumes; sync the file anyway so both repos hold the same set.

## 0.4.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). B06 implements bids and rate limits. **Frontend:** regenerate
types, then check every item marked **Frontend**.

**Breaking for the mini-app**
- **429 `RATE_LIMITED` + `Retry-After`** can now come from `POST /auth/telebirr`, `POST /auth/refresh`, every
  `/me/*` write, and `POST`/`DELETE /drops/{dropId}/registrations`, as well as bids. Nothing was changed or
  stored. **Frontend:** wait `Retry-After` seconds and retry with the same Idempotency-Key; never show it as a
  failure of the action itself.
- **Refresh after this API's 429 or 503** (problem+json with `Retry-After`): the token was not used, so retry
  it **once with the same token** after that delay. This is the one exception to "never retry a refresh with
  the same token". Any other failure (a timeout, a gateway error without a problem body) still means logging
  in again. `/auth/refresh` now declares 503. **Frontend:** handle both in the single-flight refresher.
- `POST /auth/telebirr` may answer **503 `INTERNAL` + `Retry-After`**: too many telebirr exchanges in flight (the
  code was not sent) or a lock wait after the exchange (the code was used). **Frontend:** retry once with the
  same code; on a 401 get a fresh code from the bridge.
- **Bid idempotency differs from the global rule:** a bid's first decision is final. A retry with the same key
  returns the stored 201 **or 409** (same status and body), even if things changed since. **Frontend:** a new
  key per tap (TDD §9); reuse a key only to retry a request whose answer was lost. 401/403/404/422/429/503 are
  never stored.
- `BidRequest` is exact (`additionalProperties: false`), as the global convention already said. Integers must
  be sent without a fraction (`1`, not `1.0`) on every route. **Frontend:** nothing to change if bodies come
  from the generated types.
- **WS `you` (description only, no schema change):** `seq` is the bid the state follows (the same seq as that
  `bid` event). **Frontend:** never dedupe a `you` against public events; apply a `you` only if its `seq`
  isn't older than the last `you` applied; the outbid user's `you` is best effort, so also derive "not
  leading" from `bid.leaderHandle`. `spentSantim` = entry + bid fees paid from the balance.

**Additive / declared**
- `POST /drops/{dropId}/bids` now declares 401, 403 (`CONSENT_REQUIRED | FORBIDDEN`), 404 (`NOT_FOUND`), 422,
  429 and 503. The 409 description gives the decision order (`NOT_LIVE`, `TOO_LATE` + `lateByMs`,
  `ALREADY_LEADING`, `NOT_REGISTERED`, `NO_BIDS_LEFT`, `FEE_CHANGED`, `EXCLUDED`, `ON_BREAK` + `breakUntil`,
  `INSUFFICIENT_FUNDS` + `shortfallSantim`, `LIMIT_REACHED_DAILY`/`_MONTHLY`; `FLAG_OFF` is checked first and
  again at payment). `ON_BREAK` was already in the list. **Frontend:** `FEE_CHANGED` → refetch
  `GET /drops/{dropId}/me` and show the new fee.
- `components.headers.RetryAfter`, `components.responses.RateLimited` (every limited route) and `Busy` (the
  bid route's 503; login and refresh describe their 503 inline).
- `Problem.lateByMs` declares `minimum: 0`, `shortfallSantim` `minimum: 1`.
- Conventions: a "Rate limits" paragraph. Bids: one per user per drop every 700 ms (a same-key retry isn't
  limited by it) plus a per-user cap across drops; login per client IP; refresh per session (unknown tokens per
  client IP; a reused token is never limited); `/me` writes and join/leave per user. Values are server
  settings.

**Clarified**
- Free tokens: `useFreeToken: true` uses the token that expires first; with none usable the bid is paid from the
  balance at the same fee. A token bid moves no money: it doesn't count toward the spend limits, isn't in
  `spentSantim`, and `balanceAfterSantim` is the unchanged balance. `feeSantim` is still the ladder fee.
- `MyDropState.spentSantim` = entry fee + bid fees paid from the balance.
- **Admin:** `AdminDropRow.feesCollectedSantim` counts bid fees paid from the balance only (token bids move no
  money).
- Bids: with `useFreeToken: true` and no usable token (or the only one held by another of your bids), the
  balance fallback needs paid bidding (else `FLAG_OFF`). While a flag is off, `FLAG_OFF` may answer before
  `NOT_FOUND`. Bid Idempotency-Keys are their own namespace (not compared with other routes' keys).
- `BidAccepted`: `bidId` is the receipt id; `acceptedAt` is the database time of the decision; `deadlineAt` is
  the drop's deadline after the bid.

## 0.3.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). B05 implements drops, registrations and admin create/publish.
**Frontend:** regenerate types, then check every item marked **Frontend**. The mini-app is affected (Home and
drop detail, exhaustive switches), not only the admin console.

**Breaking for the mini-app**
- `GET /drops` and `GET /drops/{dropId}` now take an **optional** bearer token (`security: [{}, {bearer: []}]`;
  they were `security: []`). Without an Authorization header nothing changes. With one, the items carry
  `isRegistered`, but any Authorization header that isn't a valid bearer token (expired access token, `Basic`,
  an empty `Bearer`) → **401 `UNAUTHENTICATED`**, and a suspended or closed account → **403 `FORBIDDEN`**.
  **Frontend:** on Home, after a 401, refresh once and retry, or retry without the header. Never treat it as
  "no drops".
- `DropStatus` gains `DRAFT`. User endpoints never return it, but `DropStatus` is shared by `DropSummary` and
  `DropResult`. **Frontend:** exhaustive switches must handle it.
- `ErrorCode` gains `INVALID_STATE` (409 on admin lifecycle commands: not a DRAFT, start passed, product has no
  image). **Frontend:** exhaustive switches must handle it.
- WS `registered` (no schema change, a documented rule): `seq` is the bid sequence, 0 before the start.
  **Do not dedupe `registered` events on `seq`**; take the latest `registeredCount`. It may lag or arrive out of
  order when joins commit at the same moment; the snapshot and `GET /drops/{id}` are exact.

**Breaking for the admin console**
- `AdminDropCreate` is exact (`additionalProperties: false`, also on `Phase`). The ladder and entry-fee ranges
  left the schema: every guardrail now answers 422 `LADDER_INVALID` with `reason` (an 11-fee ladder or an
  ETB 60 entry fee used to be `VALIDATION`). Phase and schedule rules are listed in the schema description and
  answer 422 `VALIDATION` with `errors[].loc` / `type: guardrail.<rule>`. `startAt` and `registrationOpensAt`
  must be in 2000–2099 UTC. `minRegistrations` ≤ 1,000,000; `maxDurationS` has no default (it was required
  anyway).
- `/admin/drops/{dropId}/{action}`: the body is exact; `reason` is 5–500 characters with no phone numbers,
  runs of 7+ digits, emails or other personal data (it goes into the hash-chained audit log); `approvalId` ≤ 64.
  `publish` returns 200 with `AdminDropRow`. Only `publish` is implemented; `pause`, `resume` and `cancel` answer
  422 until B07. A product with no image → 409 `INVALID_STATE` (create answers 422 `VALIDATION` for the same
  thing, on `productId`).
- `adminBearer` tokens need header `typ: at+jwt` (RFC 9068 access tokens; an ID token is refused).
- Roles: create and publish = ADMIN, OPS. List = ADMIN, OPS, FINANCE, COMPLIANCE. SUPPORT has no drop routes
  (403).

**Additive**
- `Problem.reason`, always present with `LADDER_INVALID`: `NOT_WHOLE_ETB` (checked first: a fee that isn't a
  multiple of 100 santim), then the first broken guardrail in golden-CSV order (`LADDER_LENGTH`,
  `FEE_NOT_POSITIVE`, `FEE_ABOVE_50`, `NOT_NON_DECREASING` / `STEP_ABOVE_1_7X`, `ENTRY_OUT_OF_RANGE`,
  `TOTAL_ABOVE_200`). **Frontend (admin):** show it next to the ladder.
- `DropSummary.registrationOpensAt` (required). Before it the drop is listed but join answers 409
  `JOIN_CLOSED`. **Frontend:** show "registration opens at …" from this field instead of calling join (G5 is for
  closed registration only).
- `Product.image` (required, = `images[0]`); `Product.images` has at least one item. This makes `DropDetail`
  (`allOf` `DropSummary`) consistent: the detail's product carries `image` too.
- `AdminDropRow.feesCollectedSantim` = entry + bid fees of ACTIVE registrations, gross of dispute refunds (none
  before B11). `fundingRatio` = fees / cost rounded half-up to 4 places, omitted when the cost is 0.
- `GET /drops` pages are 20 items; `nextCursor` is always present (null on the last page); `cursor` ≤ 200
  characters; a cursor from another `status` → 422.

**Clarified**
- Join's 200 means `ALREADY_JOINED` only (a different Idempotency-Key; body = the existing registration,
  `balanceAfterSantim` = current balance). A same-key retry returns the stored response with its original status
  (201), as the global convention says. **Frontend:** treat 200 and 201 alike.
- `DELETE …/registrations` answers 204 also when the user wasn't registered; 409 `JOIN_CLOSED` once
  registration has closed, `CANNOT_LEAVE_PAID` after a paid entry.
- Once published, a drop's product, entry fee, ladder, phases and safety stop never change.
- Responses now declared: 401/403/404/422 on the drops, registrations, `/drops/{id}/me` and share operations;
  401/403/422 on admin create, 401/403 on admin list, 401/403/404/409/422 on admin commands.
- Conventions: `Cache-Control: no-store` on every response except anonymous `GET /drops` and
  `GET /drops/{dropId}`, which send `Vary: Authorization`. An admin path that arrives percent-encoded answers
  404.

## 0.2.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). The B04 endpoints are new to the implementation, but the
request schemas below are stricter than 0.1.2 described them. **Frontend:** regenerate types, then check the
items marked **Frontend**. (A 0.1.3 draft existed only on the B04 branch; this entry replaces it.)

- **Breaking:** request bodies are exact. `additionalProperties: false` now applies to `/auth/telebirr`,
  `/auth/refresh`, `/me/consent`, `/me/limits`, `/me/break` and `PreferencesPatch`. Unknown fields, `null`,
  wrong JSON types (`"100"`, `1` for a boolean) and snake_case names → 422 `VALIDATION`. `authCode` and
  `refreshToken` are 1–512 characters; the consent `version` is 1–64.
- **Breaking:** `PUT /me/limits` takes at least one field, with maxima 30000 / 200000 (the defaults are the
  maximums). Lowering applies at once; raising back up to the default waits 24 h (one shared
  `pendingEffectiveAt`). **Frontend:** cap the limit inputs at ETB 300 / ETB 2,000.
- **Breaking:** `POST /me/consent` needs `version` = `Me.currentConsentVersion`, else 422.
- **Breaking:** `Idempotency-Key` must be a UUID in the standard hyphenated form (`pattern` added). It is
  required on every state-changing POST/PUT/PATCH/DELETE except `/auth/*` and webhooks.
- Additive: `ErrorCode.AGE_RESTRICTED` (403 on `POST /auth/telebirr`). The telebirr DOB is under 18, or there is
  no DOB and the KYC level is below 2; no account is created. `FORBIDDEN` there means suspended or closed.
  **Frontend:** handle the new value in exhaustive switches; show the 18+ screen.
- Additive: `Me.consentRequired` and `Me.currentConsentVersion` (required). The mini-app ships the rules for
  one version; if `currentConsentVersion` differs from it, reload. The server only bumps the version after
  that frontend is live. **Frontend:** use these, not `consentVersion`, to decide on the consent screen.
- Tightened: `Me.displayName` and `Me.excludedUntil`, and `Limits.pending*`, are now required (they were
  always sent, possibly `null`). `breakUntil` covers breaks and the 6-month self-exclusion (409 `ON_BREAK`).
  `excludedUntil` covers ops-set exclusions only (409 `EXCLUDED`).
- Responses now declared:
  - `/auth/telebirr`: 401, 403, 422, 502.
  - `/auth/refresh`: 401, 422.
  - `/me`: 401, 403.
  - `/me/consent`: 401, 403, 422.
  - `/me/preferences`, `/me/limits`, `/me/break`: 401, 403, 422.
- Conventions (`info.description`):
  - **Consent gate:** 403 `CONSENT_REQUIRED` on every authenticated write except `POST /me/consent` and
    `POST /live/ticket`.
  - **Idempotency-Key replay:** the same key with the same request returns the stored response; a different
    request → 422. The replay check runs after the session and consent checks, and only successes are
    stored.
  - **Sessions:** the refresh token travels in the JSON body and is single-use. Reusing one revokes the
    session, including its live access tokens; sessions end 30 days after login. **Frontend:** refresh
    single-flight, never retry a refresh with the same token, and on any refresh 401 (or a lost response)
    log in again with `POST /auth/telebirr`.
  - **503 `INTERNAL` + `Retry-After`** when the server is briefly busy. Nothing changed; retry with the same
    key.
  - `Cache-Control: no-store` on `/auth/*` and `/me*`.

## 0.1.2 — 2026-11-21
- Docs only (no schema change): `Wallet.balanceCapSantim` caps **new money** only. Refund and reversal credits (`ENTRY_FEE_REFUND`, `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`, `RETURN_REVERSAL`) may push `balanceSantim` above it, up to ETB 2,000 (B03 plan K1). **Frontend:** don't assume `balanceSantim <= balanceCapSantim`; clamp progress bars and treat negative top-up room as 0.

## 0.1.1 — 2026-11-20
- Additive: `ErrorCode` gains `INTERNAL` (status 500) so unhandled server errors still return a valid problem+json body. **Frontend:** after regenerating types, any exhaustive `switch` / `Record<ErrorCode, …>` (e.g. the i18n error map) fails type-check until it handles `INTERNAL`; map it to the generic "something went wrong" state.
- Additive: `Problem.errors` (VALIDATION only): `[{loc, msg, type}]` naming the fields that failed. Inputs are never echoed back.
- Note: operations don't declare `500`/`default` responses yet; any operation may return a `Problem` with `INTERNAL`. Declaring `default` on every operation is tracked as a follow-up.

## 0.1.0 — 2026-11-19
- Initial contract from TDD v1.2: auth, me, drops, registrations (entry fee), bids, wallet/top-ups/returns, awards/claims, live ticket, public log + daily hash, telebirr webhooks, admin drops/claims.
- WS schema: snapshot, registered, started, bid, phase.soon, paused, resumed, closed, cancelled, you, pong; client sub/unsub/ping.
- Golden CSVs: clock, phase, fee ladder, ladder validation (step ≤ 1.7×), limits, refund allocation, hash chain.
