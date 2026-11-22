# B09e — Contract made true, and payment sheets — plan

**Status: approved with R9 = A (the user, 22 Nov 2026, 21:18). The hour ends at 22:18.**
**Written:** 22 Nov 2026, against `main` 6137c5b (contract 0.8.0) · **Branch after approval:** `task/B09e`
**Migration:** none · **New dependencies:** none · **WS schema and golden CSVs:** unchanged

"Probe" below means I ran it on 6137c5b in a throwaway copy with Testcontainers. "Read" means I only read the code.

---

## 1. The decision: R9, a stored payment sheet

A replayed `POST /wallet/topups` (same key) returns its stored 201. Probe, after one successful create:

| Since the create | Replay today | With A | With B |
|---|---|---|---|
| nothing changed | sheet | sheet | sheet |
| `TOPUP_ENABLED` switched OFF | **sheet** | null | sheet |
| on a break | **sheet** | null | sheet |
| excluded | **sheet** | null | sheet |
| final phase of the user's drop | **sheet** | null | sheet |
| balance reached the cap (room 0) | **sheet** | null | sheet |
| past `payableUntil` | **sheet** | null | sheet |
| 30 days later | **sheet** | null | sheet |
| **already paid** | **sheet, status PENDING** | null | sheet |
| FAILED at telebirr | **sheet** | null | sheet |

### A (recommended)
- The replay keeps its 201, order and every other stored field. Only `telebirrPayload` becomes null, unless the
  order is PENDING, before `payableUntil`, and passes the create's checks now.
- The stored row is never changed, telebirr isn't called and nothing is written.
- Contract **0.9.0** (breaking: a replay is no longer word for word).
- Limits: the null carries no reason, the stored `status` can be old (the client polls), and a sheet the client
  kept still depends on telebirr honouring the expiry (Q2b).
- Approving A approves this edit to CLAUDE.md rule 5, and no other:

```diff
-5. **Idempotency everywhere money or state moves.** `Idempotency-Key` header → `bid_attempts`/`idempotency_keys` unique on `(user_id, key)`; a replay returns the stored response.
+5. **Idempotency everywhere money or state moves.** `Idempotency-Key` header → `bid_attempts`/`idempotency_keys` unique on `(user_id, key)`; a replay returns the stored response (one exception, R9: a replayed top-up's `telebirrPayload` is null unless that sheet is payable and allowed now).
```

### B
- Code unchanged. The contract says that a replay can hand out a sheet that mustn't be opened.
- Rule 9 then rests on telebirr's expiry (Q2b, unanswered) and on every client checking before it opens one.
- Contract **0.8.1**.

**Decided: A.** R9 was the only question. Everything below was approved with it. What is marked B doesn't apply.

---

## 2. Criteria → tests

New files: **R** `tests/integration/test_b09e_replayed_sheet.py` · **L** `tests/integration/test_b09e_late_payment.py` ·
**S** `tests/contract/test_b09e_schema.py` · **P** `tests/contract/test_b09e_statements.py`

