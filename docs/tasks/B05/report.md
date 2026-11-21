# B05 — Drops read API, admin create/publish, join with entry fee — report

**Branch:** `task/B05` (17 commits on top of `main` 04569e3) · **Status:** done; `make verify` green after the
four reviews.
**PR:** not opened: the repo has no git remote (same as B01–B04). Title when it is opened:
`B05: Drops read API, admin create/publish, join with entry fee`.

## What changed

- **Contract 0.2.0 → 0.3.0** (committed before the code; CHANGELOG has **Frontend** notes):
  - `ErrorCode.INVALID_STATE`
  - `Problem.reason` (the guardrail broken, only with `LADDER_INVALID`)
  - `DropStatus.DRAFT` (admin only)
  - `DropSummary.registrationOpensAt`
  - `Product.image`
  - an exact `AdminDropCreate`: ranges moved to the guardrails
  - optional bearer on `/drops` and `/drops/{id}`
  - join's 200 = `ALREADY_JOINED` only
  - every B05 status declared
  - `adminBearer` described
  - `no-store` widened
- **Migration `0003_drops_products_admin`** (0001/0002 untouched):
  - product display fields (`images`, `warranty`, `delivery_terms`, `reference_source`) with CHECKs on condition,
    images and specs;
  - ms-aligned drop times, and `registration_opens_at < start_at`;
  - `drops_terms_frozen`: once published, a drop's product, entry fee, ladder, phases and safety stop never
    change, and it never goes back to DRAFT;
  - `registrations_write_guard`:
    - the key and `registered_at` are immutable;
    - the entry-fee link is set once and points at *this user's* `ENTRY_FEE_DEBIT` for *this drop and amount*,
      at *the drop's* price;
    - a new row starts ACTIVE with no bids, and counters only grow;
    - a paid row becomes `REFUNDED` only after its refund, and `REFUNDED` is final;
  - append-only `admin_idempotency_keys`.
- **Invariant `entry_fee_wrong`**: an ACTIVE registration whose fee isn't the drop's.
- **`app/core/schedule.py`** (tests first; core stays at 100%):
  - `validate_phases`: 1–8 phases, the first at 0, increasing, reset ≥ 30 s, step-down, phases before the safety
    stop, safety stop ≤ 10800 s;
  - `validate_schedule`;
  - `registration_open`.
- **Modules:**
  - `drops`: public list/detail (keyset pages, buckets), share, `create_draft` with all guardrails, `publish`,
    the join locks, and an **unlocked pre-check** (`peek_registration`).
  - `registrations`: join/leave per TDD §5.5 (key lock → replay → pre-check → `FOR SHARE` → DB clock → window →
    flag → play gate → insert → `wallet.spend` → link → outbox `registered` → store); `GET /drops/{id}/me`;
    counts.
  - `admin`: create, list, publish, with role checks, admin-scoped idempotency (+ a per-key advisory lock) and
    audit last.
  - `auth`: admin token verification (separate key and audience, `typ: at+jwt`, `role` claim) and
    `OptionalUserDep`.
  - `users`: `handles_of` and `locale_of`, which read no PII.
- **Shared:**
  - `outbox.enqueue` (topics `drop.<id>` and `drops`);
  - idempotency `scope` + `lock_key`;
  - `ApiUuid` / `ApiDateTime` inputs, exactly as the contract formats them;
  - `DropIdPath`;
  - `ProblemError(retry_after=)`;
  - settings and guards for the admin key, the admin audience, the admin token lifetime and the share template.
- **Entrypoint:** `AdminPathGuard` (percent-encoded admin paths → 404); `no-store` by default, with
  `Vary: Authorization` on public drop reads.
- **Tools and docs:**
  - `make keys` now also makes the dev admin pair; `tools/admin_token.py` / `make admin-token ROLE=…`
    (dev/test only); the seed's products have images.
  - ADR-010 (admin tokens); `infra/README.md` "Admin ingress" (VPN/IP allowlist + TOTP at the proxy); module
    READMEs; decisions handed on in the B07/B08/B10 specs; CLAUDE.md commands.

