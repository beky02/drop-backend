# ADR-015 — telebirr payments: top-ups, reconciliation, settlement

Nov 22, 2026 · B09 (plan D1–D26, revised by the reviews: `docs/tasks/B09/review.md` R1–R8, plan §10), amended
by ADR-016 (B09g: no returns, so R1, R2, R7, R8's refund part and R11 are gone) · Status: accepted, **not yet all
true of the code**: the second review (`docs/tasks/B09/review-2.md`) found that fair claims, the 50 ms bid bound,
"no work" for replays and the capacity figure below don't hold at f1f63be (replays: true since B09d). R9 is decided (A, B09e). R12 is
decided (A, B09b): fair claims, the lease and the capacity below are true since B09b. R13 is decided (A, B09c):
the bid's and the join's wallet bounds below are true since B09c.

## Context
TDD §2.2–2.3 and ADR-016: money comes in through telebirr orders confirmed by a signed notify and never goes
back out. The details the TDD left open decide whether money can be lost, stuck or credited twice: lost notifies,
payments over the cap, contradicting messages.

## Decision

**One settle path.** A notify and a reconciliation query end in the same transaction: wallet → order →
`core.payments.decide_payment` → PAID with its evidence, plus the credit or WAITING, or nothing (0008 checks
the credit at commit). PAID is final. FAILED and EXPIRED give way to a late PAID. A message that contradicts a PAID
order opens a case. `TOPUP_ENABLED` stops new orders and new payment sheets only (ADR-009).

**A payment sheet** (R5). Every order carries a 15-minute expiry to telebirr (`payableUntil`). Creating an order,
and any retry that would hand out a sheet, runs every check (flag, break, exclusion, final phase, cap) before the
telebirr call and again after it. The key is bound to the order before the call (`idempotency_claims`). A stored
201 replays as stored (rule 5), except that its sheet is null unless it is payable and allowed now (R9-A, B09e:
rule 5's one exception, for that field only). A copy the client kept still depends on telebirr's expiry (Q2b).
A payment made after the expiry is credited, or waits, and opens one PAYMENT_LATE case. Its time is the query's
`paidAt`, or the notify's `notifyTime` (the case's code says which: Q3). An answer with no time opens none.

**Per-user limits on new orders** (R4): 5 in 15 minutes and 20 in an Addis day, counted in the database.

**A lost notify** (D1, R4, X1, B09b). The worker runs every minute. Orders are asked about from 2 minutes old:
each minute until 15 minutes, then every third tick until 24 h. That includes FAILED and EXPIRED orders (D30).

- **Each run stands for one minute of the DB clock** (`core.payments.check_tick`): a run that starts up to 5 s
  before a minute is that minute's. Everything it writes is 5 s before the tick it is meant for, so a worker clock
  up to 5 s off the DB's changes nothing. It claims until 45 s into its minute (less if telebirr's timeout is over
  5 s), so a startup run late in the minute (a deploy) never pushes a retry past the next tick.
- **The queue is built once per run** (one statement through the due index, no join, no lock) and claimed by
  primary key, every condition checked again on the locked row, `SKIP LOCKED`. **Payable orders first** (R12-A:
  created under 20 minutes ago), then the rest; inside each group fair per user, everyone's oldest due order before
  anyone's second. A rolling pool of `RECONCILE_CONCURRENCY` calls.
- **A claim writes only a lease**, in its own column (0009), which ends 5 s before the next tick. A failed query is
  asked again there, in the place it had. A deploy cancels the run (arq, at SIGTERM): the run ends the leases of
  the calls it killed, so the new worker's startup run asks them again in the same minute. One lost chance (a
  failed query, or a tick whose claims a restart took because the worker was down past 45 s of it) means at most
  4 ticks between two answers: **290.3 s** from payment to query at worst, with the worker's clock up to 5 s off
  (unit tests: every second of the minute, a restart or a killed call at every second, plus one failed query).
  Two lost chances on the slow gap can take about 350 s: the late alert fires before the second one is spent.
  Under a backlog, a call claimed late in a run and killed by a restart whose startup run comes after 45 s is one
  lost chance.
