# B05 — Drops read API, admin create/publish, join with entry fee — plan

**Branch:** `task/B05` (from `main` 04569e3) · **Status:** approved 21 Nov 2026 with the recommended option for every decision (D1–D16).
**Sources:** `spec.md`; TDD §3.2, §3.3, §3.4, §4 + §4.1 (`drops`, `products`, `registrations`), §5.5, §6.2 (`registered`),
§7.1, §7.3, §8.2, §11.2; PRD §1.1, §4.2, §4.3, §8, §9; ADR-003, ADR-009; B02 plan C4/C7/D6, B03 report (decision 2,
products/admin follow-ups), B04 report (decisions 2 and 4, follow-ups); `contracts/openapi.yaml` 0.2.0;
`contracts/golden/ladder_validation_cases.csv`, `limits_cases.csv`.
**No golden CSV changes.** No change to `ws-events.schema.json` (the `registered` event already exists).

## 1. Acceptance criteria → tests

DB and API tests are `@pytest.mark.slow` (Testcontainers Postgres 16) and run in `make verify`. API tests drive the
real app through `httpx.ASGITransport` (the `api` fixture). Balances come from `TEST_CREDIT` (allowed in the test
env). "Nothing written" means: no new rows in `registrations`, `ledger_entries`, `spend_counters`, `outbox`,
`idempotency_keys`, and the wallet's balance and version are unchanged.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Guardrail cases from `ladder_validation_cases.csv` produce the same accept/reject via the admin API | `tests/integration/test_admin_drops_api.py::test_ladder_case_via_admin_api[<case>]`: one test per CSV row (13, read at collection time), ETB × 100, valid phases and times. `OK` → 201, status `DRAFT`, the ladder stored as sent. Every other row → 422 `LADDER_INVALID` with `reason` = the CSV's `expected`, and nothing written (no drop, no audit row, no idempotency row). `::test_every_ladder_case_is_parametrized` (row count = CSV row count). `::test_fee_not_whole_etb` (250 santim → `reason: NOT_WHOLE_ETB`, see D3). |
| 2 | Balance ETB 6, fee ETB 10 → 409 `INSUFFICIENT_FUNDS`, `shortfallSantim=400`; nothing written | `tests/integration/test_join_api.py::test_join_insufficient_funds_shortfall_nothing_written` |
| 3 | Same Idempotency-Key twice → one ledger entry, second call returns the same body | `test_join_api.py::test_join_same_key_twice_one_entry_same_body` (both 201, equal bodies, one `ENTRY_FEE_DEBIT`, balance down once, one outbox event). `tests/concurrency/test_join_concurrency.py::test_same_key_concurrent_one_entry` (the two requests are forced to overlap on the registration insert; both 201 with the same body). `test_join_api.py::test_low_balance_topup_then_same_key_charges_once` (TDD §5.5 A4b: 409 → credit → same key → 201 → same key again → 201 replay; one debit). |
| 4 | Join after `start_at` (or while the engine holds the start lock) → `JOIN_CLOSED` | `test_join_api.py::test_join_after_start_at_join_closed` (status still `SCHEDULED`, DB clock past `start_at`) and `::test_join_live_drop_join_closed`. `test_join_concurrency.py::test_join_waits_for_start_lock_then_join_closed`: an "engine" connection holds `FOR UPDATE`; the join is seen waiting in `pg_locks`; the engine sets `LIVE` and commits → `JOIN_CLOSED`, nothing written. `::test_start_lock_rolled_back_clock_still_decides`: the engine rolls back after `start_at` → still `JOIN_CLOSED` (DB clock read after the lock). `::test_joins_racing_start_never_register_after_it`: 50 joins against one start transaction; every registration has `registered_at < started_at`, every other join is `JOIN_CLOSED`. |
| 5 | Leave with paid entry → `CANNOT_LEAVE_PAID`; leave with free entry → 204 | `test_join_api.py::test_leave_paid_cannot_leave_paid` (409; registration and ledger untouched) and `::test_leave_free_204` (row gone, `registered` event with the lower count, joining again works). Also `::test_leave_after_start_join_closed`, `::test_leave_not_registered_204`, `::test_leave_same_key_replays_204`. |
| 6 | Entry fee counts toward the daily limit (`limits_cases.csv: entry_counts`) | `test_join_api.py::test_entry_counts_row_via_join`: the `entry_counts` row read from the CSV (limit 30000, today 29500, fee 1000) → 409 `LIMIT_REACHED_DAILY`, nothing written. `::test_join_charges_day_and_month_counters` (+1000 on `D:` and `M:`; `/me` `todaySpentSantim` shows it). `::test_join_monthly_limit_reached` (the `monthly_hits_first` shape). |

