# B04 — Ports, telebirr mock, auth, me, preferences, limits, break — plan

**Branch:** `task/B04` (from `main` bae9a08) · **Status:** approved 21 Nov 2026 with the recommended option for every decision (D1–D9).
**Sources:** `spec.md`; TDD §2.1, §3.3, §4 (`users`, `user_limits`, `free_tokens`, `feature_flags`), §5.2 pre-checks,
§5.5, §7.1, §8.2, §11.2; PRD §5.3 S7, §7.2, §7.3, §10.1; ADR-009; B03 report follow-ups; `contracts/openapi.yaml`
0.1.2 (`/auth/*`, `/me*`, `Session`, `Me`, `Limits`, `Preferences`, `ErrorCode`); `docs/telebirr.md`.
No golden CSV changes, and no change to `ws-events.schema.json` (the `you` event's `breakUntil` is B08).

## 1. Acceptance criteria → tests

DB and API tests are `@pytest.mark.slow` (Testcontainers), so they run in `make verify`. API tests drive the real
FastAPI app through `httpx.ASGITransport`. The telebirr mock adapter is wired to the in-process mock server app
through a second `ASGITransport`, so there are no sockets or network.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Mock auth code → session; `/me` returns the masked phone and defaults (`locale=am`, `showMaskedPhone=false`) | `tests/integration/test_auth_api.py::test_mock_auth_code_gives_session_and_me_defaults` (`test-251912345642` → 200 `Session` with `consentRequired=true`, `expiresIn=900`; `/me` → `phoneMasked="+251 9•• ••• •42"`, `locale=am`, `showMaskedPhone=false`, `remindersEnabled=true`, `smsReminders=false`, `newDropAlerts=false`, ETB 300 / ETB 2,000 limits, `breakUntil=null`, `freeTokens=0`), `::test_second_login_same_user_same_handle`, `::test_login_updates_kyc_fields`, `::test_invalid_auth_code_401`, `::test_telebirr_down_maps_to_problem`; `tests/contract/test_b04_responses_match_contract.py` (every B04 response body validates against its contract schema) |
| 2 | Write endpoints before consent → 403 `CONSENT_REQUIRED` | `tests/integration/test_consent_gate.py::test_writes_before_consent_403[PATCH /me/preferences\|PUT /me/limits\|POST /me/break]`, `::test_reads_allowed_before_consent`, `::test_consent_then_writes_ok`, `::test_old_consent_version_is_required_again`, `::test_consent_wrong_version_422`; `tests/meta/test_write_routes_gated.py::test_every_write_route_requires_consent` (walks every non-GET `/v1` route and fails if one with bearer auth lacks the `consented_user` dependency, so future routes from B05+ can't forget it) |
| 3 | Raising a limit sets `pending*` and takes effect only after 24 h (time-travel test); lowering is immediate | `tests/unit/core/test_limit_change.py` (pure rules: boundary at exactly 24 h and at 24 h − 1 ms, lower cancels that dimension's pending raise, matured raise is folded in first, shared-timer rule); `tests/integration/test_limits_api.py::test_lower_is_immediate`, `::test_raise_is_pending_then_applies_after_24h` (raise → `/me` shows the old limit plus `pending*`; then time travel: as the superuser, move `pending_effective_at` to `clock_timestamp() − 1 ms` → `/me` and `charge_counters` both use the new limit), `::test_raise_boundary_with_db_clock` (service called with `now = effective_at − 1 ms` and `= effective_at`), `::test_raise_above_ceiling_422` (if D2 is accepted), `::test_limits_change_is_audited` |
| 4 | Break `24h` → `breakUntil` set; join/bid later return `ON_BREAK` (asserted in B05/B06) | `tests/integration/test_break_api.py::test_break_24h_sets_break_until` (≈ DB clock + 24 h, also in `/me`), `::test_break_never_shortens` (30d then 24h keeps the 30d end), `::test_break_6m_calendar_months`, `::test_assert_can_play_on_break_raises_on_break` (the `limits.interface.assert_can_play` B05/B06 will call: 409 `ON_BREAK` with `breakUntil`), `::test_assert_can_play_excluded`, `::test_break_is_audited`; `tests/unit/core/test_breaks.py` (durations, 6 m month-end clamp) |
| 5 | Refresh token reuse revokes the family | `tests/integration/test_auth_api.py::test_refresh_rotates`, `::test_refresh_reuse_revokes_family` (A→B ok; reusing A → 401; B → 401; B's access token → 401 on `/me`; one `audit_log` row `auth.refresh_reuse_detected`; the revocation **commits** even though the response is 401), `::test_expired_refresh_401`, `::test_unknown_refresh_401`; `tests/concurrency/test_refresh_concurrency.py::test_two_concurrent_refreshes_same_token` (exactly one 200; the family ends up revoked; no deadlock) |
| 6 | No PII in logs | `tests/integration/test_no_pii_in_logs.py::test_auth_flow_logs_contain_no_pii`: DEBUG logging captured across login → `/me` → consent → preferences → limits → break → refresh → reuse, plus an invalid code and a telebirr failure. The output is searched for the MSISDN in every spelling (`2519…`, `+2519…`, `+251 9…`, `09…`), the KYC name, the auth code, and the access and refresh tokens. None may appear. |
| 7 | With `PAID_BIDDING_ENABLED` / `TOPUP_ENABLED` OFF, direct app-role inserts of `BID_DEBIT`, `ENTRY_FEE_DEBIT` and new `topup_orders` fail (mapped to `FLAG_OFF`); refunds, returns and the `TOPUP_CREDIT` of an existing order still succeed | `tests/integration/test_flags_in_db.py`: `::test_paid_debit_insert_refused_when_off[BID_DEBIT\|ENTRY_FEE_DEBIT]` (raw SQL as `drop_app` → SQLSTATE `DRF01`), `::test_spend_maps_to_flag_off` (`wallet.spend` → 409 `FLAG_OFF`, nothing written), `::test_topup_order_insert_refused_when_off`, `::test_db_flag_off_maps_to_409_problem` (the global handler turns a `DRF01` from any route into problem+json `FLAG_OFF`), `::test_never_gated_when_off[ENTRY_FEE_REFUND\|DROP_CANCEL_REFUND\|DISPUTE_REFUND\|RETURN_TO_TELEBIRR_DEBIT\|RETURN_REVERSAL\|ADMIN_ADJUSTMENT]`, `::test_topup_credit_of_existing_order_after_flag_off`, `::test_paid_inserts_ok_when_on`, `::test_missing_flag_row_fails_closed`, `::test_flag_switched_off_mid_transaction_blocks_debit` (kill switch: the trigger reads the committed flag at statement time), `::test_app_role_cannot_bypass_trigger` (no `ALTER TABLE … DISABLE TRIGGER`, no `session_replication_role`, no flag UPDATE), `::test_trigger_functions_pin_search_path` |

**Supporting tests**
- `tests/unit/core/`:
  - `test_phone.py` additions: `normalize_msisdn` for `2519…`, `09…` and `+2519…` forms; 7-prefix (Safaricom); rejects anything else without echoing it.
  - `test_handles.py`: base from the KYC first name (Latin and Ethiopic); NFC; letters only; a fallback base; length cap; every output passes `hashchain.is_canonical_handle`.
  - `test_eligibility.py`: 18th birthday in Addis time, including Feb 29 and the day before; the no-DOB rule.
- `tests/unit/test_jwt.py`:
  - issue and verify round-trip
  - rejects `alg=none`, HS256 signed with the public key, the wrong `aud`/`iss`, expired tokens, a tampered payload, an unknown `kid`, and a missing `sub`/`sid`
- `tests/unit/adapters/test_telebirr_signing.py`:
  - canonical string: sorted, excludes `sign`/`sign_type`, rejects non-string values
  - RSA-PSS SHA-256 sign/verify round-trip
  - a tampered field, the wrong key or a truncated signature → invalid
  - santim ↔ `"10.00"` conversion is integer-only and refuses malformed strings
- `tests/unit/adapters/test_telebirr_mock_server.py`:
  - auth code → identity: stable open id, normalised MSISDN, test modifiers
  - bad codes → 401
  - create order requires a valid merchant signature
  - `simulate/pay` posts a notify signed with telebirr's key that `MockTelebirr.verify_notify` accepts (a capturing receiver stands in for the B09 webhook)
  - `deliver=false` leaves the order PAID with no notify (for B09 reconciliation)
  - refund: partial refunds are allowed; over-refunds are refused
  - the server refuses to start unless `DROP_ENV` is dev or test
- `tests/unit/adapters/test_ports_conformance.py`:
  - mock and real both satisfy `TelebirrPort` (typed check plus a runtime Protocol check)
  - `RealTelebirr` network methods raise `NotImplementedError` pointing at `docs/telebirr.md`
  - `RealTelebirr.verify_notify` works with real-shaped keys
- `tests/unit/test_shared_basics.py` updates: production requires JWT and telebirr key paths that are not under `tools/keys/`, and a consent version. The existing `test_production_requires_explicit_db_urls` gains key paths.
- `tests/integration/test_users.py`:
  - first login creates the user, an `ACTIVE` status, and a handle `Name_NN`
  - a handle collision retries, growing to 3 digits
  - concurrent first logins with the same open id → one user (`tests/concurrency/test_first_login_race.py`)
  - a suspended user → 403 `FORBIDDEN` at login and on `/me`
  - the age rules (D1)
- `tests/integration/test_preferences_api.py`:
  - PATCH a subset and get the full `Preferences` back
  - an empty body → 422
  - unknown fields → 422
  - `showMaskedPhone` changes write an `audit_log` row; locale changes don't
- `tests/integration/test_idempotency.py`:
  - same key + same body → the stored response, with nothing written twice
  - same key + a different body or route → 422
  - a missing or non-UUID `Idempotency-Key` → 422
  - covered for consent, preferences, limits and break
- `tests/integration/test_free_tokens.py`:
  - the flag OFF grants nothing
  - the flag ON grants 1 token per Addis day; the hourly re-run is idempotent
  - the 3-held cap; expired or used tokens don't count
  - expiry = grant + 30 d
  - not granted to users who are unconsented, on a break, excluded or suspended
  - `/me.freeTokens` counts usable tokens only
- `tests/integration/test_migrations.py` and `test_db_roles.py`:
  - new tables and columns in the schema snapshot
  - the `downgrade base` round-trip
  - grants for the new tables
- `tests/integration/test_api_startup.py`: the API lifespan refuses a DB whose `deployment.env` differs from `DROP_ENV` (B03 follow-up).

## 2. Files

**Contract first (commit 1 after this plan), `contracts/openapi.yaml` 0.1.2 → 0.1.3.** Additive, plus doc text.
CHANGELOG entry with frontend notes, and `api.py` version bump.
- `/auth/telebirr` gains responses:
  - `403`: `AGE_RESTRICTED` (D1) or `FORBIDDEN` (account suspended or closed)
  - `502`: `INTERNAL`, telebirr unreachable
- `ErrorCode` gains `AGE_RESTRICTED` (D1).
- `/me`, `/me/consent`, `/me/preferences`, `/me/limits`, `/me/break` gain `401`. The writes also gain `403` (`CONSENT_REQUIRED`) and `422` (`VALIDATION`), which includes an `Idempotency-Key` reused with a different body, and a consent `version` that isn't current.
- `/me/limits` request: `maximum` 30000 / 200000 (D2).
- New conventions in `info.description`:
  - every authenticated state-changing endpoint except `POST /me/consent` returns 403 `CONSENT_REQUIRED` until consent is recorded
  - Idempotency-Key replay semantics
  - the refresh token travels in the body (no cookies: static export)
  - refresh rotation, and the rule that reuse revokes the session. **Frontend:** single-flight refresh.

**Migration `migrations/versions/0002_auth_flags_tokens.py`** (0001 untouched):
- **ADR-009:**
  - One function, `require_feature_flag()`. The flag key comes from `TG_ARGV[0]`. The function runs `SET search_path = pg_catalog, pg_temp`, reads `public.feature_flags`, **fails closed** (a missing row counts as OFF), and raises `ERRCODE = 'DRF01'`. EXECUTE is revoked from PUBLIC.
  - Triggers:
    - `ledger_entries_paid_flag BEFORE INSERT … WHEN (NEW.type IN ('BID_DEBIT','ENTRY_FEE_DEBIT'))` → `PAID_BIDDING_ENABLED`
    - `topup_orders_topup_flag BEFORE INSERT` → `TOPUP_ENABLED`
  - Nothing else is gated (status UPDATEs on `topup_orders` aren't either).
- **Auth:**
  - `auth_sessions`: `id` = refresh family, `user_id`, `created_at`, `revoked_at`, and `revoke_reason` with a CHECK `IN ('REUSE_DETECTED','LOGOUT','ADMIN','USER_SUSPENDED')`.
  - `refresh_tokens`: `id`, `session_id`, `token_hash` (`bytea` UNIQUE, 32 bytes, sha256 of the token, never the token itself), `issued_at`, `expires_at`, `used_at`.
  - Grants: `drop_app` gets SELECT, INSERT and UPDATE (no DELETE); `drop_readonly` gets SELECT.
- **Free tokens:** `free_tokens.grant_day date` (Addis day of a daily grant; NULL for tokens from other sources such as B07 restores) + `UNIQUE (user_id, grant_day) WHERE grant_day IS NOT NULL`, which makes the job idempotent.
- `downgrade()` drops all of it, so `downgrade base` still leaves nothing.

**`app/core`** (pure, tests first, 100% coverage kept):
- `phone.normalize_msisdn(raw) -> str` (E.164).
- `handles.py`: `handle_base(display_name)`, `make_handle(base, n, digits)`.
- `eligibility.py`: `is_adult(dob, today)` and `age_gate(dob, kyc_level, today)` → `OK | UNDERAGE | NEEDS_LEVEL_2`.
- `limits.py` additions: `LimitState`, `apply_limit_change(state, daily, monthly, now)`, `effective(state, now)`, `RAISE_DELAY`, and ceilings (D2).
- `breaks.py`: `break_end(now, duration)`, with `24h | 7d | 30d | 6m` (6 m = 6 calendar months in Addis time, with the day clamped).

**`app/shared`**
- `ports.py`:
  - `TelebirrPort` (`exchange_auth_code`, `create_order`, `query_order`, `refund`, `verify_notify`), `SmsPort`, `PushPort`
  - frozen DTOs (`TelebirrIdentity`, `CreateOrder`/`OrderPayload`, `OrderStatus`, `RefundRequest`/`RefundResult`, `NotifyEvent`)
  - errors (`TelebirrAuthError`, `TelebirrUnavailable`, `InvalidNotifySignature`)
  - `get_telebirr(request)`, which reads `app.state`, so modules never import adapters
- `db.py`:
  - `FLAG_OFF_SQLSTATE = "DRF01"` and `sqlstate_of(exc)`
  - `engine_of(request)`: the app holds its engine in `app.state`, so tests inject the container's
- `errors.py`: a fallback handler that maps `DBAPIError` with `DRF01` → 409 `FLAG_OFF`. The fallback is a safety net only: `wallet` maps the error itself.
- `idempotency.py`: `replay(conn, user_id, key, request_hash)` / `store(...)` on `idempotency_keys`.
  - The caller first locks its user-scoped row: `users` or `user_limits` `FOR UPDATE`.
  - Request hash = sha256(method, route, canonical JSON body).
- `schemas.py`: `UtcMs`, a datetime serialised as RFC 3339 UTC with milliseconds (contract convention).
- `config.py` additions:
  - `consent_version` (default `"2026-11-19"`)
  - JWT `iss`/`aud`, access TTL 900 s, refresh TTL 7 d, telebirr timeout 5 s, `telebirr_notify_url`
  - production guards: JWT and telebirr key paths must be set and not under `tools/keys/`
- **Dependency:** `httpx` moves from dev to runtime dependencies. The telebirr adapters and the mock server make outbound HTTP calls. No other new dependency: PyJWT[crypto] and cryptography are already there.

**`app/adapters/telebirr`**
- `signing.py`: canonical string, RSA-PSS SHA-256 (MGF1 SHA-256, salt = digest length), PEM loading, santim ↔ amount string.
- `mock.py`: `MockTelebirr`, an httpx client for the mock server's wire format. It signs requests with the merchant dev key and verifies notifies with the mock-telebirr public key.
- `real.py`: `RealTelebirr`, the same signing and verify. Endpoint URLs and fields are `TODO(docs/telebirr.md Q1–Q4)`; the network methods raise `NotImplementedError` until onboarding.

**`tools/`**
- `telebirr_mock_server.py`:
  - `POST /mock/v1/auth/token`. Auth code `test-<msisdn>`, with optional `-minor` / `-nodob-l1` modifiers for the age tests. Open id = a stable hash of the MSISDN; deterministic test name; KYC 2; adult DOB.
  - `POST /mock/v1/orders` (checks our signature), `GET /mock/v1/orders/{id}`, `POST /mock/v1/refunds`
  - `POST /simulate/pay/{order}?outcome=success|fail&deliver=true|false`: a signed notify to the order's `notify_url`
  - in-memory state; refuses to run unless `DROP_ENV` is dev or test; logs no PII
- `dev_keys.py` + `make keys`: idempotently generates the dev-only keys into `tools/keys/`, which `.gitignore` and `.dockerignore` already exclude:
  - `dev_es256.pem`/`.pub` (JWT)
  - `merchant_dev_*.pem` (our side)
  - `telebirr_mock_*.pem` (telebirr's side)

  `make dev`/`make up` run it first. `docker-compose.yml` mounts `./tools/keys` read-only into the mock and sets its `MOCK_NOTIFY_URL`. `.env.example` points `TELEBIRR_*_KEY_PATH` at the dev keys.
- `dev_flags.py`: `set_flags(migrator_engine, {...})`. It refuses unless `DROP_ENV` **and** `deployment.env` are dev or test. There's also `make flags-on` / `make flags-off`.
- `seed.py`: switches paid flags ON as the migrator before seeding (ADR-009), so it now also uses `DATABASE_MIGRATOR_URL`.

**Modules** (each with `router.py schemas.py service.py repo.py interface.py README.md`, as they apply)
- `auth`:
  - `POST /auth/telebirr`. The telebirr exchange happens **before** the transaction. Then, in one tx: upsert the user, run the age gate, create the session and refresh token.
  - `POST /auth/refresh`. Rotation runs under `SELECT … FOR UPDATE` on the session, then the token. On reuse, the session is revoked plus an audit row, the **tx commits**, and only then is the 401 raised.
  - ES256 JWT: `alg` pinned, `kid`, claims `iss aud sub sid iat exp jti`.
  - `interface.current_user` (one PK join of `auth_sessions` + `users`: session not revoked, user `ACTIVE`) and `interface.consented_user` (+ consent version is current).
- `users`:
  - owns `users`: `upsert_from_telebirr` (handle generation with retry on conflict), profile, consent, and the preference columns
  - routes `GET /me`, `POST /me/consent`, `PATCH /me/preferences` (D4)
  - audits consent and `showMaskedPhone` changes (TDD §8.2 "consent logged")
- `limits`:
  - routes `PUT /me/limits`, `POST /me/break`
  - `change_limits`, `take_break`, `limits_view` (the `Limits` schema incl. today's and the month's spend)
  - `assert_can_play(conn, user_id, now)`: `EXCLUDED` is checked before `ON_BREAK` with `breakUntil`. It's the B05/B06 hook.
  - Writers lock `user_limits FOR UPDATE` (row upserted first); the change and an audit row are written in the same tx.
- `flags`: `FlagKey`, `is_enabled(conn, key)` (fail closed). The 5 s cache arrives with its first hot-path user in B06.
- `free_tokens` (**new module**, D4):
  - `grant_daily(conn, now) -> int`. Eligible users are `ACTIVE`, consented, and not on a break or excluded; each gets one token if they hold < 3 usable ones; ids are UUIDv7 and the work is batched; `ON CONFLICT DO NOTHING`.
  - `count_usable`.
- `wallet`: `repo.insert_entry` maps `DRF01` → `ProblemError(FLAG_OFF, 409)`. `spend()`'s savepoint already leaves nothing behind.
- `preferences`: README now points to `modules/users` (D4).

**Entrypoints**
- `api.py`:
  - includes the routers
  - lifespan: build the engine, the telebirr adapter (by `TELEBIRR_MODE`) and the JWT keys into `app.state`, and call `assert_deployment_env` (B03 follow-up)
  - closes the httpx client and engine on shutdown
  - nothing is loaded at import time, so the contract-drift import stays side-effect free
- `worker.py`: cron `grant_free_tokens` hourly at :05 (plus at startup) as the app role. The day is the Addis day of the DB clock, so re-runs are no-ops and a missed run catches up.

**Tests infra**
- `tests/_db.py`:
  - `DATA_TABLES` includes the new tables
  - `clean_db` resets **all flags OFF** before each test
  - new fixture `paid_flags_on` (via `tools.dev_flags`)
- Existing B03 tests that debit (`test_wallet`, `test_ledger_constraints`, `test_invariants`/seed, `test_db_roles`, `test_wallet_concurrency`) use `paid_flags_on`. That is the only change to them.
- `tests/_keys.py` fixture: ephemeral EC/RSA keys in `tmp_path`, plus app/mock wiring helpers.

**Docs:**
- READMEs for `auth`, `users`, `limits`, `flags`, `free_tokens`, `preferences` and `adapters/telebirr`
- `docs/telebirr.md` gets a "mock wire format" section
- `CLAUDE.md` gets a line on `make keys` / `make flags-on` under Commands
- `docs/tasks/B04/report.md`

**Commits (small):**
1. plan
2. contract 0.1.3
3. migration 0002 + fixtures + flags tests, with B03 tests adjusted
4. core rules (tests first)
5. ports, signing, mock server, adapters, keys tool
6. auth + users + idempotency + consent gate
7. limits API + break
8. free tokens + worker
9. PII-log test, contract response tests, docs
10. review fixes and the report

## 3. Behaviour details (so you can veto)

- **Refresh tokens:**
  - 32 random bytes, base64url, stored as sha256. Sliding 7 days per token; no absolute session limit in B04.
  - Reuse is strict, with no grace window: two refreshes racing with the same token give one success, then the session is revoked. Access tokens stop working at once, because `current_user` checks the session.
- **Consent:**
  - `POST /me/consent {version, isAdult:true}`. `version` must equal `CONSENT_VERSION`, else 422.
  - Re-posting the same version → 204 with no new audit row.
  - When the server's version is bumped, `consentRequired` turns true again and writes are gated.
- **Limits:**
  - Values ≤ the live value apply now and cancel that dimension's pending raise.
  - A raise becomes the dimension's pending value with `pending_effective_at = now + 24 h`, except when it is ≤ the already-pending value, which keeps the existing time.
  - The schema has one shared `pending_effective_at`, so a raise of one dimension restarts the other's wait. That's conservative.
  - Matured raises are folded into the live columns first.
  - `now` is always `db_now_ms(conn)`.
- **Break:**
  - `break_until = max(existing, now + duration)`; it never shortens.
  - `6m` is self-exclusion (D6) and also writes `break_until`.
  - No API ends a break early.
- **Handles:**
  - Base: the first word of the KYC name, letters only, NFC, the first letter upper-cased, at most 12 characters; fallback `Player`.
  - Then `_NN` with NN in 10–99 at random. After 5 collisions, NN gets 3 digits, then 4.
  - The handle never changes on later logins. KYC fields (name, MSISDN, level, DOB) are refreshed on every login.
- **Logging:** user id, session id, outcome codes only. Auth codes, tokens, MSISDNs, names, DOBs and telebirr bodies are never passed to the logger. The redaction processor stays as the safety net.
- **Audit:** consent, `showMaskedPhone` changes, limit changes, breaks and reuse revocations. Logins and user creation are **not** audited: the audit advisory lock is global and would serialise a launch-time login burst.

## 4. Conflicts and decisions (not resolved silently)

| # | Topic | What the docs say | Recommendation |
|---|---|---|---|
| D1 | 18+ check | PRD §7.2: KYC DOB where available, "otherwise by self-declaration plus a restriction to Level 2". The contract has no code for it, and `/auth/telebirr` lists only 401. | Refuse the **login** (no session; no user row created) when DOB → under 18, or when there is no DOB and KYC < 2. Add `ErrorCode.AGE_RESTRICTED` (403) so the UI can tell it from a suspended account (`FORBIDDEN`). The consent's `isAdult: true` is the self-declaration. **Frontend:** a new enum value, so exhaustive switches must handle it (as with `INTERNAL` in 0.1.1). |
| D2 | Ceiling on raised limits | PRD/TDD give defaults (ETB 300/day, ETB 2,000/month) and "raising takes 24 h", but no maximum. The contract has only `minimum: 0`. | The defaults are also the **maximums** for now (raise back up to them, never above), as constants in `core.limits`, and `maximum` goes in the contract. This is a business call: the alternative is no ceiling. |
| D3 | Consent gate vs settings on A1 | Spec criterion 2: all write endpoints are gated. The language toggle may appear before consent. | Gate every write except `POST /me/consent`, `/auth/*` and (B08) `/live/ticket`. The mini-app keeps a pre-consent locale locally and PATCHes it after consent. |
| D4 | Module layout | KICKOFF lists `preferences` as a module, but the preference columns are on `users`, and TDD §12.1 forbids reaching into another module's tables. No module owns `free_tokens`. | `modules/users` serves `/me/preferences`; `modules/preferences` stays as a pointer README. New `modules/free_tokens` (grant now; B06 consume and B07 restore later). |
| D5 | Rate limits on `/auth/*` | The security reviewer checks "rate limits on auth". The spec doesn't ask for them. Telebirr users are often behind carrier NAT, so per-IP limits risk blocking a launch burst. | Defer to B06's shared Redis limiter (per open id + generous per IP), and list it in the report as a follow-up. |
| D6 | 6-month self-exclusion | PRD §7.2 calls it self-exclusion. TDD §4 `user_limits.break_until -- take-a-break / self-exclusion`. The contract's `/me/break` returns `breakUntil`; `excluded_until` exists separately. | Follow the TDD: `6m` sets `break_until` (`ON_BREAK`, G6 countdown works). `excluded_until` is for ops-imposed exclusions (no B04 endpoint sets it). Audit records the duration so compliance reports can tell them apart. |
| D7 | Refresh token transport | TDD §2.1: httpOnly cookie where the WebView supports it. TDD v1.2: the static export rules out cookies. The contract sends it in the JSON body. | Follow the contract and v1.2: body only. |
| D8 | Free-token eligibility and timing | PRD §7.3: "every verified user, 1/day". "Verified" and the time of day are undefined. ADR-009 allows a DB trigger for `FREE_TOKENS_ENABLED`. | Eligible = `ACTIVE` + consented + not on a break or excluded (no incentives during a break, PRD §7.2 spirit). One per Addis day, granted by an hourly idempotent job, so new users get today's token within the hour. The flag stays app-enforced (no ETB moves). |
| D9 | `user_limits` locking for readers (B03 N1) | CLAUDE.md lock order has no `user_limits`. | B04 writers lock `user_limits FOR UPDATE` and nothing else (plus audit last), so readers can't deadlock with them. `assert_can_play` reads without a lock. Whether join/bid take `FOR SHARE` (which would make the order drop → user_limits → registration → wallet → spend_counters) is left to B05/B06. |

## 5. Risks

- **Strict reuse detection** logs out users whose WebView retries a refresh. Mitigation: the frontend does single-flight refresh (contract note). A short grace window is a follow-up if pilots show it.
- **`current_user` does one PK lookup per request.** It is needed for the consent gate and instant revocation, and it adds well under 1 ms. It runs outside the bid transaction (B06).
- **The mock wire format is ours, not telebirr's.** The port DTOs are kept abstract, and real fields are TODOs against `docs/telebirr.md` Q1–Q4.
- **The flag trigger reads at statement time.** A flag turned OFF after the read but before commit still lets that one debit commit. ADR-009 accepts this (no lock on the flag row; `FOR SHARE` would need UPDATE rights and would contend on the hot path).
- **Migration 0002 blocks paid debits by default.** Every B03 test and the seed that debits must switch flags ON explicitly. Forgetting it fails loudly (`FLAG_OFF`), which is the intent.
- **New `ErrorCode` value (D1)** breaks exhaustive switches in the frontend until it's handled.
- **`app/core` stays at 100% coverage.** The new pure modules must be fully covered.
