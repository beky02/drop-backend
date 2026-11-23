# B09h — What B09e's review left: contract wording and the schema test — report

**Date:** 22–23 Nov 2026 · **Branch:** `task/B09h` from `main` e8822dd, 8 commits · **Contract:** 0.9.0 → 0.9.1
(patch, wording only) · **Decisions:** D1–D4 = A · **Migration:** none · **Dependencies:** none · **Not merged,
not pushed** (no remote, so no PR)

**Status: all four criteria met. `make verify` is green.** The sync notes are gone: contract 0.9.1 may be synced to
drop-frontend. `TOPUP_ENABLED` stays blocked (B09b, B09d, B09f, B09i, telebirr's answers).

## In plain words
- The top-up, wallet, webhook, bid-503 and cancel text now says what the server does, as far as two readers and
  the tests can tell. The first reader was me, and I got four sentences wrong. The review caught them, and seven
  more false or imprecise ones in text I hadn't touched.
- The schema test now catches 38 kinds of wrong contract edit on these routes, up from 15.
- Only prose and the version changed in `openapi.yaml`. No behaviour changed. Under `app/` only the five
  version strings of D1-A.
- Planning found three payment bugs (P1–P3), listed as B09i. The contract describes today's behaviour, so
  B09i will change it again.

## Criteria and evidence
Files: **S** `tests/contract/test_b09e_schema.py`, **W** `tests/contract/test_b09h_wording.py` (fast),
**P** `tests/contract/test_b09h_statements.py` (slow, Testcontainers).

| # | Criterion | Evidence | Red first | Result |
|---|---|---|---|---|
| 1 | K1–K6 and the five imprecise sentences corrected | W: 35 sentence cases and 3 Frontend marks. P: 57 behaviour pins. The review, then its fixes | W: 26 failed before my text, 14 more before the review's fixes. P: green before and after, by design | **Met** |
| 2 | Each K7 edit is a case of `test_drift_is_caught`, failing before the fix | S: 10 K7 cases, 2 guard cases, 11 cases from the review | 10, then 11 failed before each fix | **Met** |
| 3 | The notes are gone, and `test_no_sync_note` says so | S `test_no_sync_note[openapi.yaml, CHANGELOG.md, README.md]` | 2 failed | **Met** |
| 4 | Golden unchanged, `make verify` green | `git diff main -- contracts/golden` is empty, and `make golden` regenerates the same files. `make verify` exit 0 at fddced2 | — | **Met** |

In `openapi.yaml`, a parse with every `description` removed equals `main`'s, apart from `info.version`.

## The review (D4-A: one `contract-keeper` pass, at 9a8768b)
It stalled once without findings and was resumed. 17 tool calls, about 5.5 minutes. I reran its 8 probes and its
mutation script in my own copy before fixing anything: all reproduced.

| Id | Class | Finding | Fixed in |
|---|---|---|---|
| R-1 | false, **mine** | "the user's own paid join or bid can" make room for a cancel: not a bid in the drop being cancelled, which is refunded too | eb25089 |
| R-2 | false, **mine** | a later copy of an untimely notify asks nothing (the webhook's Copies) | eb25089 |
| R-3 | false, **mine** | an untimely notify for an unknown order asks nothing: it is flagged | eb25089 |
| R-4 | false, **mine** | a late payment of another amount is neither credited nor waiting | eb25089 |
| R-5 | imprecise | a payment held for a refund report looks like one waiting for room. 0.8.0 promised it is "added when your balance has room" | eb25089 |
| R-6 | imprecise | any refund notify holds the order, whatever status it carries | eb25089 |
| R-7 | imprecise | only a PAID order's trade number counts as used | eb25089 |
| R-8 | false | an oversized body is stored without size and hash, even when it arrived whole | eb25089 |
| R-9 | imprecise | a message during the 24-hour query keeps the order PENDING (read, a race) | eb25089 |
| R-10 | imprecise | the top-up 409's room needed the same qualifier as 502 and 503 (read) | eb25089 |
| R-11 | code | a body that can't be read as JSON (not UTF-8, UTF-16 or UTF-32; nested too deep; an integer over 4300 digits) is 400, undeclared, on every JSON route and before the session. Malformed JSON is 422, as promised | text in eb25089, **corrected after the report** (below); the 400 itself is B09j |
| R-12, R-13 | test holes | 11 wrong edits passed the schema test | aa7b890 |
| R-14–R-16 | test holes | three pins too loose to fail | acdd695 |

My own fix of R-9 was wrong at first ("it is then asked again" is false when the message stops the asking). I
caught it before committing.

## Verification
| Run | Result |
|---|---|
| `make check` at 9a8768b | exit 0 |
| Payment, wallet and invariant integration tests (19 files) at 9a8768b | 395 passed, 1 warning (arq's deprecated `close`) |
| Contract and golden tests at fddced2 | all pass, 11 xfailed (routes not built yet) |
| `make verify` at fddced2, 08:17–08:35, on AC power | **exit 0.** ruff, format, mypy (356 files) clean. **2,963 passed**, 12 xfailed, 1 warning. `app/core` coverage 100%. Contract drift OK, import-linter 6 of 6, bandit clean, pip-audit no known vulnerabilities |
| `make golden` after it | no change |
| After the R-11 correction (3127b0a): contract, golden and the B09h pins | all pass. Only prose and contract tests changed since the green `make verify`, so it wasn't rerun |

- **The 12th xfail** is `test_bid_tx_p95_under_5ms_at_200_per_s`'s known B06 criterion (5 ms), as when it ran alone
  in B09e. B09e's full run counted that test as a failure instead.
- **The timing guards passed, but close to their limits.** The machine was loaded (load average 3–6, mostly a
  browser), and macOS stepped its clock twice in the half hour before:

| Measure | Limit | This run | B09e, alone on `main` |
|---|---|---|---|
| Drop hold p95 (`test_bid_tx_p95…`) | 15 ms | 13.8 ms | 7.8 ms |
| Bids per second reached | — | 123 | 174 |
| Bid HTTP p95 (`test_bid_http_p95_reported`) | 150 ms | 120.5 ms | 55.7 ms |

  Nothing on the bid path changed in this task (`git diff main -- app/` is five version strings). No threshold
  was changed.

## Deviations and mistakes
- **I wrote four false sentences** (R-1 to R-4), in a task whose purpose was to stop that. Each had a plausible
  reading I didn't try to break. The review found them.
- **One commit was amended** (aa7b890): it went in with two lines over the length limit, because my command didn't
  stop when ruff failed. Fixed a minute later, never pushed.
- **Beyond the plan:**
  - P3, found while probing for B09i's spec, is listed there.
  - The R-11 sentence in the conventions, and a 0.9.1 item for it.
  - 0.8.0's waiting text was corrected too (R-5): the plan named 0.7.0 and 0.9.0 only.
- **After the report, my R-11 sentence was false too.** It said a body that isn't valid UTF-8 is 400. Probing for
  B09j's spec showed that UTF-16, UTF-32 and a byte-order mark are read (201), and that deep nesting and huge
  integers are 400 as well. Corrected test-first, with pins for each case, before any merge.
- **The review needed a resume** after stalling. Its one pass still counted as the one pass.
- **D1-A:** under `app/`, exactly the five version strings.

## What the frontend will have to change
Contract 0.9.1, coming from 0.5.0. Every item is marked **Frontend** in `contracts/CHANGELOG.md`. Besides
B09e's list (its report):
1. FAILED or EXPIRED never proves that no money was taken. Offer "contact support".
2. Word every waiting payment for both causes ("paid, waiting"), and never promise that it will be added.
3. Handle a null `dropId`, the top-up's 409 `FLAG_OFF` and `BALANCE_CAP`, and its 502 and 503 (retry with the same
   key, and don't call the payment failed).
4. Send UTF-8 bodies only. A 400 is a client bug.
5. Golden files and the WebSocket schema are unchanged.

## Left open
- **B09i** (P1–P3): an order with a flagged payment or refund can still fail or expire, and still gets its payment
  sheet. A payment on that sheet after a refund report is never credited. It blocks `TOPUP_ENABLED`.
- **R-11:** map a non-UTF-8 body to 422 (`app/shared/errors.py`), or declare the 400 on every JSON operation. Not
  listed as a task yet: your call.
- **B09b will change when the server asks again.** It has to update the Crediting paragraph and P's pins.
- **Not checked:** text and schemas of the other routes. Real telebirr (everything rests on our mock: Q2b, Q3, Q4).
- **Stale, not touched:** CLAUDE.md names TDD v1.2 and `return_refunds`. The flags README waits for the superseded
  B09a and doesn't name B09i (it is under `app/`). TDD §2.2 says a query every 5 minutes. PRD §6 says a credit needs
  a notify.
