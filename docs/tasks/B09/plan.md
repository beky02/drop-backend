# B09 — Top-up, notify webhook, reconciliation, return to telebirr — plan

**Branch:** `task/B09` (from `main` 68f0bba) · **Status:** approved 22 Nov 2026 as written (the recommended option
for D1–D26).
**Sources:** `spec.md`; TDD §0, §1.1, §2.2–2.4, §3.4, §4, §5.5, §7, §8.2–8.3, §10.2–10.3, §11.2; PRD §5.3 (S6), §6,
§7.2, §8, §10.1, §11.3; CLAUDE.md rules 1–11; ADR-006, -007, -009, -011, -013, -014; `docs/telebirr.md`; the B02, B03
and B04 hand-offs; `contracts/openapi.yaml` 0.6.0; `contracts/golden/refund_alloc_cases.csv`; migrations 0001–0005.
**Golden CSVs:** unchanged. **New dependencies:** none. **Contract:** 0.6.0 → 0.7.0. **Migration:** `0006_payments`.

---

## 0. Decisions (approved: option A for each)

### 0.1 Product and money calls

| # | Question | Recommended (A) | Alternatives |
|---|---|---|---|
| **D1** | The spec's schedule can't meet criterion 3. "PENDING > 2 min, every 5 min" credits up to **419 s** after payment; the criterion says 300 s (F1). | Run the job **every minute**. An order is queried from 2 min old, each minute until 15 min old, then every 4 min until 24 h. Simulated worst case: under 300 s for a payment at any second of those 24 h, with a minute to spare for a slow run. | **B:** keep the 5-minute cron and relax criterion 3 to 7 min. |
| **D2** | A **paid** top-up that would pass the ETB 1,000 cap when it arrives. Today the credit raises `BALANCE_CAP`, the order rolls back to PENDING and the user's money is stuck (F2). A check at creation can't prevent it: two payment sheets, or a refund landing in between. | Check `balance + amount ≤ cap` at creation. At payment, if it no longer fits: mark PAID, **don't credit, refund the whole order to telebirr automatically**, open a finance case. The cap stays exact. | **B:** hold it uncredited with a finance case, no automatic refund. **C:** credit above the cap, up to ETB 2,000 (reopens B03 K1). Reserving the cap for pending orders is rejected: an abandoned payment sheet would lock the user out. |
| **D3** | A return over several orders can partly fail, but a reversal must equal one whole debit and may happen once (F3). | **One `RETURN_TO_TELEBIRR_DEBIT` per order refunded**, all in the request's transaction, `ref_id` = that refund's id. If refund(30) fails, exactly 30 comes back. History shows −100 and −30, not −130. | **B:** one debit, and relax the 0002 trigger to allow partial reversals (weakens a money guard). |
| **D4** | What counts as "refund fails"? A timeout is not a failure: reversing after one can pay the user twice. A refusal after a timeout is ambiguous too (F4). | Reverse only on (a) a known refusal code on the **first** attempt, or (b) a signed refund notify saying FAILED. Timeout, 5xx or "processing": retry with the same refund id. Any other refusal: keep the debit, open a finance case. | **B:** reverse on any refusal, as the spec reads literally (risk of paying twice). |
| **D5** | An order older than telebirr's refund window. Spec: "reversal if refund fails". TDD §2.3 and ADR-007: "finance case for manual settlement". | Keep the debit, mark the refund `REVIEW`, open a finance case. The return stays PENDING until finance settles it. | **B:** reverse and tell the user it can't be returned automatically (they can spend it, and never get it out). |
| **D6** | PRD §7.2 "No top-ups during the final phase". The spec, TDD and contract don't mention it, and no other task owns top-ups. | Enforce it: 409 `TOPUP_CLOSED_FINAL_PHASE` (new code) while the user is registered in a LIVE or PAUSED drop that is in its last phase. An order created earlier is still credited. | **B:** leave it to a follow-up. The PRD rule stays unenforced while `TOPUP_ENABLED` is OFF. |
| **D7** | Top-ups while on a break or self-excluded. No doc says. | Refuse with the existing `ON_BREAK` / `EXCLUDED`. Returns are always allowed. | **B:** allow both. |
| **D8** | PRD §6 says "credited **only after a verified notification**"; the spec requires crediting from reconciliation, and the mock's query answers are unsigned. | A verified query answer also counts. The mock wire format signs query, refund and settlement answers with telebirr's key and the adapter checks the signature and the echoed id. | **B:** trust TLS alone for those answers. |
| **D9** | `POST /webhooks/telebirr/refund` is in TDD §7.2 and the contract, but not in the spec, and no other task has it. D4 depends on it for asynchronous refunds. | Include it. The port's notify event gains the refund id (F5). | **B:** defer; a "processing" refund then waits for a retry or for finance. |
| **D10** | The return endpoint answers 202 and the contract has no way to learn the outcome. | Add `GET /wallet/returns/{returnId}`. | **B:** no endpoint; the app infers it from the ledger. |
| **D11** | `drop_readonly`, the role of the internet-facing gateway, can read `payment_events.raw_body`, which may hold payer phone numbers and names (F8, rule 11). | Column grants: `drop_readonly` keeps every column except the bodies. | **B:** leave it to B12's column-restricted gateway role. |
| **D12** | Returns and reversals can be inserted with no refund behind them, and an order can be inserted already PAID and credited (F6, F7). | DB guards in 0006 (§2.2). **20 existing tests need fixture edits** (assertions unchanged), and 3 schema/grant tests need their lists updated (measured, §5). | **B:** nightly invariants only. |