- An applied answer schedules the next check from the run's tick, only if the claim (lease and count) is still
  there: a notify that made the order due in between wins. From 15 minutes old, which of the three ticks is by the
  order's id, so a cohort answered in one tick comes back spread over three.
- An order expires only on telebirr's answer, judged as of when it was asked. Past 24 h one that can't be answered
  opens one `QUERY_UNANSWERED` case and is asked every third tick, with no evidence row per try.
- **A failed claim doesn't end a run**: its ids go back to the front and the run goes on after 1 s. Alerts: an order
  still unanswered more than 60 s after its time (`reconciliation late`), a run whose queries mostly failed (at least
  3 and over half: `reconciliation queries failing`), failed claims, and a run that failed or was cancelled (a
  deploy cancels one: `warning`).

**The cap** (D2, ADR-016). What fills it for a **new** top-up: the balance, payments waiting for room, and open
top-ups (PENDING, under 20 minutes old). Creates are serialised per user, and a retry doesn't count its own
order. The committed sum is read before the balance, so a race can only refuse. **At payment** only the balance
counts: what doesn't fit is WAITING, with a case, and the worker credits it once there is room, oldest first,
whole, once. It never takes the wallet's lock for a payment that doesn't fit yet, and never credits one that
telebirr reported refunded: that report is written under the same wallet lock, and such a payment fills no room.