## Acceptance criteria ↔ evidence

All of these run in `make verify` (Testcontainers Postgres 16; the API in-process via `httpx.ASGITransport`).

| # | Criterion | Evidence |
|---|---|---|
| 1 | Guardrail cases from `ladder_validation_cases.csv` give the same accept/reject via the admin API | `test_admin_drops_api.py::test_ladder_case_via_admin_api[*]`, **13/13 rows** read from the CSV (`::test_every_ladder_case_is_parametrized`):<br>• 4 `OK` → 201 DRAFT, with the ladder and `maxSpendSantim` as sent;<br>• 9 rejects → 422 `LADDER_INVALID` with `reason` = the CSV's code (`eleven_bids` → `LADDER_LENGTH` and `entry_too_high` → `ENTRY_OUT_OF_RANGE` included, D2);<br>• no drop, audit or key row written.<br>`::test_fee_not_whole_etb` → `NOT_WHOLE_ETB` (D3). |
| 2 | Balance ETB 6, fee ETB 10 → 409 `INSUFFICIENT_FUNDS`, `shortfallSantim=400`, nothing written | `test_join_api.py::test_join_insufficient_funds_shortfall_nothing_written`: problem+json, `shortfallSantim: 400`. Registrations, ledger, counters, idempotency keys, `registered` events and wallet `(600, v1)` are all unchanged. `::test_join_with_no_wallet_shortfall_is_the_fee`. |
| 3 | Same Idempotency-Key twice → one ledger entry; the second call returns the same body | `::test_join_same_key_twice_one_entry_same_body`: 201 and 201, equal bodies, one `ENTRY_FEE_DEBIT`, wallet `(4000, v2)`, counters +1000 day and month, one event.<br>`test_join_concurrency.py::test_same_key_concurrent_one_entry`: a holder's uncommitted row makes the first retry wait on the insert and the second on the key lock; both get 201 with the same body and one debit. `::test_same_key_retries_when_already_registered_both_replay` and `::test_same_key_leave_retries_both_204` force both retries onto the key lock: the same 200 / two 204s, never 422 (concurrency review M1).<br>`::test_low_balance_topup_then_same_key_charges_once` (A4b): 409 → top-up → same key → 201 → replay; charged once. |
| 4 | Join after `start_at` (or while the engine holds the start lock) → `JOIN_CLOSED` | `test_join_api.py::test_join_after_start_at_join_closed` (still SCHEDULED, DB clock past the start; nothing written), `::test_join_drop_not_scheduled_join_closed[LIVE\|PAUSED\|POSTPONED\|CANCELLED\|AWARDED]`, `::test_join_before_registration_opens_join_closed` (D4).<br>`test_join_concurrency.py`:<br>• `::test_join_waits_for_start_lock_then_join_closed`: the join is seen waiting in `pg_locks`; the engine sets LIVE and commits → `JOIN_CLOSED`, no row, balance untouched.<br>• `::test_start_lock_rolled_back_clock_still_decides`: the engine rolls back after `start_at` → `JOIN_CLOSED` from the DB clock read after the lock.<br>• `::test_join_between_check_and_insert_holds_off_the_start`: a join paused right after its time check holds the engine's `FOR UPDATE` off; the engine then sees its registration. It **fails without `FOR SHARE`** (checked with the concurrency reviewer's probe that removes the lock).<br>• `::test_joins_racing_start_never_register_after_it` (smoke): 50 joins 10 ms apart across the real `start_at`, with the engine starting at `start_at`. Some join, the rest get `JOIN_CLOSED`. Registrations = debits = the count the engine saw once it held the row, and every `registered_at` is before `start_at`. The engine got the row within 500 ms of `start_at`.<br>• `::test_late_joins_never_queue_on_the_drop_lock`: while the engine holds the row, 20 late joins all answer at once (see Deviations). |
| 5 | Leave with paid entry → `CANNOT_LEAVE_PAID`; free → 204 | `::test_leave_paid_cannot_leave_paid` (409, nothing changed) and `::test_leave_free_204` (row gone, events count `[1, 2, 1]`, joining again works). Also `::test_leave_same_key_replays_204`, `::test_leave_not_registered_204`, `::test_leave_after_start_join_closed` (D11). The 0001 delete trigger stays as the backstop. |
| 6 | Entry fee counts toward the daily limit (`limits_cases.csv: entry_counts`) | `::test_entry_counts_row_via_join`: the row read from the CSV (30000 / 29500 / fee 1000) → 409 `LIMIT_REACHED_DAILY`, nothing written. `::test_join_charges_day_and_month_counters`: `D:` and `M:` +1000, and `/me` `todaySpentSantim` shows it. `::test_join_monthly_limit_reached`. |

