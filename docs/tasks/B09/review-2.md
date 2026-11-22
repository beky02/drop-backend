# B09 — second review of `task/B09`, at f1f63be (22 Nov 2026)

**Status: nothing from this round is fixed.** On 22 Nov 2026 the user chose to merge B09 as partial, flag-OFF
code and split §3 and §4 into B09a–f (`report.md`); each decision is asked by its task. §5 is replaced by those
tasks. Don't sync contract 0.7.0 to drop-frontend, and keep `TOPUP_ENABLED` OFF.

The same four reviewers ran on the fixes for `review.md` (R1–R7, X1–X15): 50 findings, some of them shared.

| Reviewer | Blocker | High | Medium | Low | Ids here |
|---|---|---|---|---|---|
| ledger-money | 0 | 2 | 3 | 8 | M2-H1…H2, M2-M1…M3, M2-L1…L8 |
| concurrency-clock | 1 | 2 | 4 | 3 | K2-1…10 |
| security-privacy | 0 | 1 | 6 | 8 | S2-1…15 |
| contract-keeper | 0 | 0 | 4 | 8 | C2-1…12 |

`make verify` at 86bb1b4: 2,975 passed, 12 xfailed, core 100 %, no drift. It exited 2 because `pip-audit` couldn't
resolve pypi.org. That step passed when rerun alone. It caught none of the findings below.

---

## 1. Where the criteria stand

| # | Criterion | Status | Why |
|---|---|---|---|
| 1 | Duplicate notify → one credit | **holds** | Survived both money and concurrency probes. |
| 2 | Forged → stored, no credit, 400 | **holds** | 41 forgery shapes per URL, 150,000 fuzz cases. |
| 3 | Lost notify credited within 5 min | **fails** | The claim query is quadratic with ordinary statistics and isn't fair beyond the first batch. A deploy plus one failed query gives 300.1 s. An outage doesn't alert. |
| 4 | 130 → refund(100) + refund(30) | **holds** | Golden rows through the API. |
| 5 | Refund failure → reversal, invariants hold | **unsafe** | A reversal still fires after telebirr's signed success, and the invariants stay clean. |

CLAUDE.md: rule 3's bound on the bid path isn't met, rule 9 depends on R9, rule 11 isn't fully met (Y11).

## 2. What the first fix round got wrong

- **R1 was not implemented as approved.** "No signed word of success from any source" became "no success that
  could be parsed and then applied under the wallet lock". A stored success that wasn't applied, or one with a
  bad field, doesn't block a reversal.
- **R4's fairness holds for one batch only.** `row_number()` is recomputed at every claim, so after the first
  batch the order is plain FIFO. The self-join that computes it is quadratic when the planner's row estimate is 1.
- **R3's 50 ms is per lock wait, not per bid.** A chain of writers gives each wait a fresh 50 ms.
- **R6 bounded storage, not work.** Every replayed copy still takes a connection and a transaction, from the
  pool bids use.
- **D31 was recorded as changing no approved option.** It narrows R5-A.
- **The tests were too weak to see any of it.** One attacker and one victim fit in the first batch, the stall
  test accepted anything under 1 s with one lock holder, and every success in the R1 tests could be applied. The
  smoke script for criterion 3 (never run) gave its target order a head start and would have passed falsely.