### 0.2 Defaults I'll take unless you object

| # | Conflict or gap | Default |
|---|---|---|
| D13 | "Newest first": `created_at` or `paid_at`? (left open by B02) | `paid_at DESC, id DESC`, stamped with the DB clock. Only credited orders count. |
| D14 | Spec says "call telebirr" in the request; contract says 202 "within 24 h"; rule 3 bans network calls in the transaction. | The request debits, stores and answers `202 PENDING`. The worker sends refunds on a 10 s cron. Nothing is enqueued to Redis from the handler (rule 6). |
| D15 | Lock order: CLAUDE.md stops at `spend_counters`; a naive webhook would take order → wallet and deadlock with a return. | idempotency key → **wallet → topup_orders → return_refunds**, in every path. Needs `wallet.lock_for_update()`. |
| D16 | B04 hand-off "check `notifyTime` freshness" vs TDD §10.3 "late notify" must work. | A stale (> 24 h) or future (> 5 min) signed notify is stored and makes the order due for a query now. It doesn't credit by itself. |
| D17 | "Store the raw body": `jsonb` refuses non-JSON, NUL, lone surrogates and huge numbers, so a forged notify could cause a 500 instead of being stored (F9). | New `raw_bytes bytea` holds the exact body. `raw_body` holds the parsed object only when the signature is valid and Postgres accepts it, else `{}`. |
| D18 | Criterion 2 stores every forgery for good in an append-only table, from an unauthenticated route. | 8 KiB body limit (longer: first 8 KiB stored, 400). **Invalid** notifies are limited to 30/min per IP, then 429 and not stored. Valid ones are never limited. |
| D19 | "Finance case": no table and no admin API exist. | Append-only `finance_cases`, unique per (kind, subject), with a Sentry alert after commit (kind and count only). The console and resolution flow are a follow-up. |
| D20 | "Settlement report": no port, and the format is open (`docs/telebirr.md` Q5). | `TelebirrPort.fetch_settlement(day)`, a mock endpoint, and append-only `settlement_items`. A mismatch opens a case. The report never credits by itself: it makes the order due for a query. |
| D21 | `amountSantim` has a minimum and no maximum. | Maximum 100,000 on top-ups and 200,000 on returns. Amount over the balance → `INSUFFICIENT_FUNDS` + `shortfallSantim`; within the balance but over what top-ups can take back → `INSUFFICIENT_REFUNDABLE`. |
| D22 | TDD §2.2 puts the idempotency key in the body and §7 uses `{code,message,details}`. | The contract wins: header, problem+json. |
| D23 | A reversal can hit the ETB 2,000 hard ceiling (F2). | The refund stays FAILED, a case opens and the worker retries the reversal until it fits. |
| D24 | CLAUDE.md rule 9 and PRD §11.3 "no ETB can move with flags off" vs returns and credits. | Already settled by ADR-009: the flag stops new orders only. Credits of existing orders, returns, refunds and reversals keep working. |
| D25 | Ledger labels need Amharic copy; `om` has none. | English plus a draft Amharic for native review; `om` falls back to English, as Share does. |
| D26 | A suspended user can't call the API; PRD §6 says return "at any time". | Unchanged: 403. Their paid orders are still credited and their queued refunds still go out. Support-driven returns are a follow-up. |

