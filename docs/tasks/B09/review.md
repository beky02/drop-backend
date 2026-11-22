# B09 — review of `task/B09` at 8c3b4ca (22 Nov 2026)

**Status: superseded by [review-2.md](review-2.md): the fixes were re-reviewed at f1f63be and are not enough.** §2 was decided by the user on 22 Nov 2026: **option A for all of R1–R8**.
§3 needed no decision and is fixed in the same pass. Don't merge, don't sync contract 0.7.0 to drop-frontend, and keep
`TOPUP_ENABLED` OFF.

Four reviewers ran on the same commit: `ledger-money` (M-), `concurrency-clock` (K-), `security-privacy` (S-),
`contract-keeper` (C-). 72 findings in all, many of them the same root cause seen by several reviewers. §4 maps
every one.

| Reviewer | Blocker | High | Medium | Low |
|---|---|---|---|---|
| ledger-money | 1 | 4 | 5 | 10 |
| concurrency-clock | 1 | 3 | 1 | 7 |
| security-privacy | 1 | 4 | 4 | 9 |
| contract-keeper | 0 | 3 | 9 | 10 |

`make verify` was green on 6d0c677 (2,709 passed, 12 xfailed, core 100 %) and caught none of the serious ones: the
tests checked the approved design, and the design was wrong there. 8c3b4ca has had only targeted tests.

---

## 1. Where the five criteria really stand

| # | Criterion | Status | Why |
|---|---|---|---|
| 1 | Duplicate notify → one credit | **holds** | Survived duplicate, concurrent and randomised probes in two reviews. |
| 2 | Forged → stored, no credit, 400 | **holds**, unsafe storage | No bypass found. Storage by anyone is unbounded (R6). |
| 3 | Lost notify credited within 5 min | **fails** | One failed query → 480 s. A backlog, a slow telebirr or one hostile account → 300–1,071 s. The 153 s smoke run was the idle, no-failure case. |
| 4 | 130 → refund(100) + refund(30) | **holds** | Golden rows pass through the API. |
| 5 | Refund failure → reversal, invariants hold | **unsafe** | The reversal works, but also fires when telebirr did pay, and the invariants stay clean while it does (R1). |

### The two blockers

- **A return can decide an auction** (S-B1, K-1). A return over many small top-ups holds the wallet. The same
  user's bid then waits on it while holding the drop. Honest bids sent in time become TOO_LATE and the close is
  late. The free variant rolls back and can be repeated.
- **A failed return can jam a whole drop** (M-B1, C-H2). A reversal can fill a wallet to the ETB 2,000 ceiling.
  That user's refund then fails, and with it the drop's postpone, start or cancel, for everyone.

### Reproduced again by the implementing session, not only by the reviewers

| Finding | Result |
|---|---|
| M-B1 | gate, start and cancel all `BALANCE_CAP`; drop SCHEDULED; another user's fee held; no case |
| M-H1 | 3,000 ETB in, 2,000 out and 2,000 in the balance; invariants clean |
| M-H2 | 50 ETB refunded at telebirr and back in the balance; no case |
| M-H3 | a window-expired REVIEW reversed by a later generic FAILED (3 variants) |
| S-B1 / K-1 | honest bid TOO_LATE by 304 and 514 ms; attacker's balance unchanged |
| K-2 | 480 s from payment to credit after one failed query (core schedule) |

Everything else is as reported by the reviewer who found it.

---

## 2. Decisions (approved: A in each)

### R1 · When may a refund be reversed? (changes D4, D5, D28, D29)

- **A:** reverse only if **all** hold: it is the first attempt, still SENT; the code is a known final one (sync
  answer or fresh notify); no signed word of success has ever arrived from any source.
  - "Processing" is no longer re-sent: wait for the notify, a case at 24 h. So a normal asynchronous failure
    still reverses.
  - REVIEW is sticky: only a success or finance moves it. A stored window code is never overwritten.
  - Any success report (notify of any age, settlement) blocks a reversal and keeps that order's room used.
  - A refused order opens a case and leaves the returnable pool until finance clears it, so it can't block the
    older orders.
  - Cost: more refunds wait for finance.