**A bid never waits for money** (R3, R13-A, B09c). While it holds the drop, a bid never waits for its bidder's
wallet: it locks it `NOWAIT`, the same one statement, so no extra round trip. On a miss the transaction rolls
back, which frees the drop, and the bid tries again after 20 ms and after 50 ms, holding nothing in between. After
the third miss it answers 503 with `Retry-After` and records nothing. The drop's other bids wait at most for one of
its tries, as for any bid, so accounts that keep their own wallets busy can't hold a drop. **Each try counts against
the per-user cap across drops** (B09l): the request is one hit, and each retry takes another before its pause;
refused, it answers the 503 at once. So one account's hits allow at most `RATE_LIMIT_BID_USER_COUNT` tries per
`RATE_LIMIT_BID_USER_WINDOW_S` (10 a second) across all drops, busy wallet or not; 20 around a window edge (fixed
windows), that many per API process while Redis is down, and a fresh window's worth each time a process switches
between Redis and its memory (ADR-011). A try runs shortly after its hit (a pause of 20 or 50 ms and a pool
wait), so a one-second interval of drop takes can see a few more than 20 (security review L1). A slow Redis (up to
its 100 ms timeout) adds that to each retry: about 270 ms instead of 70 in the worst case, holding nothing. Other
routes reach a live drop's row rarely: joins and leaves only while it is SCHEDULED, a support case's foreign key at
most 5 an hour. A join holds the drop only `FOR SHARE` (the
engine's start and the admin commands wait for that, other joins don't). It waits a true 50 ms in all for its
wallet, then answers 503: `statement_timeout` on that one statement, because `lock_timeout` counts each wait of a
chain of writers on its own (K2-3, K2-9). **One join of a user to a drop at a time** (B09l): a second one, with
any key, finds the join gate (an advisory lock on drop and user, never waited for, the join's first lock) taken and
answers 503 at once, before it touches the key lock or the drop. So one user's joins hold the drop for one 50 ms
wait, not one each, and none of them waits holding a connection.

**Webhooks** (D16–D18, R6, X10). Verify first, on a bounded body with a read deadline.

- What isn't a payment notify of ours counts as unverified: forged, too large, another merchant, another or no
  notify type. It is limited per address, per IPv6 /48 and overall, and only its first KiB is
  kept, with size and hash.
- **Replays cost no work** (B09d). A message is finished once its 3 copies are stored and it was processed (or,
  if malformed, flagged and its hold taken). A finished message's copy is answered from the process's memory
  (10,000 digests, about 2 MB, LRU, set only from committed state) with no statement, or after one autocommit read.
- **Slots.** All of a webhook's database work, verified or not, runs in one of `WEBHOOK_MAX_IN_FLIGHT` (4) per
  process. A request waits up to `WEBHOOK_SLOT_WAIT_S` (1 s) for one, holding no connection, then gets 503.
  Bids keep at least 16 of the API pool's 20. Reading, verifying, rate limits and the memory come first.
- A signed message is stored at most 3 times, whatever bytes carry it, and each of those copies is processed.
  A copy that arrives while another is still being processed is processed again (settle is idempotent, and it
  runs inside a slot); so is every copy of a message whose processing keeps failing (B09d review finding 4).
  A copy of one whose processing failed is processed from the stored copies. The first copy that reads is
  stored even after 3 malformed ones (`parsed_event_id`, once), and the payment is processed from it: so a
  parser fix lets a refused message through. At most 4 rows per message.
- Only the plain spelling of `/v1/webhooks/…` (and `/v1/admin/…`) reaches a route: no percent-encoding, its
  own case, no empty segment, no trailing slash (`RawPathGuard`).
- After a body we didn't read to its end (the deadline, too large), the answer carries `Connection: close`.
- `webhook_messages` only moves forward (0010): column grants, and a trigger lets `copies` only grow and
  `processed_at`, `parsed_event_id` and `refused_at` be set once.
- **Storage, measured** (B09d, `build/b09d_storage.json`): an unverified row takes 1,233 bytes with its
  indexes. At the global limit (120 a minute) that is 172,800 rows and **213 MB a day**. While Redis is down
  each API process keeps its own windows, so N processes store up to N × 213 MB a day. A signed message takes
  at most 4 rows of at most 8 KiB each. Alert: `unverified webhook bodies growing` (hourly, over
  `WEBHOOK_UNVERIFIED_ALERT_PER_HOUR`, 1,000 by default).
- A payment notify that is old, future-dated or undated doesn't decide: the order is queried.

**Evidence** (X5, X6). Every message we act on is committed to `payment_events` first, with what it reported.
Every answer that can cause a transition is stored, signed 404s included. Query answers that change nothing
aren't stored (hundreds a day per order). PAID needs a verified event that reported PAID for that amount.

**telebirr's word** (D8, X7). An answer counts only if telebirr signed it as the answer to that request (response
type, our nonce, merchant, what we asked). A 404 counts only as a signed not-found. Our requests sign their
operation. A message has one reading (strict UTF-8, no key twice).

**Settlement** (D20, X3) never credits or finishes anything. It opens cases for mismatches, second movements
(a movement's identity includes the trade number) and missing money, and for **every refund row**: DROP makes
none. The signed report is stored first, then matched per row: a bad row or unreadable rows open
SETTLEMENT_MALFORMED, keep the rest, and nothing is judged missing from that run.

**Lock order** (D15): idempotency key → the user's top-up lock (creates), and wallet → `topup_orders` → the
trade number's advisory lock (B09d: taken last, before the trade-number check, so a race never reaches the
unique index, whose violation would log the number), after the
existing drop → registration → wallet → spend_counters. Claims (`FOR UPDATE SKIP LOCKED`) take their own rows
only and never the wallet afterwards. No telebirr call happens inside a transaction.

**Database guards** (D12, X5; migrations 0006, 0007 and 0008). None is flag-gated. Nightly invariants check the
same, and more.

- Orders start PENDING. PAID needs its evidence. Only CREDITED orders are credited.
- At commit, an order that became CREDITED has its credit. WAITING → CREDITED is the only change after PAID.
- No return ledger entry, no write to the retired return tables, no refunded amount.
- 0008's downgrade refuses while any payment row exists.