---

## 1. Facts found while planning

Each was reproduced on 22 Nov 2026 on a throwaway Testcontainers Postgres or an in-memory transport, against 68f0bba.

| # | Probe | Result | Handled by |
|---|---|---|---|
| F1 | arq `next_cron` over 600 creation offsets, paid 1 s after creation | 5-min cron: worst 419 s. 1-min cron: worst 179 s. | D1 |
| F2 | Paid order over the cap; two reversals toward the ceiling | `BALANCE_CAP`, order back to PENDING. Second reversal `BALANCE_CAP`. | D2, D23 |
| F3 | Reverse 3,000 of a 13,000 return debit | Refused by `wallet.credit` and by the 0002 trigger. | D3 |
| F4 | Same refund id sent to the mock twice, order paid in between | First FAILED `NOT_PAID`, then SUCCEEDED: a refusal is not final. | D4 |
| F5 | Signed refund notify through `verify_notify` | The event has no refund id, so two partial refunds of one order look the same. | D9 |
| F6 | App role inserts a PAID order, then credits it | Allowed: ETB 1,000 with no payment. | D12 |
| F7 | `RETURN_REVERSAL` with no refund record | Allowed. | D12 |
| F8 | `drop_readonly` on `payment_events.raw_body` | Readable. | D11 |
| F9 | NUL, lone surrogate, NaN, `1e999999`, non-JSON into `raw_body` | All five refused by Postgres. | D17 |
| F10 | Lower `topup_orders.refunded_santim` to release a reservation | Refused by `topup_orders_forward_only`. The B02 hand-off "reserve on the order" can't be built on that column. | Room = paid − refunds not FAILED. `refunded_santim` only grows, on success. |
| F11 | `MockTelebirr.refund` given 200 with `FAILED`, `PROCESSING` or `{}` | **All three return SUCCEEDED.** | Fixed here, test first. |
| F12 | `MockTelebirr.refund` given 409 with an unknown code | FAILED, which would trigger a reversal. | D4; fixed here. |
| F13 | `query_order` answered with another order's id | Accepted as this order PAID. | D8; fixed here. |
| F14 | `verify_notify` given 16 KB of `[` | `RecursionError`, an unauthenticated 500. 8,000 bytes is fine. | Caught in `notify.py`; D18. |
| F15 | A UUID such as `01a20231-2519-7123-8456-abcdefabcdef` in audit data | `audit.write` raises: it looks like a phone number. | **Existing bug on `main`, outside B09** (§7). B09 puts no ids in audit data. |

---

## 2. Files

### 2.1 Contract first (`openapi.yaml` 0.6.0 → 0.7.0, CHANGELOG with **Frontend** notes)

Committed before any code.

- `POST /wallet/topups`:
  - request `additionalProperties: false`, maximum 100,000;
  - 409 `FLAG_OFF`, `BALANCE_CAP`, `ON_BREAK`, `EXCLUDED`, `TOPUP_CLOSED_FINAL_PHASE`; 422, 429, 503;
  - 502: telebirr unreachable, retry with the **same** key to get the same order.
- `GET /wallet/topups/{orderId}`: 404 for an unknown or another user's order. `TopupOrder` gains
  `notCreditedReason` (`BALANCE_CAP` or null). FAILED and EXPIRED can still become PAID after a late payment.
- `POST /wallet/returns`: request exact, maximum 200,000; always `PENDING` at 202; both 409 codes; one ledger line
  per refund.
- `GET /wallet/returns/{returnId}` (new): `{returnId, status, amountSantim, returnedSantim, reversedSantim}`.
- `GET /wallet`: `refundableSantim` = min(balance, refund room), required.
- `GET /wallet/ledger`: opaque cursor, 50 a page, 422 for a bad cursor.
- Webhooks: 200 only after commit, 400 (stored), 429 (invalid notifies over the limit); no Idempotency-Key.
- `ErrorCode` + `TOPUP_CLOSED_FINAL_PHASE`.
- `Problem.shortfallSantim` stays only for `INSUFFICIENT_FUNDS`.
- Rate-limit convention: top-ups and returns, per user.
- `info.version` in the contract and in `create_app`.

### 2.2 Migration `0006_payments` (0001–0005 untouched)