**Spec scope beyond the six criteria**

| Scope item | Test(s) |
|---|---|
| Flag: fee > 0 and `PAID_BIDDING_ENABLED` OFF → `FLAG_OFF` | `test_join_api.py::test_paid_join_flag_off_nothing_written`, `::test_free_join_with_all_flags_off_ok`, `::test_flag_off_between_check_and_debit_db_refuses` (flag switched OFF after the app check; the ADR-009 trigger refuses → 409 `FLAG_OFF`, nothing written) |
| Play gate: `EXCLUDED` first, then `ON_BREAK` + `breakUntil` | `::test_join_excluded_checked_before_break`, `::test_join_on_break_has_break_until` (closes B04 criterion 4 for join) |
| Join takes no lock on `user_limits` (B04 decision 4) | `test_join_concurrency.py::test_join_not_blocked_by_user_limits_lock` (another tx holds `user_limits FOR UPDATE`; the join still commits) |
| `ConsentedUserDep` on new writes | `tests/meta/test_write_routes_gated.py` (updated, §2.8) and `test_join_api.py::test_join_and_leave_before_consent_403` |
| Outbox `registered` | `test_join_api.py::test_join_writes_registered_event` (topic `drop.<id>`, payload validates against the WS `registered` schema once the gateway adds `serverTime`) |
| Idempotent `ALREADY_JOINED` | `::test_join_again_new_key_200_existing`, `test_join_concurrency.py::test_many_keys_one_user_one_registration` (10 keys at once → one 201, nine 200, one debit) |
| Many users join at once | `test_join_concurrency.py::test_many_users_join_paid_drop` (100 users → 100 debits, counters and balances exact, invariants clean) |
| Read API | `tests/integration/test_drops_api.py`: `::test_list_buckets` (live/upcoming/results; `DRAFT` never listed), `::test_list_pagination_cursor`, `::test_list_bad_cursor_422`, `::test_detail_fields` (ladder, phases, `maxSpendSantim`, `registrationOpensAt`, `registrationClosesAt`, product), `::test_draft_and_unknown_404`, `::test_is_registered_only_with_token`, `::test_bad_token_401_on_public_reads`, `::test_my_drop_state` (before/after join, `nextFeeSantim` from the ladder), `::test_share_url_and_locale_text` (am / en / om→en) |
| Admin create / list / publish | `test_admin_drops_api.py`: `::test_create_draft_201_and_audited`, `::test_create_same_key_replays`, `::test_create_phase_rules_422[<rule>]`, `::test_create_schedule_rules_422`, `::test_create_unknown_product_or_no_image_422`, `::test_publish_schedules_audits_and_enqueues`, `::test_publish_twice_409_invalid_state`, `::test_publish_after_start_409`, `::test_publish_reason_with_phone_number_422`, `::test_admin_list_rows` (counts, fees collected, funding ratio) |
| Admin auth (separate audience + role claim) | `tests/integration/test_admin_auth.py`: no token / user token / expired / wrong key / wrong issuer / lifetime over the max → 401; wrong role → 403; `::test_role_matrix`. `tests/unit/test_admin_tokens.py` for the verifier itself. |
| Contract beyond path drift | `tests/contract/test_b05_responses_match_contract.py`: every B05 response in these flows (successes, replays, 401/403/404/409/422) validates against the declared schema, with ms UTC times; request schemas and code accept and refuse the same bodies |
| Migration 0003 | `tests/integration/test_migrations.py` (up/down from empty), `tests/integration/test_b05_db_guards.py` (registration rewrite guard, product CHECKs, `admin_idempotency_keys` append-only, drop time CHECKs) |
| No PII in logs (rule 11) | `tests/integration/test_no_pii_in_logs.py::test_b05_flows_log_no_pii` (join, leave, share, `/drops/{id}/me`, admin create/publish at DEBUG) |
| Invariants after money moves | `test_join_api.py::test_invariants_clean_after_joins_and_leaves` (`invariants.check_all` → `[]`) |