- **B:** no automatic reversal until telebirr answers Q4b. Safest; criterion 5 is then not met.

### R2 · How to keep a reversal from jamming a drop? (changes D2, D23)

- **A:** money on its way out still occupies the cap. At create and at payment the check is
  `balance + unfinished returns + amount ≤ 1,000`. A reversal can then only restore what had room.
  - `Wallet` gains `topupRoomSantim`, because "cap − balance" is no longer the room.
  - Cost: a user can't refill while a large return is unfinished.
  - The older, much rarer ceiling case from ordinary refunds (B07 risk 3) stays a B12 item.
- **B:** A, and also change B07's cancel and postpone so one wallet can never abort them (that refund waits with
  a case). Wider: it touches the lifecycle and its registration guard.

### R3 · How to stop a return stalling a drop? (changes D3's shape and B06's bid path)

- **A:** both halves:
  - a return uses at most the newest **20** top-ups with room, written set-based; `refundableSantim` reflects
    that, and the user repeats for more;
  - a bid waits at most **50 ms** for a wallet while it holds the drop, then 503 + `Retry-After`, set in an
    existing statement so the hot path gains no round trip.
- **B:** only the bound on returns. Leaves the bid path as it is, so any other long wallet holder (a big cancel)
  can still stall a drop.

### R4 · How to keep one user from starving reconciliation? (changes D1, D2)

- **A:** at most **5 new orders per 15 min and 20 per Addis day** per user (429); claims are fair per user; a
  rolling pool of configurable size; a failed query retries on the next tick; the slow gap becomes 3 ticks. One
  failure then still lands at about 240 s. An alert on the oldest due order covers being over capacity.
- **B:** the scheduling fixes without per-user limits. One account can still create 14,400 orders a day.

### R5 · Payment sheets that outlive the rules (changes D6, D24, plan §3.1)

- **A:** a retry re-runs every check before any payload goes out; orders carry a **15-minute expiry** to telebirr;
  a payment made inside it is still credited (ADR-009). That telebirr honours the expiry becomes a launch blocker
  (Q2). The gateway's role loses read access to stored payloads.
- **B:** A, and refund instead of credit anything paid while the flag is OFF or the user is excluded. Stricter on
  rule 9; changes ADR-009.

### R6 · Webhook storage abuse (changes D18)

- **A:** a wrong merchant, kind or type counts as unverified; a signed message is deduplicated on its canonical
  form (3 copies kept, then 200 without work); unverified bodies also get a global and an IPv6 /48 budget and
  keep 1 KiB + hash + size; an ingress allowlist becomes a launch blocker.
- **B:** only the deduplication, and leave the budgets to the ingress.

### R7 · Remainders under ETB 1

- **A:** a return below 100 santim is accepted when it is exactly `refundableSantim` (schema minimum becomes 1).
- **B:** keep the minimum, report `refundableSantim` 0 below it. The remainder stays in DROP.

### R8 · Who settles REVIEW refunds and cases?

R1 sends more refunds to finance, and there is no way to close one.

- **A:** a separate task for a two-admin finance resolution command, a launch blocker for `TOPUP_ENABLED`.
- **B:** build it in B09 (admin contract, approvals kind, audit: a noticeably larger change).

---

## 3. Fixes that need no decision

Each gets a failing test first.