- **`topup_orders`**:
  - new columns `client_key` + `request_hash` (unique per user), `credit_outcome` (`CREDITED`, `OVER_CAP`),
    `paid_event_id → payment_events`, `next_check_at`, `check_count`;
  - partial index on due PENDING orders;
  - insert guard: PENDING, nothing refunded, not paid;
  - → PAID needs `paid_event_id` naming a valid event of that order.
- **`payment_events`**: `raw_bytes bytea`, `body_size int`; `drop_readonly` gets column grants without the two
  bodies (D11).
- **`wallet_returns`** (insert-only): id, user, amount, created_at. Its status is derived from its refunds.
- **`return_refunds`** (one per telebirr refund; its id is the refund request id):
  - `kind` (`RETURN`, `OVER_CAP`), return (null for OVER_CAP), order, user, amount;
  - `status` QUEUED → SENT → SUCCEEDED / FAILED / REVIEW; REVIEW → SUCCEEDED / FAILED; the last two are final;
  - attempts, lease, next attempt, telebirr refund no, failure code;
  - guard: identity frozen, forward-only, and Σ(not FAILED) per order ≤ the order's amount.
- **`ledger_entries` guards**:
  - a return debit needs its QUEUED `RETURN` refund (same id, user, amount), at most one per refund;
  - a reversal needs that refund FAILED.
  - Neither is flag-gated (ADR-009).
- **`finance_cases`**, **`settlement_items`**: append-only, with no-truncate triggers.
- Pinned `search_path`, schema-qualified names, fail closed; downgrade drops all of it.

### 2.3 `app/core` (tests first; stays at 100 % coverage)

- `payments.py`: `decide_payment` (credit, over cap, mismatch, no-op), `refund_outcome` (D4, D5), `return_status`,
  `refund_room`, `next_check` (D1), `topup_check` (cap, final phase).
- `ledger_labels.py`: pure type + parts + locale → label.
- `refunds.py`: logic unchanged; only the docstring that says "reserve on the order" (F10).

### 2.4 `app/shared`, adapters, mock

- `ports.py`:
  - `RefundState` + PENDING;
  - refund notify fields (`refund_request_id`, `refund_state`);
  - `SignedButMalformed` (stored as `signature_valid = true`);
  - `fetch_settlement`.
- `adapters/telebirr`: F11–F14; signed answers (D8); a total timeout per call. `real.py` keeps raising until Q1–Q5
  are answered.
- `config.py`: refund notify URL (https in production), limits, schedule, batch and lease settings, with the
  existing production guards.
- `ratelimit.py`: `topups`, `returns`, `webhook_invalid_ip`. Top-ups get their own in-flight cap, so they can't
  starve login.
- `tools/telebirr_mock_server.py`: signed answers, settlement endpoint, refund notifies, and dev switches for a
  refund that fails, stays processing or times out.

### 2.5 Modules (imports only through `interface.py`)

- **`topups`**: `router`, `webhooks`, `schemas`, `service` (orders), `payments` (the one settle path for notify and
  query), `returns`, `reconcile`, `settlement`, `cases`, `repo`, `interface`. Never writes wallet tables.
- **`wallet`**: `lock_for_update`, a ledger page read, `router` + `schemas` for `GET /wallet` and `/wallet/ledger`.
  README: `RETURN_*` ref = the refund id.
- **`bids`**, **`drops`**: read-only interface functions for labels (bid → drop and number; drop → product name) and
  for the running drops (D6).
- **`invariants`**, each with a detection test:
  - `topup_credit_missing`, `paid_without_evidence`;
  - `refund_projection_mismatch`, `refund_over_order`;
  - `return_total_mismatch`, `return_debit_link`;
  - `return_reversal_missing`, `refunded_and_reversed`.

### 2.6 Entrypoints and docs

- `api.py`: mount the routers.
- `worker.py`: build the adapter at startup and close it at shutdown. Crons: reconcile (every minute), refunds
  (every 10 s), settlement (daily). Each uses DB leases with `FOR UPDATE SKIP LOCKED`, so overlapping runs are safe.
- Docs: ADR-015 (payments: D1–D12, lock order), CLAUDE.md lock-order line, `docs/telebirr.md` (wire format, new
  questions in §6), module READMEs, `.env.example`, compose comment, B12 hand-off.

---

## 3. Behaviour (so you can veto)

### 3.1 Create a top-up