## 2. Files

### 2.1 Contract first (`contracts/openapi.yaml` 0.2.0 → **0.3.0**, CHANGELOG entry with **Frontend** notes)

Committed before any code. Minor bump: some admin error codes change and enums gain values.

- `ErrorCode` + `INVALID_STATE` (409, admin lifecycle commands on a drop in the wrong status; B07 reuses it for
  pause/resume/cancel). D10.
- `Problem.reason`: enum `LADDER_LENGTH | FEE_NOT_POSITIVE | FEE_ABOVE_50 | NOT_NON_DECREASING | STEP_ABOVE_1_7X |
  ENTRY_OUT_OF_RANGE | TOTAL_ABOVE_200 | NOT_WHOLE_ETB`, only for `LADDER_INVALID`. D2, D3.
- `DropStatus` + `DRAFT` (sent only on `/admin/*`). D1.
- `DropSummary.registrationOpensAt` (required). D4.
- `Product.image` (required, = `images[0]`). It makes `DropDetail`'s `allOf` (which requires `product.image` from
  `DropSummary`) satisfiable. D5.
- `AdminDropCreate`: exact (`additionalProperties: false`, `Phase` too). The ladder and entry ranges move out of the
  schema into the guardrails (→ `LADDER_INVALID` + `reason`); types stay. Phase and schedule rules are listed in
  the description (→ 422 `VALIDATION` with `errors[]`). D2, D6.
- `/drops` and `/drops/{dropId}`: `security: [{}, {bearer: []}]`. `isRegistered` only with a valid token; a token
  that is sent but invalid → 401. 422 for a bad `status`/`cursor`/uuid. D9.
- `POST /drops/{id}/registrations`: 200 = `ALREADY_JOINED` with a **different** key (body = the existing
  registration, `balanceAfterSantim` = current balance). A replay of the same key returns the stored response with
  its original status (201), as the global convention says. Add 401, 403 (`CONSENT_REQUIRED | FORBIDDEN`), 404,
  422; 409 also covers `JOIN_CLOSED` before registration opens. D7, D4.
- `DELETE …/registrations`: 409 `JOIN_CLOSED | CANNOT_LEAVE_PAID`; 204 also when not registered. Add 401/403/404/422.
  D11.
- `/drops/{id}/me`, `/drops/{id}/share`: 401, 403, 404.
- `/admin/*`: `adminBearer` described (ES256 JWT from the admin identity proxy, audience `drop-admin`, `role`
  claim, 401/403 meaning). `POST /admin/drops` 401/403/422 (`VALIDATION | LADDER_INVALID`). `GET /admin/drops`
  401/403. `POST /admin/drops/{id}/{action}`: B05 implements `publish` only (others 422 until B07); 200 returns
  `AdminDropRow`; body exact, `reason` 5–500 characters and no phone numbers; 401/403/404/409 `INVALID_STATE`/422.
- Conventions: `Cache-Control: no-store` also on `/drops/{id}/me`, `/drops/{id}/share`, `/admin/*` and any
  `/drops*` response to a request with a token (it holds `isRegistered`). D12.

### 2.2 Migration `0003_drops_products_admin` (0001 and 0002 untouched)

- `products`: `images text[] NOT NULL DEFAULT '{}'` (no NULL elements, at most 10), `warranty text`,
  `delivery_terms text`, `reference_source text`; `CHECK (condition IN ('NEW','USED','REFURBISHED'))`;
  `CHECK` that `specs` is a flat object of strings (`jsonb_path_exists`). Seed rows already comply.
- `drops`: `start_at` and `registration_opens_at` ms-aligned; `registration_opens_at < start_at`.
- `registrations`: `guard_registration_update()` BEFORE UPDATE. `drop_id`, `user_id`, `registered_at` never change;
  `entry_fee_santim` / `entry_ledger_entry_id` go from 0/NULL to a value once and are never rewritten or cleared.
  `bids_used`, `spent_santim` (B06) and `status` (B07) stay writable.
