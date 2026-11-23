# B09h — What B09e's review left: contract wording and the schema test — plan

**Status: approved with A on D1–D4 (the user, 22 Nov 2026, 23:22).**
**Written:** 22 Nov 2026, against `main` e8822dd (contract 0.9.0) · **Branch:** `task/B09h`
**Migration:** none · **Dependencies:** none · **Golden CSVs and WS schema:** unchanged

"Probe" means I ran it on e8822dd in a throwaway copy with Testcontainers (39 probes, all reproduced). "Read" means
I only read the code. "Trial" means I applied this plan's schema-test fix and wording to such a copy and ran it.

## In short
- K1–K7 are all real.
- The spec's "True" column is itself incomplete for K1, K2, K3 and K5. Copying it would write new false sentences.
- **The spec says "the server is right in every case below". It isn't for K5:** there are two code bugs (D3).
- **The version bump needs a one-line change under `app/`**, which the spec says to ask about (D1).
- K7 can be fixed in the test alone (trial).

---

## 1. Decisions

**Decided: A on all four.** What is marked B doesn't apply.

### D1. The contract version
Rule 7 wants a bump, and `test_app_version_matches_contract` compares it with `app/entrypoints/api.py:206`.
With the bump in the contract only, that test fails (trial).
- **A (recommended): 0.9.1**, a patch. Approves exactly five version strings under `app/`: `api.py:206` and the
  first-line docstrings of `topups/router.py`, `topups/schemas.py`, `wallet/router.py`, `wallet/schemas.py`.
- **B: correct 0.9.0 in place.** Nothing under `app/` changes. drop-frontend holds 0.5.0, so nobody synced 0.9.0.
  It breaks rule 7, and two different texts would both be called 0.9.0.

### D2. False or narrow sentences that the spec doesn't list

| Id | Where | Wrong now | True | Checked |
|---|---|---|---|---|
| N1 | Crediting, Cap | credited when the amount matches and it fits | not if telebirr reported it refunded first: it waits though it fits, and is never credited | probe |
| N2 | webhook | an undated notify only makes us ask | one without `notifyTime` is malformed: 400, and nothing is asked. Only an unreadable time makes us ask | probe |
| N3 | webhook 200 | applied, flagged, left for a query, or a copy | also when there is nothing to change | probe |
| N4 | top-up 502, 503 | 502: "No money moved". Both: the order "holds its room" | this answer moved none, but a concurrent retry's sheet can be paid. Room is held only as Cap says | probe (502), read (503) |
| N5 | changelog 0.9.0 | the bid 503's "causes are listed" | more of them are: the same imprecision as 0.7.0's "all its causes" | read |

- **A (recommended): correct them here.** The goal is "no false sentence", and the notes go in this task.
- **B: list them as another task.** The notes then have to stay, so criterion 3 fails.

### D3. Two code bugs behind K5
Both follow a notify or answer that says a payment of another amount was made (a finance case, money may have moved).
The second part of P1 applies to a used trade number too (read).

| Id | Bug | Evidence |
|---|---|---|
| P1 | The order can still become FAILED or EXPIRED: by a later fresh notify, or when an old notify or the settlement check makes us ask and telebirr says "pending" after 24 h. The user then sees a failed top-up | probe. It contradicts `payments.py:245-246` ("must not expire as if nobody had paid") and `test_payment_webhook.py:219` ("will never expire as unpaid") |
| P2 | Until `payableUntil`, a replay still hands out that order's payment sheet, so the user is invited to pay again | probe: the sheet came back, and the mock took the payment and it was credited. Whether real telebirr would take it is unknown |

**After approval, probing for the B09i spec:** both apply to a used trade number in full. There is also a P3: an
order reported refunded gets its sheet again, and a payment on it is never credited. Listed in B09i with them.

`TOPUP_ENABLED` is OFF, so neither is live. None of B09b, B09c, B09d or B09f covers them.
- **A (recommended): describe today's behaviour here and list both as B09i**, blocking `TOPUP_ENABLED` but not the
  sync. The new text tells the frontend that FAILED and EXPIRED don't prove that no money was taken, which stays
  true after a fix.
- **B: fix them first.** B09h waits for B09i, then describes the fixed behaviour.
- Not offered: fixing them inside B09h. It is wording and tests only, and a money path needs its own reviewers.