1. Session, consent, rate limit.
2. **Tx 1:** key lock → replay → existing order for this key, or else the checks (flag, break, final phase, cap) and
   insert PENDING. A retry re-checks the flag before handing out a payment payload.
3. `create_order` with no transaction open, under the in-flight cap and timeout.
4. **Tx 2:** key lock → replay or store the 201 with the payload.

A crash or 502 between the steps leaves a PENDING order. The same key reuses it; otherwise it expires.

### 3.2 A notify

1. Read at most 8 KiB and verify (no I/O).
2. Invalid: limit per IP → store `signature_valid=false` → commit → 400.
3. Valid: **tx 1** stores the event (kept even if processing fails). **Tx 2:** wallet lock → order lock → decide →
   PAID + credit, both or neither → commit → 200.
4. A repeat is another event and no second credit (order status, the ledger key `topup:<order id>`, and the unique
   index).
5. Unknown order, another amount, or a trade number already used: no credit, a case, 200.
6. FAILED never overrides PAID. PAID does override FAILED or EXPIRED.
7. A failure in tx 2 is 5xx, so telebirr retries; reconciliation covers it if it doesn't.

### 3.3 Reconciliation

- Claim due orders in a short transaction (lease), query with none open, then settle through the code in 3.2. The
  answer is stored as a `payment_events` row and is the order's evidence.
- After 15 min the next check is set 3 min ahead of the claim, so it runs on the 4th minute tick: a minute of
  margin inside criterion 3.
- 404 or PENDING at 24 h → EXPIRED. A query that failed never expires an order.
- Settlement: yesterday's rows are matched by id. A PAID order or successful refund still unmatched two days later
  opens a case.

### 3.4 A return

1. **Request tx:** key lock → replay → wallet lock → orders lock → `allocate_return` → `wallet_returns` + one
   refund + one debit per allocation → store 202 → commit.
2. **Worker:** claim with a lease (counts as an attempt before the call) → refund with no transaction open → wallet,
   order and refund locks → result.
3. SUCCEEDED → `refunded_santim` grows. FAILED → `RETURN_REVERSAL(reverses=debit)` in the same transaction. Unknown
   → retry with backoff; a case at 24 h.
4. DONE = every refund SUCCEEDED. FAILED = all final and at least one FAILED. Anything else = PENDING.
5. A success reported after a reversal never touches the ledger: it opens a case.

Returns don't give spend-limit room back, and top-ups and returns don't count toward limits. No outbox event: the
mini-app polls (TDD §2.2).

---

## 4. Acceptance criteria → tests

DB tests are `@pytest.mark.slow` (Testcontainers), go through the real app and the real mock server over
`ASGITransport`, and run worker jobs as functions. Every money test ends with `invariants.check_all` → `[]`.

| # | Criterion | Tests |
|---|---|---|
| **1** | Duplicate notify (same body ×3) → one credit | `integration/test_payment_webhook.py::test_same_notify_three_times_one_credit` (three 200s, three events, one ledger row) · `concurrency/test_payments_concurrency.py::test_three_notifies_at_once_one_credit` · `::test_notify_vs_reconcile_one_credit` |
| **2** | Forged signature → stored `signature_valid=false`, no credit, 400 | `integration/test_payment_webhook.py::test_forged_notify_stored_no_credit_400[other_key\|changed_amount\|changed_order\|no_sign\|wrong_sign_type\|not_json\|deep_nesting\|nul\|lone_surrogate\|oversized]` (exact bytes stored; order, wallet and ledger untouched) · `::test_invalid_notifies_rate_limited_valid_never` |
| **3** | Notify lost → reconciliation credits within 5 min (mock) | `integration/test_reconcile.py::test_lost_notify_credited_by_reconciliation` (`deliver=false`, order aged on the DB, job run) · `unit/core/test_payments.py::test_worst_wait_after_payment_at_most_300_s` (every payment second over 24 h, on minute ticks) · `unit/test_worker_schedule.py::test_reconcile_runs_every_minute` |
| **4** | Return 130 from [100 newest, 50] → refund(100) + refund(30) (golden) | `integration/test_returns_api.py::test_return_130_refunds_100_then_30` (amounts and order ids as the mock received them) · `::test_return_matches_golden[<every row of refund_alloc_cases.csv>]` · existing `golden/test_refund_alloc_cases.py` |
| **5** | Refund failure → reversal restores balance; invariants hold | `integration/test_returns_worker.py::test_refund_failure_reversal_restores_balance` (exact balance, invariants) · `::test_partial_failure_reverses_only_the_failed_refund` · `::test_reversal_once_under_retries` · `::test_failed_refund_room_can_be_returned_again` |