**Spec scope beyond the criteria**

- **Flag.**
  - `::test_paid_join_flag_off_nothing_written` → `FLAG_OFF`.
  - `::test_free_join_with_all_flags_off_ok`.
  - `::test_flag_off_between_check_and_debit_db_refuses`: the app check is stubbed ON while the DB flag is OFF;
    the ADR-009 trigger refuses → 409 `FLAG_OFF`, nothing written.
- **Play gate.**
  - `::test_join_excluded_checked_before_break`.
  - `::test_join_on_break_has_break_until`: the same `breakUntil` as `/me` (closes B04 criterion 4 for join).
  - `::test_on_break_user_can_still_leave`.
- **No `user_limits` lock** (B04 decision 4). `test_join_concurrency.py::test_join_not_blocked_by_user_limits_lock`:
  the join commits while another transaction holds `user_limits FOR UPDATE`.
- **`ConsentedUserDep`.** `tests/meta/test_write_routes_gated.py` (6): B05 writes are consent-gated; every
  `/v1/admin` route checks the admin token and a role; an admin dependency exists only under `/v1/admin`; the
  only anonymous writes are `/auth/*`. Also `test_join_api.py::test_join_and_leave_before_consent_403`.
- **Problem extras.** `shortfallSantim` and `breakUntil` are checked in the criteria tests and validated against
  the contract.
- **Read API:** `test_drops_api.py` (30).
  - Buckets, with DRAFT never listed; ordering; 25 drops → pages 20 + 5.
  - A bad cursor (including one whose time overflows), or one from another status → 422.
  - Detail fields: `maxSpendSantim` 16800 = ETB 168; no product cost.
  - A product with no image is hidden; `isRegistered` only with a token; any Authorization header that isn't
    a valid bearer (`Basic`, empty, stale) → 401.
  - My state before and after join, after bids and at 10 bids.
  - Share in am / en / om→en.
  - Cache headers (D12): `no-store` everywhere except anonymous public reads, which send `Vary: Authorization`.
- **Admin:**
  - `test_admin_drops_api.py` (62):
    - create, replay, keys per admin;
    - 7 phase rules with exact `loc`/`type`, schedule rules, far-off times → 422 (not 500), product checks, 11
      exact-body cases;
    - publish: audit + outbox `drop.published` + listed; twice → 409, replay → 200; after start → 409; image
      lost → 409;
    - 7 bad reasons (phone spellings, Arabic-Indic digits, an email) → 422 and never echoed, while an ordinary
      reason with a date passes; B07 actions → 422;
    - list rows: fees 3000, `fundingRatio` 0.0009, DRAFT included, no ratio for cost 0.
  - `test_admin_auth.py` (26):
    - 10 kinds of bad token (an ID token with `typ: JWT` included) → 401 on each route;
    - the 15-cell role matrix;
    - 5 encoded or odd admin paths → 404;
    - an admin token is never a user token; no admin key → 401; the admin key must differ from the user key.
  - `tests/unit/test_admin_tokens.py` (31) and `tests/unit/test_admin_row.py` (8: half-up rounding).