### D4. The reviewer pass (the spec leaves it to you)
- **A (recommended): one `contract-keeper` pass before the notes are removed.** I reproduce and fix what it finds
  in text and tests here, with no second pass. Anything needing `app/` stops and comes back to you.
- **B: no pass.** The notes go on my evidence alone. B09e's text had five false sentences that only its review found.

---

## 2. Where the spec's "True" column is incomplete

The plan follows the code in each case. All are probes.

| Id | The spec says | Also true |
|---|---|---|
| K1 | asking stops early after a payment that can't be applied | also after an answer of FAILED or EXPIRED with another amount, for a pending order. A notify saying so doesn't stop it |
| K1 | it stops | not for good: an untimely notify restarts it at any age. So does settlement, but only for a row with the order's amount, and also before 24 h |
| K1 | after a failed query until telebirr answers | an answer we can't use counts as failed, at any age |
| K2 | flagged only if the message has a time | `notifyTime` is when it was sent, so a payment made in time can be flagged too |
| K3 | the changelog is wrong | openapi's webhook paragraph has the same sentence |
| K5 | a later message can make it PAID | or FAILED or EXPIRED (P1) |

---

## 3. Criteria → tests

Files: **S** `tests/contract/test_b09e_schema.py` (extended) · **W** `tests/contract/test_b09h_wording.py` (new, fast) ·
**P** `tests/contract/test_b09h_statements.py` (new, slow: the probes, rewritten as typed tests)

W only proves that a known false sentence is gone and its correction is there. P pins the behaviour behind the new
sentence. Neither proves that a sentence is true: that takes reading, hence D4.

| # | Criterion | Text test (red first) | Behaviour pins (green before and after) |
|---|---|---|---|
| 1 | K1 | W `test_sentence_corrected[K1]` | P `test_failed_query_is_repeated`, `test_untimely_notify_asks_at_any_age`, `test_which_reports_stop_asking`, `test_settlement_asks_only_for_the_amount` |
| 1 | K2 | W `[K2-openapi,K2-changelog]` | P `test_notify_time_is_when_it_was_sent`, existing `test_untimed_answer_no_case` |
| 1 | K3 | W `[K3-openapi,K3-changelog]` | P `test_old_amount_judged_when_paid`, existing `test_stale_other_amount_is_queried_not_flagged` |
| 1 | K4 | W `[K4]` | P `test_room_held_20_minutes_still_payable` |
| 1 | K5 | W `[K5-openapi,K5-changelog]` | P `test_unapplied_payment_can_still_be_paid`, `test_unapplied_payment_can_still_close` (says it pins P1) |
| 1 | K6 | W `test_frontend_marked[dropId,topup-409,topup-502-503]` | none: changelog only |
| 1 | Admin cancel | W `[I1]` | P `test_own_bid_makes_room` |
| 1 | Oversized body | W `[I2]` | P `test_oversized_stored_in_part` |
| 1 | "All its causes" | W `[I3]` | none: wording only |
| 1 | Key binding | W `[I4-openapi,I4-changelog]` | P `test_order_limit_429_binds_nothing` |
| 1 | Used trade number | W `[I5]` | P `test_used_trade_flagged_only_if_it_would_pay` |
| 1 | N1–N5, with D2-A | W `[N1..N5]` | P `test_refund_reported_first_waits_though_it_fits`, `test_notify_without_time_is_malformed`, `test_200_when_nothing_changes`, `test_502_can_follow_a_payment` |
| 2 | Each K7 edit is caught | S `test_drift_is_caught[...]`, the ten cases below. **All ten fail today (trial)** | S `test_request_schema_matches` (now five operations), new `test_problem_schema_matches`, `test_retry_after_declared` |
| 3 | The four notes are gone, and a test says so | S `test_no_sync_note` (both files) | — |
| 4 | Golden unchanged | — | `tests/golden/test_golden_files_fresh.py`, `make golden`, `git diff --exit-code main -- contracts/golden` |
| 4 | `make verify` green | — | the full gate, output in the report |