| Spec scope and decisions | Tests |
|---|---|
| `POST /wallet/topups` | `integration/test_topups_api.py::test_create_201_payload`, `::test_same_key_same_order`, `::test_retry_after_telebirr_502_reuses_order`, `::test_flag_off_409_nothing_written`, `::test_retry_after_flag_off_gets_no_payload`, `::test_amount_rules_422`, `::test_no_tx_open_during_telebirr_call` |
| `GET /wallet/topups/{id}` | `::test_poll_pending_then_paid_with_balance_after`, `::test_other_users_order_404` |
| `GET /wallet` | `integration/test_wallet_api.py::test_wallet_fields`, `::test_refundable_is_min_balance_room`, `::test_over_cap_balance_shown` |
| `GET /wallet/ledger` | `::test_ledger_labels[<type>-<am\|en\|om>]`, `::test_ledger_pages_stable`, `::test_bad_cursor_422`, `::test_only_own_entries` · `unit/core/test_ledger_labels.py` |
| 200 only after commit | `integration/test_payment_webhook.py::test_commit_failure_is_not_200_event_kept`, `::test_amount_mismatch_case_no_credit`, `::test_unknown_order_case_no_credit`, `::test_trade_no_reused_case_no_credit`, `::test_failed_never_overrides_paid`, `::test_late_paid_after_failed_or_expired_credits`, `::test_signed_but_malformed` |
| D16 freshness | `::test_stale_notify_queries_before_credit` |
| Flag OFF after create | `::test_paid_order_credited_after_flag_off` · `integration/test_returns_api.py::test_return_works_with_flags_off` |
| D1 expiry | `integration/test_reconcile.py::test_expires_only_after_an_answer`, `::test_outage_never_expires`, `::test_two_workers_one_query` |
| D20 settlement | `integration/test_settlement.py::test_match_no_case`, `::test_mismatch_opens_one_case[amount\|unknown\|missing\|not_credited]`, `::test_report_never_credits`, `::test_rerun_idempotent` |
| D2, cap | `integration/test_topups_api.py::test_cap_at_create_409` · `integration/test_payment_webhook.py::test_paid_over_cap_auto_refunded_not_credited` · `concurrency/test_payments_concurrency.py::test_two_payments_race_for_the_cap` |
| D3, D14 | `integration/test_returns_api.py::test_one_debit_per_refund_at_once`, `::test_same_key_one_return`, `::test_insufficient_funds_shortfall`, `::test_insufficient_refundable`, `::test_no_network_in_request` |
| D4, D5 | `unit/core/test_payments.py::test_refund_outcome[<matrix>]` · `integration/test_returns_worker.py::test_timeout_never_reverses`, `::test_refusal_after_timeout_goes_to_review`, `::test_unknown_code_goes_to_review`, `::test_window_expired_goes_to_review`, `::test_crash_after_claim_same_refund_id` |
| D6, D7 | `integration/test_topups_api.py::test_final_phase_409[live\|paused]`, `::test_earlier_phase_ok`, `::test_spectator_ok`, `::test_break_and_excluded_409` · `integration/test_returns_api.py::test_return_allowed_on_break` |
| D8, F11–F14 | `unit/adapters/test_telebirr_mock_adapter.py::test_refund_200_not_success`, `::test_unknown_refusal_not_failed`, `::test_query_wrong_id_refused`, `::test_unsigned_answer_refused` · `unit/adapters/test_notify.py::test_deep_nesting_is_invalid_not_500` |
| D9, D10 | `integration/test_refund_webhook.py::test_success`, `::test_failed_reverses`, `::test_forged_400`, `::test_replay_once`, `::test_success_after_reversal_case_only` · `integration/test_returns_api.py::test_get_return[pending\|done\|failed]`, `::test_other_users_return_404` |
| D11, rule 11 | `integration/test_db_roles.py::test_readonly_cannot_read_payment_bodies` · `integration/test_no_pii_in_logs.py::test_b09_flows_log_no_pii` |
| D12 | `integration/test_b09_db_guards.py::test_order_insert_must_be_pending`, `::test_paid_needs_evidence`, `::test_return_debit_needs_refund`, `::test_reversal_needs_failed_refund`, `::test_refund_forward_only`, `::test_refund_room_never_exceeded` |
| D15 | `concurrency/test_payments_concurrency.py::test_return_notify_bid_no_deadlock`, `::test_concurrent_returns_never_over_allocate` |
| D23 | `integration/test_returns_worker.py::test_reversal_at_ceiling_retried` |
| Invariants, properties | `integration/test_invariants.py` (one detection test per new kind) · `property/test_payments_props.py` (any interleaving: at most one credit, never refund and reversal, room never negative) |
| Contract, gates | `contract/test_b09_responses_match_contract.py` · route xfails become passes · `meta/test_write_routes_gated.py` lists both webhooks · `meta/test_write_routes_rate_limited.py` · `integration/test_migrations.py` round trip |