- **Concurrency** (`test_join_concurrency.py`, 12), beyond the above:
  - 10 keys from one user → one 201 + nine 200, one debit, counters 2000.
  - 100 users join one paid drop → 100 × 201, 100 debits, 200 counter rows of 1000 each, REST count 100,
    invariants clean.
  - 5 admin creates with one key, forced onto the key lock → one drop.
- **Contract beyond paths:** `tests/contract/test_b05_responses_match_contract.py` (3).
  - 45 (operation, status) pairs are exercised, plus 11 named error codes: every status the B05 operations
    declare except the command route's 202, which is B07's approval flow.
  - Each body is checked for: the declared schema, ms UTC times, http(s) URIs, `application/problem+json`, a
    `code` among those the status lists, and `reason` exactly with `LADDER_INVALID`.
  - The admin create and action request schemas accept and refuse the same bodies as the code (17 + 8 bodies).
- **DB guards:** `test_b05_db_guards.py` (29), including the price freeze, the drop-price link and refund before
  REFUNDED. Invariants: `test_invariants.py` (25) with `entry_fee_wrong`.
- **Migrations:** `test_migrations.py`: up/down from empty, the round trip, the column set.
- **No PII:** `test_no_pii_in_logs.py::test_b05_flows_log_no_pii`. Join, share, admin flows, a refused admin token
  and a phone number in a publish reason, at DEBUG: no MSISDN spelling, name, token or that number in the output.

**Full gates**

- `make verify`: exit 0, 3 min 44 s, after the review fixes.
  - ruff clean; mypy strict "no issues found in 211 source files".
  - **1384 passed, 20 xfailed.** The xfails are contract routes for later tasks: 29 before, and the 9 B05
    operations now pass.
  - `app/core` coverage **100.00%** (527 statements, 202 branches).
  - Contract drift OK; import-linter 6 kept, 0 broken; bandit clean (no `nosec`); pip-audit "No known
    vulnerabilities found".
- `make check`: 9.0 s wall (822 passed, 7.0 s of pytest); B04 was 9.1 s.
- `make golden`: no diff; `git diff main -- contracts/golden` is empty.
- **Not run:** the docker-compose stack (`make dev`) and a real admin identity proxy.

## Reviews

All four reviewers ran. None found anything HIGH. Everything below is fixed and tested unless it says
"recorded".