| K7 | New cases of `test_drift_is_caught` | The fix in S |
|---|---|---|
| 1 | `code not required` | every error response of the five operations is compared with a written-out Problem (required comes from `ProblemError.body()`, codes from `ErrorCode`) |
| 2 | `status loosened` | the same |
| 3 | `webhook body` | the webhook's body is written out: the code generates none |
| 4 | `RetryAfter maximum` | the header's whole schema is compared |
| 5 | `maxProperties`, `minProperties` | both are compared bounds |
| 6 | `oneOf`, `allOf`, `not` | compared. A schema keyword the test doesn't understand now fails, also beside a `$ref` |
| 7 | `GET body` | request bodies are compared on every operation, absence included |

Trial, with the wording, the schema fix and D1-A: 206 contract and golden tests passed (11 xfailed, as on routes not
built yet), and ruff and mypy were clean on the changed test. `make verify` was not run.

---

## 4. Contract changes (first in each commit)

### The long ones, as they will read

**Crediting** (K1, N1):
> **Crediting:** the balance is credited when telebirr confirms a payment of the order's amount that can be applied
> and it fits, unless telebirr reported the order refunded (see Cap). telebirr's notify says so, or the server finds
> out by asking. It asks from about 2 minutes after the order was created until it gets a usable answer to a query
> sent once the order is 24 hours old: a query that failed is repeated at any age. It stops earlier when the order is
> PAID, or when a fresh notify or an answer reports a payment that can't be applied (another amount, another order's
> trade number), or an answer reports a pending order failed or expired with another amount. It starts asking again
> at any age, also after it stopped, if the order isn't PAID and a notify comes with an old, future-dated or
> unreadable `notifyTime`, or the daily settlement check (the last three days) lists a payment of the order's amount.
> That check never credits by itself. A credit usually takes a few minutes but has no time bound (longer under load
> or in a telebirr outage), so don't promise one.

**`payableUntil`**, from its third sentence (K2):
> One made later anyway is handled like any other payment. It is flagged to finance only if the message that made the
> order PAID has a time after this: the `paidAt` of telebirr's answer, or a fresh notify's `notifyTime` (when it was
> sent, so a payment made in time can be flagged too).

**Payment notify**, replacing its second sentence (K3, N2):
> One with an older, future-dated or unreadable `notifyTime` only makes the server ask telebirr, if the order isn't
> PAID, and that answer decides: the notify's amount isn't judged. If the order is PAID, nothing is asked and the
> notify is compared with the payment (see below). One without a `notifyTime` is malformed.

**`TopupOrder.status`**, from its third sentence (K5):
> A PENDING order becomes FAILED or EXPIRED when a fresh notify or an answer says so for the order's amount, or
> EXPIRED when a query sent once it is 24 hours old is answered pending or no such order. So PENDING can last longer
> than 24 hours. A payment that can't be applied (another amount, another order's trade number) in a fresh notify or
> an answer is flagged and doesn't change the status by itself. A later valid notify or answer can still change it,
> as above. So FAILED or EXPIRED doesn't prove that no money was taken. No tool lets finance settle one yet.

### The short ones