---

## 5. Effect on existing tests (measured)

I ran a throwaway 0006 (the return guards, the PENDING insert guard, the column grants) in a scratch copy over
`tests/integration`, `tests/meta` and the wallet and cancel concurrency tests: **863 passed, 23 failed**. The five
affected files pass on unmodified 68f0bba.

| File | Failed | Why | Change |
|---|---|---|---|
| `test_wallet.py` | 9 | return debits with a made-up ref | fixture creates the refund first |
| `test_money_guards.py` | 6 | same | same |
| `test_flags_in_db.py` | 5 | same (shared history helper) | same |
| `test_migrations.py` | 2 | schema list | add the new tables and columns |
| `test_db_roles.py` | 1 | table and grant list | add the tables; `payment_events` becomes a column-grant exception |

The "PAID needs evidence" guard wasn't in that run. It also touches `tests/_db.insert_paid_topup_order` and the raw
`status = 'PAID'` updates in `test_flags_in_db.py` and `test_money_guards.py`. No assertion gets weaker.

---

## 6. Risks

| Risk | Mitigation |
|---|---|
| **Everything is proven against our own mock.** Field names, signing, refund semantics and settlement are guesses. | `TOPUP_ENABLED` stays OFF and `real.py` keeps raising. The report will say "mock only". |
| Real refunds may not be idempotent on the request id; then even a retry can pay twice. | New question on Q4: idempotency, a refund query, final failure codes. A launch blocker. |
| Real `merch_order_id` may refuse hyphens; answers may be unsigned. | New questions on Q2 and Q3; both stay inside the adapter. |
| Redis down stops arq, so no reconciliation or refunds. | Non-critical by TDD §1.3: DB state waits and catches up. Alert in B12. |
| A slow telebirr backs up a run. | Bounded batch and concurrency, leases, per-call timeout, overlapping runs safe. |
| Wallet lock shared with the bid path. | Short transactions, no I/O inside, 2 s `lock_timeout`; the deadlock test includes bids. Bid perf test rerun. |
| Payment bodies can hold personal data and can't be deleted. | Never logged, column grants. Retention needs a legal answer before launch. |
| Timing guards fail when reviewers run alongside verify. | Run the reviewers and `make verify` one after the other. |

---

## 7. Outside B09

- **Bug on `main`, launch blocker, proposed as its own task (F15):**
  - `audit.write` refuses data that the phone redaction would change, and some ordinary UUIDs match that pattern.
  - Reproduced: with such a winning bid id, `close_due` raises on every attempt and the drop **stays LIVE for good**.
    With such an engine id, that engine can close nothing until restarted.
  - Estimated about 1 in 1.1 million bid ids and 1 in 360,000 engine ids.
- PRD §6 automatic return after 12 months untouched: no task owns it.
- Finance console: refund queue, case resolution, support-driven returns (PRD §8).
- Admin flag switching with two approvals (TDD §11.2) is still open.
- Retention of `payment_events`; an ingress IP allowlist for the webhooks (B12).

---

## 8. Order of work (after approval)

1. Branch `task/B09`; commit this plan, then the contract and CHANGELOG.
2. Migration 0006, guard tests, fixture edits.
3. `app/core`, tests first.
4. Adapter fixes and mock, tests first.
5. Top-ups and the payment webhook (criteria 1, 2).
6. Reconciliation and settlement (criterion 3).
7. Returns, refund worker, refund webhook (criteria 4, 5).
8. Wallet reads and labels; invariants; docs and ADR-015.
9. `make verify`; then the `ledger-money`, `concurrency-clock`, `security-privacy` and `contract-keeper` reviewers;
   fix; `make verify` again.