| # | Criterion | Tests | Today |
|---|---|---|---|
| 1 | R9 for flag, break, exclusion, final phase, cap, expiry; contract says so | R `test_replay_sheet_follows_the_rules[flag,break,excluded,final,cap,expiry,30days,paid,failed]` | fail (probe) |
| | | R `test_replay_keeps_the_sheet_while_allowed`, R `test_replay_changes_nothing_stored` | pass, must stay so |
| | | R `test_sheet_is_back_when_allowed_again`, R `test_replay_after_the_call_is_checked_too` (the second replay point) | new |
| | | R `test_null_replay_matches_contract` | new |
| | *If B* | R `test_replay_is_word_for_word[same cases]` instead | pass |
| 2 | A payment after `payableUntil`: one case, still credited | L `test_late_payment_one_case_and_credited[notify,query]` | fail (probe: credited, no case) |
| | | L `test_late_payment_that_waits_keeps_both_cases`, L `test_late_repeat_one_case` | fail |
| | | L `test_payment_in_time_no_case[before,exactly]`, L `test_untimed_answer_no_case`, L `test_message_after_paid_no_late_case` | pass, must stay so |
| | | `tests/unit/core/test_payments.py::test_paid_late` | fail, against a stub |
| 3 | C2 items corrected, no false sentence | P `test_signed_copies_do_work_three_times`, P `test_verified_other_merchant_is_limited`, P `test_stale_other_amount_is_queried_not_flagged`, P `test_webhook_503_may_have_applied`, P `test_topup_key_is_free_for_bids`, P `test_refused_cancel_keeps_its_approval` | pass: they pin what the new text says |
| | | The `contract-keeper` pass (wording can't be proved by a test) | — |
| 4 | The schema test catches each kind of drift | S `test_parameters_match`, S `test_security_matches`, S `test_request_schema_matches`, S `test_success_schema_matches`, S `test_retry_after_declared`, S `test_full_ledger_page` | draft adapted to 0.8.0 |
| | | S `test_drift_is_caught[15 mutations]` | **7 of 15 fail** (probe) |
| | | S `test_undeclared_retry_after_fails` | fail (read) |
| 5 | Golden unchanged, notes gone | S `test_no_sync_note` | fail |
| | | `tests/golden/test_golden_files_fresh.py`, `git diff --exit-code main -- contracts/golden` | pass |

The seven mutations the draft misses: a map's value type, nullability through an enum, a response bound, a
parameter's pattern, optional security, another security scheme, and a deleted 429 with its `Retry-After`.

---

## 3. Design

### R9 (if A)
- One helper in `topups/service.py`, used at both replay points. It reuses `_can_be_paid` and `_assert_may_pay`.
- A 409 from a check means a null payload. Anything else (a lock timeout, a 5xx) propagates.
- `shared/idempotency.py` is unchanged, so no other route can get the exception.

### Late payment
- Case kind `PAYMENT_LATE`, opened in the transaction that makes the order PAID. `finance_cases` takes any kind
  of that shape, so there is no migration. The credit, or the wait, is untouched (R5).
- Late means strictly after `payableUntil`, as the mock judges it.
- The time is the query's `paidAt`, or for a notify its `notifyTime`, because a notify has no payment time. The
  case's `code` says which one was used.
- Only the message that makes the order PAID is judged, so a resend about a paid order isn't late.
- An answer with no time opens no case. Settlement rows have no time either: they trigger a query.
- `docs/telebirr.md` Q3 gets the question "which notify field is the payment's time?".

### Schema test
Five operations: the four wallet routes and the payment webhook. It compares required fields, types, map value
types, nullability, enums, bounds, parameters, exact security, and a fixed table of which operation must declare
`Retry-After`. The runtime check also fails on a header the contract doesn't declare.

A strict comparison of today's contract found no wrong field, type or enum on those five, and these differences:

| Difference | Resolution |
|---|---|
| `waitingTopupSantim`, `topupRoomSantim` have `minimum: 0` only in the contract | `Field(ge=0)` in `WalletOut` |
| `telebirrPayload` is any object in the contract, strings in the code | the contract says string values |
| an optional `cursor` reads as nullable in FastAPI | normalised: absent is not null |
| Idempotency-Key has `format: uuid` only in the contract | normalised: both have the same pattern, which is compared |
| response models forbid extra fields | normalised: `strictly()` already checks bodies for them |

---

## 4. Contract changes (first in each commit)

Line numbers are `contracts/openapi.yaml` at 6137c5b.

### The spec's items that still stand

| Item | Where | False or missing now | Will say | Evidence |
|---|---|---|---|---|
| C2-1 | 26, 770, 800, 816 | word-for-word replay; checks on every retry that hands out a payload | as R9 decides | probe |
| C2-3 (rest) | changelog | items not all marked; key binding is under Clarified | **Frontend** on each; key binding under Breaking | read |
| C2-7 | 63 | a verified body is never limited | a payment notify of this merchant within the size limit isn't; another merchant's is | probe: 400, 400, 429 |
| C2-7 | 1044 | later copies do no work | copies 2 and 3 are processed again; a credit happens once | probe |
| C2-7 | 1045 | another amount is flagged | if fresh or already PAID; an old or undated one makes us ask telebirr | probe |
| C2-8 | 628 | never makes other bidders wait; two causes | waits briefly per lock while holding the drop; lists the causes | read; K2-3 |
| C2-9 | 34 | the key on another route is 422 | except bids, which have their own keys | probe: 201 |
| C2-11 | 458 | A4b has only a minimum | at least max(100, shortfall), at most `topupRoomSantim` | read |
| C2-11 | 800 | "check `payableUntil`", on no stated clock | server time; see conflict 4 | read |
| C2-12 | 1223 | "finance has to make room first" (no tool can) | nothing changed and the approval stays pending until `expiresAt`: approve again once there is room, pause a LIVE drop meanwhile, else escalate | probe |

### Also false, found while planning (criterion 3 needs them)

| Where | Says | True |
|---|---|---|
| 774 | found within 5 minutes; later by settlement | can take longer (B09b); settlement only triggers a query |
| 816, 835 | nothing handed out, and no more | the order may exist: it holds room and its key (probe: room 100000 → 95000 after a 409) |
| 334, 1489, 1495 | top-up answers 409 on a break or exclusion | a new one does; a retry of a closed order is 201 with null, and so is a replay under A |
| 1061 | a 400 is "not processed" | a refund notify opens cases and holds the credit (probe) |
| 1076 | after a 503 nothing was applied | it may have been: credited (probe), or a case opened (probe) |
| 1668, 1709, 1730 | "until finance settles it" | no tool does that until B09f: show "contact support" |
| 1673 | the most a top-up may be now | as far as the cap goes: flag, break, phase and order limits still apply |
| 1708 | PENDING lasts up to 24 hours | until telebirr answers after 24 hours, longer in an outage |
| 770, 1714 | can't be paid after `payableUntil` | we ask telebirr to refuse it (Q2b); a later payment is credited or waits, and is flagged |
| changelog 35 | a refund notify "sent there" is stored | sent to the payment webhook: the removed URL is 404 |

### Changelog and version
- 0.9.0 with A, 0.8.1 with B. Same version in `app/entrypoints/api.py`.
- drop-frontend holds **0.5.0**, so it will read several entries at once. The new entry says so, and the 0.7.0
  statements that 0.8.0 removed (returns, "keep returns", `refundableSantim`) are marked as superseded.
- Both "don't sync" notes and the one in openapi.yaml go **only if the review finds criterion 3 met**.

---

## 5. Files

| Change | Files |
|---|---|
| Contract | `contracts/openapi.yaml`, `contracts/CHANGELOG.md` |
| R9 | `app/modules/topups/service.py` |
| Late case | `app/core/payments.py`, `app/modules/topups/{cases,payments,webhooks,reconcile}.py` |
| Schema | `app/modules/wallet/schemas.py` |
| Version | `app/entrypoints/api.py`, version docstrings in wallet and topups |
| New tests | R, L, S, P |
| Changed tests | `test_b09_review_sheets.py::test_stored_answer_replays_as_it_was` (reversed by A) |
| | `test_topups_api.py::test_same_key_same_order` (a paid order's replay has no sheet, with A) |
| | `test_b09g_no_returns.py::test_refund_reported_before_it_settled_is_never_credited[query]` (ages the order 14 min, not 1 h, so it isn't also late; assertion unchanged) |
| | `tests/contract/test_b09_responses_match_contract.py` (`strictly`: undeclared `Retry-After`) |
| Docs | ADR-015, `docs/telebirr.md`, topups README, this task's spec and report; CLAUDE.md rule 5 only with A |

---

## 6. Conflicts between docs

| # | Conflict | Handling |
|---|---|---|
| 1 | Rule 5 (replay as stored) against rule 9 and R5-A | **R9, asked above** |
| 2 | The spec's title and scope say 0.7.0; its banner says 0.8.0 and drops items | The banner wins. C2-2, C2-5, C2-6, C2-10 and the returns parts of C2-3 (including "within 24 h") aren't done: they are gone |
| 3 | Criterion 2 says "a payment's time"; our notify format has none | `notifyTime`, labelled on the case, and a question to telebirr |
| 4 | C2-11 says compare on server time; REST sends none | With A the same-key POST is the authority. Otherwise the live `pong.serverTime` |
| 5 | TDD §5.5 rounds A4b up to a preset; §2.3 limits it to the room | §2.3 is newer: never above the room |
| 6 | TDD §2.2 says query every 5 min, ADR-015 every minute, B09b shows neither bound holds under load | The contract promises no bound. The code is B09b's |
| 7 | ADR-015 says a 50 ms bid wait; B09c shows it is per lock | The contract describes today's code. B09c updates it |
| 8 | `/task` asks for every relevant reviewer and fix until green; the spec says one reviewer, one pass, 1 h | The spec wins (agreed 22 Nov 2026) |
| 9 | CLAUDE.md still names TDD v1.2 and `return_refunds`; the flags README still waits for B09a | Not touched here. Listed in the report |

---

## 7. Risks

- **The settle path changes and no money reviewer runs** (the spec names `contract-keeper` only). The change is
  one case insert. All payment tests run, and their books check stays on.
- **False late cases:** a payment in the last seconds whose notify is stamped after the expiry, or clock skew
  between telebirr and our database. It costs finance a look and never holds money. Nobody can close a case
  until B09f.
- **Missed late cases:** a query answer without `paidAt`.
- **A replay costs about six more reads** with A. The route is rate limited per user.
- `Field(ge=0)` would turn a negative room or waiting sum into a 500. Both are non-negative by construction.
- **Sync isn't launch:** B09b, B09d, B09f and telebirr's answers still block `TOPUP_ENABLED`.
- Other routes' schemas stay uncompared. The bid response already differs in three bounds (probe): a follow-up.

---

## 8. Order and time (limit 1 h, counted from approval)

| Step | Min |
|---|---|
| Branch, commit spec and plan with the decision | 2 |
| Schema test and mutations, red then green | 9 |
| R9, red then green, with its contract text | 7 |
| Late payment, red then green | 7 |
| Wording, pins, changelog, version | 11 |
| Payment and contract tests, `make check` | 4 |
| `contract-keeper`, one pass, with nothing else running | 4 |
| Remove the notes if criterion 3 is met, then `make verify` | 16 |
| **Total** | **60** |

- There is no slack. At 60 minutes I stop and report, with `make verify` unfinished if that is where it is.
- Before verify: mains power (on battery at 83% while planning) and free disk (5.6 GB, 99% full now).
- A timing guard that fails is rerun alone and reported. No threshold is changed.
- No remote, so no PR. The branch waits for the user's word to merge.