- `admin_idempotency_keys (admin_id uuid, key, request_hash, response_json, status_code, created_at,
  PK (admin_id, key))`: append-only (same `forbid_mutation` and no-TRUNCATE triggers), `SELECT, INSERT` to
  `drop_app`, `SELECT` to `drop_readonly`. D8.
- Same rules as 0002: pinned `search_path`, `REVOKE EXECUTE … FROM PUBLIC`, statements one by one, a full
  downgrade. `tests/_db.py::DATA_TABLES` gains the new table.

### 2.3 `app/core` (tests first, stays at 100% coverage)

- New `app/core/schedule.py`:
  - `validate_phases(phases, max_duration_s) -> PhaseCheck`: `OK | PHASES_LENGTH | FIRST_PHASE_NOT_AT_0 |
    PHASES_NOT_INCREASING | RESET_BELOW_30S | RESET_INCREASES | PHASE_AFTER_SAFETY_STOP | MAX_DURATION_OUT_OF_RANGE`.
    Constants `MIN_RESET_S = 30`, `MAX_PHASES = 8`, `MAX_DURATION_S = 10800`. D6.
  - `validate_schedule(registration_opens_at, start_at, now) -> ScheduleCheck`: `OK | START_NOT_IN_FUTURE |
    REGISTRATION_NOT_BEFORE_START`.
- Tests: `tests/unit/core/test_schedule.py`; `tests/property/test_schedule_props.py` (a phase list that passes also
  passes `require_phases`, `phase_at` never returns a longer reset later in the drop, and `start_deadline` stays
  within the safety stop).
- `validate_ladder_santim` unchanged: its `ValueError` (not whole ETB) becomes `reason: NOT_WHOLE_ETB` in the admin
  path.

### 2.4 `app/shared`

- `outbox.py` (new): `enqueue(conn, topic, payload)`, inside the caller's transaction; payload is JSON without
  floats. The relay is B07's `modules/outbox`.
- `idempotency.py`: a `scope` argument (`"user"` default → `idempotency_keys`; `"admin"` →
  `admin_idempotency_keys`). Two fixed statement pairs, no SQL built from strings (bandit B608). B04 callers
  unchanged.
- `config.py`: `admin_jwt_public_key_path`, `admin_jwt_issuer` (`drop-admin-idp`), `admin_jwt_audience`
  (`drop-admin`), `admin_token_max_ttl_s` (3600), `share_url_template`
  (`http://localhost:3000/drop?id={drop_id}`). Staging and production: the admin key is required, not under
  `tools/keys/`, and not the user-token key; the share template must be https and set explicitly.

### 2.5 Modules

Imports only through `interface.py`. No import cycle: `drops.service` never imports `registrations`; the drops
**router** composes counts from `registrations.interface`.

- `modules/auth`: new `admin.py`. `verify_admin_token` (ES256 only, pinned `kid` of the admin key, `iss`, strict
  `aud`, `exp`/`iat`/`jti`/`sub` required, lifetime ≤ `admin_token_max_ttl_s`, `role` ∈ `AdminRole`),
  `AdminPrincipal`, `admin_principal` dependency, `require_admin_roles(*roles)`. Exported from `interface.py`.
  README.
- `modules/drops` (owns `drops`, `products`): `repo.py`, `service.py`, `schemas.py`, `router.py` (`GET /drops`,
  `GET /drops/{id}`, `GET /drops/{id}/share`), `interface.py`:
  - `lock_for_registration(conn, drop_id) -> DropForJoin | None` (`FOR SHARE`)
  - `get_for_member(conn, drop_id)` (ladder, leader, status)
  - `create_draft(conn, spec, now)`, `publish(conn, drop_id, now)` (`FOR UPDATE`)
  - `admin_rows(conn)`.