10. `report.md`. The repo has no git remote and `gh` isn't installed, so, as in B01–B08, the PR can't be opened: the
    branch is left ready with the title `B09: Top-up, notify webhook, reconciliation, return to telebirr`.

---

## 9. After approval: changes found while building

| # | Found by | Change |
|---|---|---|
| D27 | `test_queries_each_minute_for_15_min_then_every_4` | §3.3's "3 min ahead" landed on the 3rd or the 4th tick depending on jitter. The gap is 3.5 min, which always lands on the 4th. The worst wait stays ≤ 300 s (D1). |
| D28 | writing the refund path | A success reported **after** a failure also stops a reversal that is still waiting for room (D23): otherwise it would book later and pay twice. |
| D29 | writing the refund webhook | D16 extends to refunds: a stale refund notify only opens a case, so an old FAILED can't reverse a refund that a retry completed. |
| D30 | self-check after the first verify | A FAILED or EXPIRED order stopped being asked about, so a later payment with a lost notify waited for settlement (about a day) and broke criterion 3 for that case. Such orders are now checked until 24 h old. Repeated "still closed" answers aren't stored. |

---

## 10. After the reviews (approved 22 Nov 2026: option A for R1–R8 in `review.md`)

These supersede the decisions named; everything else in §0 stands.

| # | Supersedes | Now |
|---|---|---|
| R1 | D4, D5, D28, D29, and F10's "room comes back" for refused orders | Reverse only on a known final code, on the first attempt, while SENT, with no word of success from any source. "Processing" waits for the notify. REVIEW is sticky. |
| R2 | D2, D23 | Unfinished returns still occupy the cap. |
| R3 | D3's shape; B06's bid path | At most 20 top-ups per return, written set-based; a bid waits at most 50 ms for a wallet under the drop lock. |
| R4 | D1, D2 | Per-user order limits, fair claims, retry on the next tick, a 3-tick slow gap. |
| R5 | D6, D24, §3.1 step 2 | Retries re-run every check; orders expire at telebirr after 15 minutes; payments inside that are credited. |
| R6 | D18 | Deduplicated signed messages, budgets for unverified ones. |
| R7 | D21's minimum | The exact remainder under ETB 1 can be returned. |
| R8 | D19 | Finance resolution is a separate task and a launch blocker for `TOPUP_ENABLED`. |

### Calls made while implementing R1–R7 and X1–X15

Each is listed in the report. **Corrected after the second review:** D31 narrows R5-A and D36 touches R6, so both
go back to the user (`review-2.md` R9, R10).

| # | Question | What was done |
|---|---|---|
| D31 | R5 says a retry re-runs the checks; CLAUDE.md rule 5 says a replay returns the stored response. | Rule 5 wins for a **stored** 201: it replays word for word, also with the flag OFF. Every retry without a stored response runs the checks. The stored sheet was already handed out and dies at 15 minutes (Q2b). |
| D32 | 0006 was committed. | Not edited: migration 0007 supersedes parts of it. |
| D33 | Which codes may be stored (X13)? | An allowlist in core. Any other code becomes `UNKNOWN_CODE`, which is never final. |
| D34 | What is a refund that is reported paid before it was sent? | Never sent. It stays QUEUED with a case (and the overdue case at 24 h) until R8's command exists. |
| D35 | What happens to a SENT refund at 24 h? | REVIEW, so no retry races finance settling it by hand. One with a stored answer still to apply only gets the case. |
| D36 | May a genuine success on the wrong URL be lost to a spent budget? | No: its word and its case are written before the limit. Both are idempotent, so copies add no rows. |
| D37 | Evidence for orders PAID before 0007. | They have no reported state, and `payment_events` is append-only, so none is backfilled. Only dev databases can hold such rows: reseed them, or the nightly check reports `paid_without_evidence`. |
| D38 | How often does the unverified-body alert fire? | Once per 10 minutes per API process. |

## 11. The split (the user, 22 Nov 2026: "lets create all tasks and lets merge it")

B09 merges as partial, flag-OFF code. What the second review found becomes B09a–f (`docs/tasks/B09a` to `B09f`):
one decision per task asked at its plan, one reviewer pass each, and a time limit. `report.md` has the table.