| # | Fix | Findings |
|---|---|---|
| X1 | Reconcile: lease separate from schedule, schedule from the run's start, expiry judged at query time, compare-and-set when stopping | K-2, K-6, K-7, M-L8 |
| X2 | Re-apply a stored answer (or retry the apply) on a transient DB error, for refunds and settles | M-M2, K-5 |
| X3 | Settlement: movement identity includes the trade number; double and mismatched movements open cases; per-row errors; locked reads; contradictions on PAID orders open cases | M-H4, K-8, K-9 |
| X4 | Invariants see every form of "paid and reversed" and blocked rows that now fit; the reversal sweep rotates | M-H1, M-L4, K-12 |
| X5 | DB guards: a refund needs its debit at commit and a CREDITED order its credit; evidence kind, state and amount; OVER_CAP never FAILED; refuse non-READ COMMITTED refund inserts | M-M3, M-L1, M-L2, K-11 |
| X6 | Evidence stored for every transition, refunds link to it; ADR-015 wording | M-L3, S-L2 |
| X7 | Adapter: signed response type and nonce; 404 only with a signed not-found; strict UTF-8, no duplicate keys; refuse our key as telebirr's; bind requests to their operation | S-M3, S-L1, S-L5, S-L6 |
| X8 | Worker: JSON job serializer (pickle refused, tested); separate Redis credentials in the B12 hand-off | S-H4 |
| X9 | Dev stack: every compose port on loopback; mock switches need a dev header and check Host | S-L7 |
| X10 | Webhook read deadline; `body_size` honest when truncated | S-L8, S-L9 |
| X11 | Idempotency key claimed for its route in the first transaction | M-L7, C-M1 |
| X12 | Trade-number race → the case, not a 500 | K-10 |
| X13 | Personal data can't hide in codes or references visible to `drop_readonly` | S-L3 |
| X14 | Contract and changelog: every wording, required-field and omission finding | C-H3, C-M2, C-M3, C-M5, C-M6, C-M7, C-M8, C-M9, C-L1, C-L2, C-L3, C-L4, C-L5, C-L6, C-L7, C-L8 |
| X15 | Contract test: the missing statuses, date fields, headers, extra fields | C-L10 |

Deferred: C-L9 (400 on unparsable JSON and lax UUID path ids are repo-wide and already on `main`).

---

## 4. Every finding → where it is handled

| Findings | Handled by |
|---|---|
| M-H1, M-H2, M-H3, M-M1, M-M5, K-4, S-M4, C-H3 | R1 (with X4, X14) |
| M-B1, C-H2 | R2 |
| S-B1, K-1, M-L10 | R3 |
| S-H3, M-M4, K-3 | R4 (with X1) |
| S-M1, S-M2, S-L4, M-L5, M-L6, C-H1 | R5 |
| S-H1, S-H2 | R6 |
| M-L9, C-M4 | R7 |
| K-2, K-6, K-7, M-L8 | X1 |
| M-M2, K-5 | X2 |
| M-H4, K-8, K-9 | X3 |
| M-L4, K-12 | X4 |
| M-M3, M-L1, M-L2, K-11 | X5 |
| M-L3, S-L2 | X6 |
| S-M3, S-L1, S-L5, S-L6 | X7 |
| S-H4 | X8 |
| S-L7 | X9 |
| S-L8, S-L9 | X10 |
| M-L7, C-M1 | X11 |
| K-10 | X12 |
| S-L3 | X13 |
| C-M2, C-M3, C-M5, C-M6, C-M7, C-M8, C-M9, C-L1, C-L2, C-L3, C-L4, C-L5, C-L6, C-L7, C-L8 | X14 |
| C-L10 | X15 |
| C-L9 | deferred |

---

## 5. After the fixes

1. The reviewers' probes become regression tests (each must fail on 8c3b4ca).
2. `ledger-money` and `concurrency-clock` run again on the new commit; `security-privacy` and `contract-keeper` on
   their changed areas.
3. `make verify` on a quiet machine. `test_bid_tx_p95_under_5ms_at_200_per_s` failed under review load on both
   `main` and the branch; R3 touches that path, so compare the two.
4. A real-process smoke test of criterion 3 **with a failed query and a backlog**, not only the idle case.
5. `report.md`, including that the end-to-end money and locking tests were written after their code in the first
   pass, against CLAUDE.md.

Outside B09 and still open on `main`: an ordinary UUID can make `audit.write` refuse and leave a drop LIVE for good
(plan §7, proposed as its own task).