- `modules/registrations` (owns `registrations`): `repo.py`, `service.py` (`join`, `leave`, `my_state`, `counts`,
  `registered_among`, `stats_for_admin`), `schemas.py`, `router.py` (`POST`/`DELETE /drops/{id}/registrations`,
  `GET /drops/{id}/me`), `interface.py`. Uses `drops`, `wallet` (`spend`, `get_balance`), `limits`
  (`assert_can_play`) and `flags` (`is_enabled`) interfaces.
- `modules/admin`: `router.py` (`POST`/`GET /admin/drops`, `POST /admin/drops/{id}/{action}`), `schemas.py`
  (`AdminDropCreateIn`, `AdminActionIn`, `AdminDropRowOut`). Uses `auth`, `drops`, `registrations` and `audit`
  interfaces plus admin-scoped idempotency. README with the role matrix.
- `modules/users`: `interface.handles_of(conn, user_ids)` and `locale_of(conn, user_id)`.
- `app/entrypoints/api.py`: `AppResources.admin_keys`, mount the three routers, `version="0.3.0"`, `NoStoreMiddleware`
  rules from D12.

### 2.6 Tools and dev

- `tools/dev_keys.py`: one more ES256 pair, `admin_dev_es256.pem/.pub`.
- `tools/admin_token.py` + `make admin-token ROLE=OPS`: mints a dev admin token. It refuses unless `DROP_ENV` is
  dev/test and the key is under `tools/keys/`.
- `tools/seed.py`: product images, warranty and delivery terms; seed drops stay valid under 0003.
- `.env.example`: `ADMIN_JWT_PUBLIC_KEY_PATH`, `SHARE_URL_TEMPLATE`.

### 2.7 Docs

- `docs/decisions/ADR-010-admin-tokens.md`: the API only **verifies** admin tokens. The admin identity proxy issues
  them, after VPN/IP allowlist and TOTP 2FA, with its own key. Separate audience, `role` claim. D13.
- `infra/README.md` "Admin ingress": `/v1/admin/*` only on the admin ingress (the public LB returns 404), IP
  allowlist/VPN, 2FA at the proxy, key rotation.
- READMEs for drops, registrations, admin, auth; `docs/tasks/B07/spec.md` gets the postponement decision (D14);
  `report.md`.

### 2.8 Tests changed

- `tests/meta/test_write_routes_gated.py`: every `/v1/admin/*` write needs `admin_principal` plus a role check;
  every other session write still needs `consented_user`. The "anonymous writes" set is unchanged (admin writes
  aren't anonymous).
- `tests/_api.py`: admin key fixture, `admin_headers(role)`, `create_drop(...)`/`publish(...)` helpers, a
  product factory.
- Contract route xfails: the 8 B05 operations turn into passes.

## 3. Behaviour details (so you can veto)

**Join (`POST /drops/{id}/registrations`), TDD §5.5 order.** Inside one `tx()`:

1. `replay(user, key, hash("POST", "/drops/<id>/registrations"))`. The hash uses the **concrete** drop id, so
   one key on two drops is "a different request" (422), never a replay of the other drop.
2. `SELECT … FROM drops WHERE id = :d FOR SHARE`. Missing or `DRAFT` → 404.
3. `now = db_now()` **after** the lock.
4. `status = 'SCHEDULED' AND registration_opens_at <= now < start_at`, else 409 `JOIN_CLOSED`.
5. `entry_fee_santim > 0` and `PAID_BIDDING_ENABLED` OFF → 409 `FLAG_OFF`.
6. `limits.assert_can_play`: `EXCLUDED`, then `ON_BREAK` + `breakUntil`. No lock on `user_limits`.
7. `INSERT INTO registrations (drop_id, user_id) … ON CONFLICT DO NOTHING RETURNING …`. On a conflict:
   - replay again (a concurrent retry with the same key has committed by now) → return that stored response;
   - else a `REFUNDED` row → `JOIN_CLOSED` (D14);
   - else 200 with the existing registration, stored under this key.
8. Fee > 0: `wallet.spend(ENTRY_FEE_DEBIT, REGISTRATION, drop_id, key "entry:<drop_id>", now)`. This locks the
   wallet, then the counters (lock order drop → registration → wallet → spend_counters). Short → 409
   `INSUFFICIENT_FUNDS` + `shortfallSantim`; over a limit → `LIMIT_REACHED_*`. Then
   `UPDATE registrations SET entry_fee_santim, entry_ledger_entry_id`.
9. `registeredCount` = `count(*)` of ACTIVE registrations, then `outbox.enqueue("drop.<id>", {type: "registered",
   dropId, seq: last_seq, registeredCount})`. The gateway (B08) adds `serverTime`.
10. Store 201 `JoinResult`; commit.

Any rejection propagates out of `tx()`, so the registration insert rolls back with it. No network calls, no audit
row (the global audit lock would serialise joins; the ledger and the registration are the record).

**Leave (`DELETE …/registrations`).**
- Same replay → `FOR SHARE` → `now` → window check (→ `JOIN_CLOSED` once started).
- The registration `FOR UPDATE`; none → 204.
- Entry paid or bids used → 409 `CANNOT_LEAVE_PAID`. The 0001 trigger is the backstop.
- Otherwise delete, `registered` event, store 204.
- No play gate: leaving is always allowed while open.

**Reads.**
- `live` = LIVE, PAUSED; `upcoming` = SCHEDULED, POSTPONED; `results` = CLOSED, AWARDED, NO_WINNER, FULFILLED,
  FORFEITED, CANCELLED. `DRAFT` is never returned (404 on detail).
- Order: `start_at` ascending for live/upcoming, descending for results; ties by `id`. Pages of 20.
- Opaque keyset `cursor`: base64url of bucket + `start_at` + `id`. A mismatched or garbled cursor → 422.
- `bidCount = last_seq`. `winnerHandle` = the leader's handle for AWARDED/FULFILLED/FORFEITED (no awards rows until
  B07). `maxSpendSantim = core.fees.max_spend`. `registrationClosesAt = start_at` (PRD §1.1).