| Reviewer | Finding | Fix |
|---|---|---|
| security M1 | Admin paths reach the router when percent-encoded (`/v1/%61dmin/drops`), so an ingress matching the raw path could be bypassed | `AdminPathGuard`: an admin path must arrive spelled plainly, else 404 (5 cases tested). `infra/README.md` and ADR-010 now require an allowlist on the normalised path. B12 checks the ingress and decides on a separate listener |
| security M2 | No rate limit on join/leave: a leave/join loop on a free drop amplifies WS events | Recorded: in B06's limiter scope as a **launch blocker** (B06 and B12 specs) |
| security L1 | An IdP ID token with the right key and audience would pass | `typ` must be `at+jwt` (`ADMIN_JWT_TYP`); tests for `JWT` / missing |
| security L2 | A huge cursor time or a far-offset `startAt` → `OverflowError` → 500 (and Sentry noise) | Cursor time bounded, `OverflowError` caught; `ApiDateTime` must be 2000–2099 UTC; tests |
| security L3 | The `reason` check missed `0911  234567`, `0911/234/567`, other digit scripts, emails | Any run of 7+ digits with light separators, or an `@`, → 422; 7 variants tested, a date still passes |
| security L4 | `Authorization: Basic …` or an empty `Bearer` was treated as anonymous on public reads | Any Authorization header must be a valid bearer, else 401 (5 header cases) |
| security L5 | `no-store` matched on the path, so it failed open behind a prefix | `no-store` is the default; only anonymous public drop reads and `/healthz` are exempt; `Vary: Authorization` |
| security L6 | The meta test walked only `APIRoute`s under /v1 | It now walks every HTTP and WS route: an admin dependency only under `/v1/admin/`, and nothing admin-looking without one |
| security L7 | `ADMIN_TOKEN_MAX_TTL_S` allowed 12 h; admin audit rows have no IP | Capped at 3600 in staging/production (tested). IP recorded: needs B12's trusted-proxy settings |
| money M1 | Nothing tied a registration's fee to the drop's price; `drops` prices could be edited after people paid | Guard: the link must be at the drop's price. `drops_terms_frozen` after publish. Invariant `entry_fee_wrong`. Tests |
| money M2 | `feesCollectedSantim` is gross of dispute refunds | Recorded: in the contract description and the B11 spec (net from the ledger once disputes can refund). Nothing books such refunds yet |
| money L3 | ACTIVE→REFUNDED without the refund; INSERTs with non-default status/counters | Guard: REFUNDED only after the `ENTRY_FEE_REFUND`; INSERT starts ACTIVE with no bids; tests |
| money L4 | The guard was stricter than plan §2.2, and that wasn't documented | Listed below under Deviations, and in the B06/B07 specs |
| money L5 | `fundingRatio` was floored; the plan said rounded | Half-up in integers; a unit test on 1.09995 → 1.1 |
| money L6 / L7 | Concurrency tests didn't check counters; the link amount mismatch had no test | Counter and debit assertions; amount and drop-price mismatch tests |
| concurrency M1 | A same-key retry of join/leave could get 422 instead of the stored response (reproduced) | `lock_key` first in join and leave; forced tests for both |
| concurrency M2 | The 50-join start race couldn't catch a missing `FOR SHARE` | A new deterministic test pauses a join between check and insert (fails without the lock). The stream test also checks what the engine saw |
| concurrency L3 | `FOR SHARE` can keep a waiting `FOR UPDATE` waiting while registration is open; a join can hold it 2 s on a wallet wait | Recorded in the B07 spec: longer `lock_timeout` for start/cancel/postpone, and retry on 55P03 |
| concurrency L4 / L5 | A 400 ms margin could flake; admin same-key concurrency wasn't forced | 1 s margin; forced onto the key lock (`pg_locks` now counts advisory waits) |
| contract M1 | `registered` events all carry `seq` 0, but clients dedupe on `seq` | WS schema: don't dedupe `registered` on `seq`; take the latest count; counts may lag; the snapshot is exact |
| contract M2 | 401/403 on `/drops` for the mini-app weren't marked breaking | CHANGELOG has a "Breaking for the mini-app" section with Frontend notes |
| contract L3–L5 | `DRAFT` / `INVALID_STATE` labelled additive; no-image publish 409 undocumented; `NOT_WHOLE_ETB` order | Relabelled breaking; the 409 description names the product image; the contract says `NOT_WHOLE_ETB` is checked first |
| contract L6 | An empty `image` could be emitted | Create/publish lock the product `FOR SHARE`; the builders refuse an imageless product instead of sending `""` |
| contract L7 / L8 | The contract test skipped URI formats, listed codes, `reason`, the content type, some statuses; the `registered` payload wasn't checked against the WS schema | All added (45 status pairs + 11 named codes; only the B07 202 is left); the WS payload is validated with `serverTime` added |
| contract L9 | Roles, `approvalId`/`cursor` limits and the `fundingRatio` omission missing from the CHANGELOG | Added |

## Deviations from the plan