| Id | Where | Will say |
|---|---|---|
| K2 | changelog 0.9.0 | handled like any other. Flagged only if the message that made it PAID is timed after it (`paidAt`, or a fresh notify's `notifyTime`, which is when it was sent) |
| K3 | changelog 0.9.0 | an old notify's amount is judged only if the order is PAID |
| K4 | Cap | until it is no longer PENDING or is 20 minutes old (5 minutes after `payableUntil`: it may still be paid later) |
| K5 | changelog 0.7.0 | a payment that can't be applied doesn't change the status by itself, but a later valid notify or answer can, and no tool lets finance settle one yet |
| K6 | changelog 0.7.0, `dropId` | **Frontend:** handle null: such an entry links to no drop |
| K6 | changelog 0.7.0, 409 | **Frontend:** on `FLAG_OFF` say top-ups are unavailable. On `BALANCE_CAP` refetch the wallet and show the room |
| K6 | changelog 0.7.0, 502/503 | **Frontend:** retry with the same key (503: after `Retry-After`) and don't say that the payment failed |
| I1 | admin cancel 409 | No admin route or tool makes room yet (the user's own join or bid does) |
| I2 | changelog 0.7.0 | What arrives unverified is stored in part, an oversized body too (not at all over the rate limit) |
| I3 | changelog 0.7.0 | (more of its causes: 0.9.0) |
| I4 | conventions, changelog 0.7.0 | from the first attempt that records an order (a 429 records none) |
| I5 | webhook, flagged | a fresh notify that would make the order PAID with another order's trade number (not credited) |
| N1 | Cap | a payment reported refunded before it was credited waits too, also if it fits, and is never credited |
| N3 | webhook 200 | …, left for a query to telebirr, nothing to change, or a copy… |
| N4 | top-up 502, 503 | This answer moved no money. The order holds its room as Cap says |
| N5 | changelog 0.9.0 | more of its causes are listed |

### Version and notes
- With D1-A, a 0.9.1 entry: wording only, sync this version, read 0.6.0 to 0.9.1 when coming from 0.5.0, the older
  entries were corrected in place. **Frontend:** FAILED and EXPIRED don't prove that no money was taken.
- The four notes go in the last contract commit, after D4's pass.

---

## 5. Files

| Change | Files |
|---|---|
| Contract | `contracts/openapi.yaml`, `contracts/CHANGELOG.md` |
| New tests | `tests/contract/test_b09h_wording.py`, `tests/contract/test_b09h_statements.py` |
| Changed tests | `tests/contract/test_b09e_schema.py`. Version docstring of `test_b09_responses_match_contract.py` |
| Under `app/` | **none**, except D1-A's five version strings |
| Docs | this plan, `report.md`, the spec's status. With D3-A also `docs/tasks/B09i/spec.md` and the blocker lists in KICKOFF and B12 |
| Not changed | migrations, golden CSVs, WS schema, `tools/`, every behaviour |

The flags README's blocker list is under `app/`, so it won't name B09i. B12's list will.

---

## 6. Conflicts between docs

| # | Conflict | Handling |
|---|---|---|
| 1 | Spec "a change under `app/` means stop and ask" against rule 7 and the version test | **D1** |
| 2 | Spec "the server is right in every case" against P1, P2 and the code's own comment and test | **D3** |
| 3 | `/task` runs the relevant reviewers, the spec says B09e's one pass is used | **D4** |
| 4 | Spec's "True" column against the code | §2: the code wins |
| 5 | `contracts/README.md` has bump rules for breaking and additive changes, none for wording | patch, as B09e planned for wording only |
| 6 | `/task` says open a PR, and the repo has no remote | local branch. Merge on your word |
| 7 | PRD §6 "credited only after a verified notification" against TDD §2.2 step 6 and ADR-015 (a query's answer credits too) | the contract follows TDD and code. PRD not edited |
| 8 | TDD §2.2 "query every 5 min" against ADR-015 and code (every minute, then every 3) | the contract names no interval. TDD not edited |
| 9 | CLAUDE.md names TDD v1.2 and `return_refunds` in the lock order, against TDD v1.3 and ADR-016 | not edited. Already in B09e's report |
| 10 | TDD §5.5 rounds A4b up to a preset, §2.3 limits it to the room | the contract already follows §2.3. Not edited |

---

## 7. Risks

- **I write new false sentences, as in B09e.** Each new claim has a probe or is marked read, and D4 adds a reader.
- **I checked the wallet, webhook, bid 503 and cancel text only.** Other routes' text and schemas stay unchecked.
- **B09b will change when the server asks again**, so it has to update the Crediting paragraph and its pins.
- **P pins a bug (P1).** Its docstring says so, and B09i flips it.
- **Schema holes remain outside K7:** a deleted error status is seen only by the response tests, and other response
  headers and other routes aren't compared.
- **Everything rests on our telebirr mock** (Q2b, Q3, Q4). Sync isn't launch: `TOPUP_ENABLED` stays blocked.
- **`make verify` may fail on timing again.** B09e's run lost both bid guards on battery under load. This Mac was on
  battery at 58% while planning. I'll check mains, sleep, disk and load first, rerun a failed guard alone and change
  no threshold. If the full run isn't green, criterion 4 is reported as not met.

---

## 8. Order after approval (about 1 hour)

| Step | Min |
|---|---|
| Branch, commit the plan with the decisions | 2 |
| Schema test: ten cases red, then the fix | 6 |
| Wording tests red, pins green, then contract text and version | 18 |
| Payment and contract tests, `make check` | 5 |
| `contract-keeper` (D4), nothing else running, and its fixes | 10 |
| Remove the notes with `test_no_sync_note` red first | 2 |
| `make verify` and `make golden`, on mains power | 17 |
| Report | 3 |