- **Tests first was not always followed** (X3's tests came after its code), and several intermediate commits
  don't pass on their own.

### Reproduced by the implementing session at f1f63be

| Finding | Result |
|---|---|
| K2-1 | one-row claim: about 190 ms at 1,050 due, about 700 ms at 2,050, against 1.9 ms at 1,500 with fresh statistics |
| K2-2 | 25 accounts × 40: the one-order user was asked 990th of 1,001 |
| K2-3 | `wait_ms=50` waited 224–275 ms in 20 of 20 trials |
| K2-4 | 300.1 s from the core functions |
| K2-6 | 12 minutes of outage, no alert |
| K2-7 | one failed claim: the run ended after 2 of 12 |
| M2-H1, M2-H2 / S2-2 | 5,000 refunded at telebirr and 5,000 back in the balance, invariants clean |
| M2-M1 | a stored final answer is never due again; the debit stands |
| M2-M2 | a stored window refusal, then NOT_PAID: reversed |
| M2 residual (R11) | paid twice, with a case and an invariant error |
| S2-1 | 3 and 5 statements per replayed copy (the auction effect wasn't rerun) |
| S2-3 | state changed with no evidence row linked |
| S2-4 | 1.9, 23.5 and 130 ms per claim at 1.5k, 20k and 100k due |
| S2-5 | four spellings reach the webhook route |
| S2-6 | bad job shapes accepted (the crash is by reading) |
| C2-4 | four wrong contract edits passed the contract test and the drift check |

M2-M3 and C2-1, C2-3, C2-6, C2-7 were confirmed by reading. The rest is as reported.

---

## 3. Decisions for the user (A is recommended in each)

### R9 · A stored payment sheet (D31; rule 5 against rule 9 and R5-A)

Today a replayed 201 hands out its sheet again with the flag OFF, on a break, when excluded, or 30 days later.

- **A:** a replay returns the stored status and order, but `telebirrPayload` is null unless the sheet is payable
  and allowed now. This is a one-line exception to CLAUDE.md rule 5, for that field only, so approving A also
  approves that edit. A copy the client kept still depends on Q2b.
- **B:** keep the word-for-word replay and only correct the contract. Rule 9 then rests on telebirr's expiry.

### R10 · Evidence for a signed notify on the wrong URL (changes R6, D36)

Today it can change a refund's state with nothing stored.

- **A:** a signed notify of our merchant on the other URL is deduplicated like the right one: at most 3 copies,
  stored before the unverified limit, then 400. Everything else that counts as unverified stays as R6 says.
- **B:** keep R6. The state change has no evidence.

### R11 · A FAILED notify while the first refund call is still out (narrows R1)

Today we reverse at once. If that call then answers success, the user is paid twice, with an alert.

- **A:** hold such a notify until the call has answered or its lease has ended (at most about a minute), then
  decide.
- **B:** keep R1 and rely on the alert.

### R12 · Reconciliation capacity (changes R4's order of claims)

With Y3 fixed, one worker at 300 ms latency keeps 5 minutes through one failed query up to about 7,000 abandoned
orders a day. About 350 accounts at R4's limit of 20 reach that.

- **A:** orders young enough to still be payable (under 20 minutes, with R5's 15-minute expiry) are claimed
  first, fair per user within each group. Criterion 3 then holds where a payment can happen. Older orders are
  best effort under overload, with the alert. The limit is written into ADR-015.
- **B:** keep one queue, state the limit and alert. A flood of accounts can then delay every lost notify.

### R13 · How long may a bid hold the drop for a wallet? (changes R3)

A true 50 ms still lets ten colluding accounts hold a drop for about half a second, enough to decide an auction.

- **A:** never wait while holding the drop (`NOWAIT`). On a miss the bid releases the drop, retries twice after
  short pauses, then answers 503. Only that bidder pays. Joins get a true 50 ms bound.
- **B:** a true 50 ms bound (a database function) and joins unchanged.

---

## 4. Fixes that need no decision

Each gets a failing test first, and the probe that found it becomes that test. New schema goes in migration 0008;
0006 and 0007 are not edited.

| # | Fix | Findings |
|---|---|---|
| Y1 | A signed success is recorded with its evidence, before any lock, whatever else is malformed (notify, answer, each settlement row). Everything that can reverse reads it, and a sweep applies it. Invariants read it. | M2-H1, M2-H2, M2-L2, M2-L5, S2-2, S2-8 |
| Y2 | A stored answer is always due to be applied, and is applied before any newer message. | M2-M1, M2-M2 |
| Y3 | The fair queue is built once per run and claimed by primary key. Statement timeout, telebirr pool size and true capacity in the docs. | K2-1, K2-2, K2-8, S2-4 |
| Y4 | The lease is its own column and is anchored to the tick. A failed query keeps its place. | K2-4, K2-5 |
| Y5 | A failed claim doesn't end a run. Alert on the oldest unanswered order and on mostly failed runs, also when a run fails. A case for an order that can't be answered. | K2-6, K2-7, K2-10, M2-L8 |
| Y6 | The bid's wallet bound is real, in the form R13 picks. | K2-3 |
| Y7 | Replayed copies: no transaction once finished, and webhooks can't take the bid path's connections. Close the socket on a deadline. Correct the storage figures. | S2-1, S2-14, S2-15 |
| Y8 | A better-parsed copy isn't suppressed by a malformed first one. | S2-9, M2-L6 |
| Y9 | The raw-path guard covers `/v1/webhooks/`. | S2-5 |
| Y10 | The worker checks a job's shape. | S2-6 |
| Y11 | No payload text in worker logs, traces or the Postgres log. The digest is hidden from `drop_readonly`. | S2-10, S2-11, S2-12 |
| Y12 | DB guards: FAILED needs its evidence, dedupe state and refund blocks only move forward. Downgrade refuses to lose payment data. | M2-L3, M2-M3, S2-13 |
| Y13 | A case for a payment made after `payableUntil`. | M2-L7, S2-7 (part) |
| Y14 | Contract and changelog wording, **Frontend** marks, the breaking items. | C2-1, C2-2, C2-3, C2-5, C2-6, C2-7, C2-8, C2-9, C2-10, C2-11, C2-12 |
| Y15 | A test that compares generated schemas with the contract (drafted, catches the four reproduced mutations). | C2-4 |
| Y16 | Tests that could have seen this: more users than the batch, chained lock holders, successes that can't be applied. A fair smoke scenario. | §2 |

Decided in §3: S2-7 and M2-L1 (R9), S2-3 and M2-L4 (R10), the money residual (R11), K2-5's priority (R12),
K2-9 (R13). C-L9 from the first round stays deferred.

## 5. After the decisions

1. Y1–Y16 and R9–R13, small commits that each pass.
2. Re-review: ledger-money and concurrency-clock in full, the other two on their areas.
3. `make verify` exiting 0 in one run on a quiet machine, bid latency against `main`, and the corrected smoke
   test of criterion 3 with real processes.
4. `report.md`, and the R8 finance-resolution command as its own task (still a launch blocker).