- `/drops/{id}/me`:
  - not registered → `isRegistered: false`, zeros, `nextBidNumber`/`nextFeeSantim` null.
  - registered → `nextFeeSantim = core.fees.next_fee(bids_used)`, `spentSantim = entry + bid fees`,
    `isLeader = leader_user_id = me`.
- `/share`: `url = share_url_template.format(drop_id=…)`. Text in the user's `locale` (am, en; `om` falls back to en,
  TDD §9) with the product name, Addis start time and entry fee. Copy is a draft for the M6 copy review.

**Admin.**
- Create: replay (admin scope) → product exists with ≥ 1 image (else 422 `VALIDATION`) → ladder guardrails → phase and
  schedule rules on the DB clock → `INSERT` `DRAFT` with times floored to ms → store 201 `DropDetail` → audit
  `drop.created` (ids and santim only) last.
- Publish: replay → `drops FOR UPDATE` → `now` → must be `DRAFT` (else 409 `INVALID_STATE`), `start_at > now`
  (else 409), product still has an image, guardrails re-run → `SCHEDULED`, `version + 1` →
  `outbox.enqueue("drops", {type: "drop.published", dropId, startAt})` for B10's new-drop alerts (not a WS channel)
  → store 200 `AdminDropRow` → audit `drop.published` with the reason. A reason the redaction would change (a phone
  number) → 422 before anything is written.
- List: every drop, newest start first.
  - `feesCollectedSantim` = Σ(entry fee + bid fees) over ACTIVE registrations.
  - `fundingRatio` = fees / cost, rounded to 4 places; omitted when cost is 0. A display ratio from integers; it never
    feeds money.
- Roles (`role` claim, PRD §8):

  | Route | Roles |
  |---|---|
  | create, publish | `ADMIN`, `OPS` |
  | list | `ADMIN`, `OPS`, `FINANCE`, `COMPLIANCE` |
  | anything else | 403 `FORBIDDEN` |

**Logging.** Ids, codes and amounts only. No MSISDN, name, token or reason text in logs. The reason goes only
into the audit row, after the PII check.

## 4. Conflicts and decisions (not resolved silently)