- **Stricter DB guards than plan §2.2** (money review L4).
  - The plan's registration guard left `bids_used`, `spent_santim` and `status` writable.
  - The final one also refuses: a non-default INSERT; counters going down; REFUNDED without the entry refund;
    leaving REFUNDED.
  - It also adds `drops_terms_frozen` (published terms can't change) and the `entry_fee_wrong` invariant.
  - These bind B06 and B07; both specs say so.
- **Join and leave take an Idempotency-Key advisory lock first** (concurrency review M1). It is the first lock,
  ahead of the drop lock; only requests with the same user and key share it.
- **The contract changed again after the reviews**, within 0.3.0, which isn't released:
  - the WS `registered` rule;
  - the mini-app breaking items;
  - `typ: at+jwt`;
  - the reason rules;
  - the 2000–2099 time bound;
  - `no-store` by default with `Vary`;
  - the 404 for encoded admin paths.

- **An unlocked pre-check before the join's `FOR SHARE`** (and before leave's).
  - The plan followed TDD §5.5 exactly: lock, then check.
  - The first version of the start-race test showed a continuous stream of joins holding `FOR SHARE` keeping the
    engine's `FOR UPDATE` waiting until the stream ended. At `start_at` such a stream is mostly late attempts,
    which only lock the row to be told `JOIN_CLOSED`.
  - Now: a read without a lock, with the DB clock in the same statement, rejects a closed window at once. This
    is final, because a closed window never reopens: time only moves forward, and D14 means no drop goes back
    to SCHEDULED. Acceptance still needs the lock and the post-lock clock.
  - Evidence: `test_late_joins_never_queue_on_the_drop_lock` passes with it and **times out without it** (checked
    with a throwaway copy that disabled the pre-check).
  - In a 1 ms-spaced burst on this laptop the engine's lock wait was 4–10 ms without and 2–3 ms with it. The
    in-process client can't produce a production-size burst; the point is that late joins take no lock.
- **`registered_at` = the decision time** (the DB clock read after the lock), not the INSERT's default
  `clock_timestamp()`. A join decided just before `start_at` could otherwise show a `registered_at` a few ms after
  it; the engine still waited for it, but the record looked late. Now `registered_at < start_at` holds for every
  row.
- **`ProblemError(retry_after=)`** was added for the one 503 in join: the existing row disappeared between
  `ON CONFLICT` and the re-read. Contract convention: 503 + `Retry-After`.
- **`ApiUuid` / `ApiDateTime`** (shared): strict inputs refuse JSON strings for UUID and datetime fields, and
  lax mode accepts more than the contract. Not in the plan's file list.
- **`users.handles_of` / `locale_of`** instead of `get_profile`: `get_profile` reads the MSISDN and name, which
  share and list don't need.
- **Test-found expectation fixed:** `registeredCount` in `registered` events lags under concurrency (100
  parallel joins: the highest count in any event was 90–98). This is plan risk 1. The test asserts the exact REST
  count and that event counts are in range; B08's spec now says to prefer the snapshot.

## Follow-ups

- **Reviews recorded, not fixed here:** the join/leave rate limit (B06, launch blocker), net-of-refund fees
  (B11), lock timeouts and retries for start/cancel/postpone (B07), the client IP in admin audit rows and a
  separate admin listener (B12).

- **B06:** rate limits for join and leave on the shared limiter (decision 2's list).
- **B07** (written into its spec):
  - Reschedule creates a new drop (D14).
  - `INVALID_STATE` for pause/resume/cancel; those actions answer 422 until then.
  - The start takes `FOR UPDATE` while late joins take no lock.
  - Decide the funding gate for a publish less than 30 min before the start.
- **B08** (in its spec): add `serverTime` to `registered` events; prefer snapshot counts or recount when
  coalescing.
- **B10** (in its spec): only swap `SHARE_URL_TEMPLATE` once telebirr Q8 is answered; new-drop alerts from the
  `drops` topic.
- **A1:** product CRUD (images, specs, warranty) and the break-even display. Don't allow clearing the images of a
  product with published drops: public reads hide such drops. Golden rows for the phase rules if
  the admin console validates forms itself (D6).
- **Ops / B12:**
  - Run the admin identity proxy and route `/v1/admin/*` only on the admin ingress (ADR-010, `infra/README.md`).
  - Accept a list of admin keys for rotation.
  - An admin deny list or an `admins` table, if a 1-hour token lifetime after removal is too long.
- **Copy:** the Amharic share text, and Afaan Oromo, in the M6 copy review.