**A person decides** what the code can't (`finance_cases`, one per kind and subject, alerted after commit).
Closing one and recording an exceptional payout are a separate, two-admin task (B09f), a launch blocker for
`TOPUP_ENABLED`.

**Personal data** (D11, X13). Bodies are never logged. `drop_readonly`, the gateway's role, has column grants
without bodies, trade numbers and stored responses (they hold payment payloads). The worker's queue is JSON, because it holds telebirr's keys (X8). Since B09d it can't read the unkeyed digests (`webhook_messages.digest`,
`payment_events.body_sha256`) or `idempotency_claims`. arq's log lines carry exception types and frames, never
messages, and exported spans keep an exception's type, never its text or the status description.

## Consequences
- A payment can wait, for good if the user can't spend: B09f is the way out.
- An abandoned payment sheet holds its room for up to 20 minutes.
- A bid or a join can get a 503 from its own wallet: a top-up landing, a waiting payment credited, the user's bid
  or join in another drop. **A cancel or postpone of a big drop holds every registrant's wallet until it commits**,
  so for that time their bids in other drops get 503 (after about 70 ms of tries) and their joins 503 after 50 ms.
  With R13-B, those drops' other bidders would have waited instead.
- Each try of a bid is decided when it runs. A bidder whose own wallet is busy at the very end can have a try run
  after the deadline: an honest `TOO_LATE`, recorded as that key's answer. Another bidder's wallet never holds the
  drop while it waits, but their tries still queue like bids. A busy 503 is free and unrecorded, and each try counts
  against the bid limit (B09l), so a busy wallet gives an account no more takes of a drop's lock than any account
  has: 10 a second (20 around a window edge, per process while Redis is down). Each busy try holds the drop for
  one try (3–5 ms on the development laptop), so **N accounts spending their whole allowance on one drop at the
  same moment can delay a bid by about N × 10 tries (N × 20 at a window edge)**. That is the bid limit's capacity
  (ADR-011), the same for every request, and the case B09c's test covers (10 accounts, one busy request each) is
  well inside it.
- A client that sends two joins to one drop at once, with one key or two, gets 503 for one of them (the join gate,
  B09l). Its retry after `Retry-After` gets the stored answer (the same key) or 200 `ALREADY_JOINED` (another
  key) while registration is open; in the last second before the start it can get 409 `JOIN_CLOSED` although
  the first one registered. Before B09l the second got its answer at once.
- Only refunds of spends can take a balance to the ETB 2,000 ceiling (B07's known case; B12).
- Criterion 3 depends on capacity. **Measured** (B09b, Testcontainers on a laptop, statistics taken at 50 due):
  building the queue takes 14, 73 and 109 ms at 3,000, 20,000 and 100,000 due, once per run; a claim of 24 by
  primary key takes about 1 ms at any of them. At 300 ms latency and `RECONCILE_CONCURRENCY` 24, one run asked
  3,000 due orders in 42.5 s (the arithmetic limit is 24 × 45 s ÷ 0.3 s = 3,600; about 3,100 in practice).
  **Derived:** an abandoned order is asked about 490 times in its 24 h, a third of the old ones on each tick, so one
  worker asks every order on its tick up to about 9,000 abandoned orders a day. Past that the older orders fall
  behind (best effort, R12-A) and `reconciliation late` fires; payable orders keep 5 minutes while those created in
  20 minutes fit one run (about 3,100). A second worker adds nothing: the cron is unique, one run per tick. Raise
  `RECONCILE_CONCURRENCY` (at most 64) instead: the HTTP and DB pools follow it.
- Everything rests on **our mock's** semantics. `docs/telebirr.md` Q2b (telebirr honours the order expiry) and
  Q3a (signed, bound answers) are launch blockers.
- With Redis down the worker stops. Rows wait in Postgres and catch up.

## Rejected
- Crediting above the cap (B03 K1, ADR-016).
- Paying a payment over the cap back to telebirr (ADR-016).
- Crediting from the settlement report.