| # | Topic | What the docs say | Recommendation |
|---|---|---|---|
| D1 | `DRAFT` on the wire | `POST /admin/drops` returns `DropDetail` "Created (DRAFT)", but `DropStatus` has no `DRAFT` (B03 follow-up). `AdminDropRow.status` has the same gap. | Add `DRAFT` to `DropStatus`, documented as admin-only. User endpoints never return it. **Frontend:** a new enum value for exhaustive switches. |
| D2 | Guardrail reason on the wire; schema vs guardrails | Spec: "422 `LADDER_INVALID` with reason". `Problem` has no reason field (B02 C7). `AdminDropCreate`'s `maxItems: 10` / `maximum: 5000` turn golden rows `eleven_bids` and `entry_too_high` into 422 `VALIDATION`, before `validate_ladder` runs. | Add `Problem.reason`. Drop those ranges from the schema, so all 13 golden rows go through `validate_ladder` and come back with their own reason. The DB CHECKs stay as the backstop. |
| D3 | Fees that aren't whole ETB (B02 C4) | Golden rules are in whole ETB; the API sends santim. | Refuse them: `LADDER_INVALID`, `reason: NOT_WHOLE_ETB`. Every PRD fee is whole ETB and the UI shows "ETB 2". Allowing them would need a santim version of the golden rules. |
| D4 | `registration_opens_at` | TDD §5.5 only checks `status = SCHEDULED AND now < start_at`. PRD §4.2: the ladder is published *before* registration opens, so a published drop can still be closed to joins. The column exists but nothing exposes it. | Enforce `registration_opens_at <= now` in join (409 `JOIN_CLOSED`, with `detail`) and expose `registrationOpensAt`. The UI shows "opens at" from that field and never calls join early, so G5 isn't shown wrongly. No new error code. *This adds one check to "TDD §5.5 exactly".* |
| D5 | Product fields with no columns (B03 follow-up) | `Product.images` (required), `warranty`, `deliveryTerms`, `referenceSource` have no columns, and `condition` has no CHECK. `DropDetail` = `allOf(DropSummary, …)` also requires `product.image`. No product API in the contract or this spec (TDD §7.3 has `/admin/v1/products`; that's A1). | Migration 0003 adds the columns and CHECKs. `Product.image` (= `images[0]`) goes in the contract. Products still come from the seed or SQL in B05. Create and publish refuse a product with no image. Product CRUD stays in A1. |
| D6 | Phase and safety-stop guardrails (B02 D6) | PRD §4.3: minimum reset 30 s, phases step down, safety stop "3 hours (configurable)". Nothing is enforced or in the contract. | `core.schedule.validate_phases`: 1–8 phases, first at 0, strictly increasing `fromS`, `resetS ≥ 30`, never increasing, every `fromS` before the safety stop, `resetS[0] ≤ maxDurationS ≤ 10800`. Failures → 422 `VALIDATION` with `errors[].loc` on the field, so no new code. Golden rows for phases are a follow-up if the admin console wants parity. *Product call: the 3 h ceiling and "never increasing".* |
| D7 | Replay status of join | The join's 200 says "idempotent replay or ALREADY_JOINED". The global convention says a replay returns "the stored response (same status and body)". | Follow the convention: a same-key replay returns the stored 201; 200 only means `ALREADY_JOINED` (a new key). Fix the description. Criterion 3 ("same body") holds either way. |
| D8 | Admin idempotency | `idempotency_keys.user_id REFERENCES users`; admins aren't users. | A separate append-only `admin_idempotency_keys` table (migration 0003). |
| D9 | Optional auth on public reads | `GET /drops` is `security: []`, yet `isRegistered` is "only when authenticated". | `security: [{}, {bearer: []}]`. No token → no `isRegistered`. A token that is sent but invalid → 401, so a stale session is never silently shown as "not joined". |
| D10 | Admin command on a drop in the wrong status | `/admin/drops/{id}/{action}` declares 409 with no code; no `ErrorCode` fits ("already published", "start time passed"). | Add `INVALID_STATE` (409). B07's pause/resume/cancel reuse it. **Frontend:** a new enum value. |
| D11 | Leave edge cases | TDD §5.5: leaving only before start and only unpaid. "After start" and "not registered" aren't specified. | After start → 409 `JOIN_CLOSED`. Not registered → 204 (idempotent delete). |
| D12 | Caching of user-specific reads | `no-store` covers only `/auth/*` and `/me*`. `/drops/{id}/me`, `/share`, `/admin/*` and `isRegistered` lists are user-specific too. | Extend `no-store` to them (any `/drops*` request that carries a token, `/drops/*/me`, `/drops/*/share`, `/v1/admin/*`). |
| D13 | Who issues admin tokens | Spec: separate audience + role claim, 2FA/IP allowlist enforced at the proxy. TDD §8.2: VPN/IP allowlist + TOTP. No admin login in the contract. | The API only verifies. Admin tokens are ES256 JWTs signed by the admin identity proxy with **its own key** (`ADMIN_JWT_PUBLIC_KEY_PATH`, never the user-token key, enforced in staging and production). `aud=drop-admin`, `role` ∈ ADMIN/OPS/FINANCE/SUPPORT/COMPLIANCE, lifetime ≤ 1 h. Dev/test mint them with `tools/admin_token.py`. No `admins` table in B05: `sub` is the admin id in `audit_log`. ADR-010. |
| D14 | Re-joining a postponed drop (B03 decision 2: "decide before B05/B07") | TDD §3.2: POSTPONED → reschedule → SCHEDULED, and users join again. But PK `(drop_id, user_id)` and the ledger key `entry:<drop_id>` allow one round only. | **Reschedule creates a new drop.** The postponed one stays POSTPONED (closed to joins). Its own `h0` commits to the new `start_at` anyway (TDD §8.1). B05 keeps `entry:<drop_id>`; a `REFUNDED` registration answers `JOIN_CLOSED`. Recorded in the B07 spec. The alternative is a `round` column in the key and the PK (new migration, harder invariants). |
| D15 | Share endpoint: B05 or B10 | B05 scope has `GET /drops/{id}/share`. B10 scope has "share link builder (deep link format TBD)". `docs/telebirr.md` Q8 is open. | B05 ships the endpoint with `SHARE_URL_TEMPLATE` (default `…/drop?id={drop_id}`, TDD v1.2). B10 only changes the template once Q8 is answered. |
| D16 | Older names in the TDD | TDD says `LIMIT_REACHED` and `/admin/v1/...`; TDD §7 v1.1 says `201 {registration, balanceAfter}`. | Follow the contract (`LIMIT_REACHED_DAILY`/`_MONTHLY`, `/v1/admin/...`, `JoinResult`), as B02 C1 did. |

## 5. Risks

- **`registeredCount` in `registered` events can lag.** `FOR SHARE` lets joins run in parallel, so two concurrent
  joins can both report N+1. List, detail and the WS snapshot are exact after commit, and the gateway (B08) may
  coalesce. Exact counts would need a per-drop counter row, which serialises joins and adds a lock outside the
  CLAUDE.md order. Not worth it for a display number.
- **A launch-time join burst on one drop.** Joins share the drop lock and lock only their own wallet and counter
  rows. The engine's start (`FOR UPDATE`) waits for in-flight joins, at most `lock_timeout` (2 s), and then joins
  wait for it and get `JOIN_CLOSED`. Covered by the start-race test.
- **The admin console depends on the proxy.** With no proxy, nobody can mint admin tokens outside dev. That's
  intended. The ADR and infra README say what ops must set up before staging.
- **New enum values** (`DRAFT`, `INVALID_STATE`, `Problem.reason`) break exhaustive switches in the frontend until
  handled; the CHANGELOG says so.
- **The share copy is a draft**: Amharic and the om→en fallback need the M6 copy review.
- **`make check` time** grows with the core schedule unit and property tests (~0.3 s expected); I'll report the
  number.
- **No new dependencies.**

## 6. Follow-ups (outside B05)

- **B06:** rate limits for join and leave on the shared Redis limiter, next to `/auth/*` and `/me/*` (decision 2).
- **B07:** reschedule = new drop (D14); `INVALID_STATE` for pause/resume/cancel; funding gate vs a publish that comes
  less than 30 min before start.
- **B08:** stamp `serverTime` on `registered`; maybe coalesce them.
- **B10:** new-drop alerts from the `drops` topic; the share deep link once Q8 is answered.
- **A1:** product CRUD (images, specs), break-even display.
- Phase golden rows (D6) if the admin console validates the form itself.
