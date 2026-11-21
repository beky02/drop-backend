# B04 — Ports, telebirr mock, auth, me, preferences, limits, break — report

**Branch:** `task/B04` (11 commits on top of `main` bae9a08) · **Status:** done; `make verify` green.
**PR:** not opened. The repo still has no git remote (same as B01–B03). Title when it is opened:
`B04: Ports, telebirr mock, auth, me, preferences, limits, break`.

## What changed

- **Contract 0.1.2 → 0.2.0** (committed before the code). The full entry is in `contracts/CHANGELOG.md`, with **Frontend** notes. A 0.1.3 draft existed only on this branch; the reviews made it breaking, so it became 0.2.0.
  - `ErrorCode.AGE_RESTRICTED`.
  - `Me.consentRequired` and `Me.currentConsentVersion`.
  - Exact request bodies: `additionalProperties: false`, length limits, `Idempotency-Key` pattern.
  - `PUT /me/limits` maximums.
  - All 401/403/422/502 responses declared.
  - Conventions: consent gate, Idempotency-Key replay, single-use refresh tokens, 503 + `Retry-After`, `no-store`.
- **Migration `0002_auth_flags_tokens`** (0001 untouched):
  - **ADR-009:** `require_feature_flag()` triggers. `BID_DEBIT` / `ENTRY_FEE_DEBIT` need `PAID_BIDDING_ENABLED`; new `topup_orders` need `TOPUP_ENABLED`. They fail closed, use SQLSTATE `DRF01` and pin `search_path`.
  - **Guards on the ungated paths** (from the money review):
    - a `TOPUP_CREDIT` needs a PAID order of the same user and amount, and gets at most one credit per order.
    - a refund must mirror its debit.
    - `wallets` change only together with the ledger row for their next version.
    - `topup_orders` only move forward.
  - `auth_sessions` and `refresh_tokens` (hash only).
  - `free_tokens.grant_day`, with a unique daily key.
- **`app/core`** (tests first, still 100% coverage):
  - `phone.normalize_msisdn`.
  - `handles` (`Name_NN` from the KYC first word only).
  - `eligibility.age_gate`.
  - `limits` (`LimitState`, `settle`, `apply_limit_change`, maximums = defaults).
  - `breaks` (24h/7d/30d/6m, never shortens).
- **Ports and telebirr:**
  - `TelebirrPort`, `SmsPort`, `PushPort`. DTOs keep PII out of `repr`; errors have fixed messages.
  - RSA-PSS SHA-256 signing and notify verification.
  - `MockTelebirr` and `RealTelebirr`. The real one's network calls raise `TelebirrUnavailable` naming the open question (docs/telebirr.md Q1–Q4).
  - `tools/telebirr_mock_server.py`: `test-<msisdn>[-minor|-nodob-l1]`, orders, query, refunds, `/simulate/pay` with a signed notify or `deliver=false`. Dev/test only.
  - `make keys`.
- **Modules:**
  - `auth`:
    - telebirr login, with the exchange outside the transaction.
    - refresh rotation with strict reuse detection. A reuse revocation commits on its own and is then audited.
    - ES256 tokens with `typ: at+jwt` and a strict audience; sessions end 30 days after login.
    - `current_user` / `consented_user`.
  - `users`:
    - owns `users`, including the preference columns (D4).
    - upsert with a handle retry; `/me`, `/me/consent` and `/me/preferences`.
  - `limits`: `PUT /me/limits`, `POST /me/break`, `limits_view`, and `assert_can_play` (the B05/B06 hook).
  - `flags`: `is_enabled` (fails closed).
  - `free_tokens` (new):
    - a daily grant behind `FREE_TOKENS_ENABLED`, only to users on the current consent version.
    - the worker runs it hourly, under an advisory lock.
- **Shared:**
  - Idempotency-Key replay on `idempotency_keys`, conflict-safe: 422, never 500.
  - Strict camelCase-only inputs (`ApiInput`), `UtcMs`.
  - `UnhandledErrorMiddleware`: a 500 without re-raising, logging no exception message.
  - `55P03` → 503 + `Retry-After`.
  - Sentry drops exception messages; KYC keys added to the redaction rules.
  - Production and staging guards for keys and telebirr URLs.
- **Wallet:**
  - `insert_entry` maps `DRF01` → 409 `FLAG_OFF`.
  - `debit()` refuses spend types, so they go only through `spend()`.
- **Tools and dev:**
  - `tools/dev_flags.py` and `make flags-on|off` (dev/test only, as the migrator).
  - The seed turns on `PAID_BIDDING_ENABLED`.
  - Compose: the mock mounts only its two keys and binds to 127.0.0.1.
  - `make dev` and `make up` run `make keys`.
  - `httpx` moves to the runtime dependencies (adapters and mock).

## Acceptance criteria ↔ evidence

All of these are in `make verify` (DB tests use Testcontainers Postgres 16; the API runs in-process with the mock telebirr wired through `ASGITransport`).

| # | Criterion | Evidence |
|---|---|---|
| 1 | Mock auth code → session; `/me` shows the masked phone and the defaults | `test_auth_api.py` (32 passed): `Session` with `expiresIn=900` and `consentRequired=true`. `/me` shows `+251 9•• ••• •42`, `locale=am`, `showMaskedPhone=false`, ETB 300 / ETB 2,000, `freeTokens=0`, `consentRequired=true`, and the full MSISDN appears nowhere. Second login: same user and handle. Invalid code → 401. Telebirr down → 502. Minor / no-DOB + level 1 → 403 `AGE_RESTRICTED` with no rows written. Suspended → 403 on login and on live tokens. |
| 2 | Writes before consent → 403 `CONSENT_REQUIRED` | `test_consent_gate.py` (15 passed): all three B04 writes return 403 and write nothing; reads still work. After consent they work. An old consent version must be accepted again. A wrong version, `isAdult=false` or `"true"` → 422. `tests/meta/test_write_routes_gated.py` (3 passed) walks every `/v1` write route, so a future route without the gate fails the build. |
| 3 | A raise waits 24 h; lowering is immediate | `test_limit_change.py` (17 passed): boundaries at exactly 24 h and at 24 h − 1 ms, the shared timer, a cancelled pending raise. `test_limits_breaks_props.py`: a Hypothesis property over random request sequences, 500 examples. `test_limits_api.py` (14 passed): lowering is immediate. A raise stays pending in `/me` and in `charge_counters` (10,001 → `LIMIT_REACHED_DAILY`) until the time travel; then the new limit applies in both. Service-level boundary on the DB clock. Over the maximum, floats, strings and nulls → 422. |
| 4 | A 24h break sets `breakUntil`; join and bid answer `ON_BREAK` (asserted in B05/B06) | `test_break_api.py` (7 passed): `breakUntil` ≈ DB clock + 24 h, in ms. `assert_can_play` → 409 `ON_BREAK` with the same `breakUntil`, and play is allowed again once it passes. `EXCLUDED` is checked first. A break never shortens. 6m = calendar months. Audited. |
| 5 | Refresh-token reuse revokes the family | `test_auth_api.py::test_refresh_reuse_revokes_family`: reusing A → 401, B → 401, and B's access token → 401. One audit row; the other session survives. `::test_reuse_revocation_survives_a_busy_audit_lock`: even with the audit lock held, the revocation sticks. `test_auth_concurrency.py` (3 passed) includes a forced race where both refreshes wait on the session lock: exactly `[200, 401]`. |
| 6 | No PII in logs | `test_no_pii_in_logs.py`: the whole flow at DEBUG (login, `/me`, consent, preferences, limits, break, refresh, reuse, bad code, minor, telebirr outage). No MSISDN in any spelling, no name, auth code or token. `test_review_fixes.py::test_unhandled_error_logs_no_message_and_is_not_reraised`: a forced 500 whose message holds a name, DOB and MSISDN. stdout, stderr and stdlib logging stay clean, and the exception isn't re-raised. |
| 7 | With the paid flags OFF, direct app-role inserts are refused (`FLAG_OFF`); refunds, returns and the TOPUP_CREDIT of an existing order succeed | `test_flags_in_db.py` (25 passed):<br>• raw `BID_DEBIT` / `ENTRY_FEE_DEBIT` / `topup_orders` inserts → `DRF01`; `spend()` → 409 `FLAG_OFF` with nothing written; an unmapped `DRF01` in a route → 409 problem+json.<br>• all 4 refund types, the return debit and reversal, and admin adjustments succeed. A TOPUP_CREDIT of an order created while ON succeeds after the flag goes OFF.<br>• a missing flag row counts as OFF; a flag turned OFF mid-transaction blocks the debit; the app role can't disable, drop or replace the trigger or set `session_replication_role`.<br>`test_money_guards.py` (26 passed) closes the gaps the exemptions left: an order-less, wrong-amount or second `TOPUP_CREDIT`, a fake refund, a direct wallet edit and a top-up order rewrite are all refused. |

**Full gates**
- `make verify`: exit 0.
  - ruff clean; mypy strict "no issues found in 182 source files".
  - **1077 passed, 29 xfailed.** The xfails are contract routes for later tasks; there were 36 before, and the 7 B04 routes now pass.
  - `app/core` coverage **100.00%** (481 statements, 176 branches).
  - Contract drift OK; import-linter 6 kept, 0 broken; bandit clean (no `nosec`); pip-audit "No known vulnerabilities found".
- `make check`: 9.1 s wall clock (715 passed), up from 5.8 s. The new unit, adapter and property tests add about 1 s of pytest time; the rest is uv/ruff startup.
- **Contract beyond paths:** `tests/contract/test_b04_responses_match_contract.py` (12 passed).
  - Every B04 response in the flows, including replays and 401/403/422/502, validates against its declared schema, with millisecond UTC times.
  - The contract's request schemas and the code accept and refuse exactly the same bodies and `Idempotency-Key` spellings.
- **Mock over real HTTP:** the mock server ran under uvicorn with keys from `make keys`, driven by `MockTelebirr`. Auth, create order, simulate pay, query (PAID) and refund (SUCCEEDED) all worked.
- **Not run:** the full docker-compose stack (`make dev`). No golden CSV changes.

## Reviews

All four reviewers ran.

**Fixed:**

| Reviewer | Finding | Fix |
|---|---|---|
| ledger-money **HIGH** | `TOPUP_CREDIT` was exempt whatever it pointed at, so money could be minted with TOPUP OFF and then returned to telebirr, and the invariants stayed OK | Trigger: a PAID order of the same user and amount; a unique credit per order; forward-only `topup_orders` |
| ledger-money | A raw refund could "reverse" anything; `wallets` could be edited with no ledger row | Reversal-mirror trigger; `wallets_follow_ledger` trigger |
| ledger-money | `debit()` accepted spend types, skipping limits and the savepoint | `debit()` refuses them; only `spend()` books them |
| ledger-money / concurrency | Free tokens went to users on old consent versions; the cap could race across overlapping runs | Current version only; advisory lock per run; today's grantees skipped |
| ledger-money | The limits audit had no previous values; the seed turned on TOPUP | `previous` + `maturedRaiseApplied`; seed turns on PAID_BIDDING only |
| concurrency #1 | `users … FOR UPDATE` blocked FK checks from join/bid child inserts | `FOR NO KEY UPDATE` (also on the session and token rows) |
| concurrency #2 | An audit failure rolled back the reuse revocation, so a stolen family stayed alive | Revoke and commit first, audit in a second transaction |
| concurrency #3 / contract #2 | The same key raced on two routes → 500 | `ON CONFLICT DO NOTHING` → 422 |
| concurrency #4 | A `lock_timeout` became 500 | 503 + `Retry-After` (contract convention) |
| concurrency #5 | Refresh read `now` before its locks | Read after the locks |
| concurrency #9/#10 | The race tests didn't force the race; no properties | Forced lock-gated race; Hypothesis properties for limits and breaks |
| security M1 | The 500 path logged exception messages, and uvicorn re-logged them unredacted | `UnhandledErrorMiddleware` (no re-raise, safe fields only); Sentry drops messages; test with a forced 500 |
| security M2 | Production allowed a plain-http telebirr base URL | Explicit https required |
| security M3 | No-op limit/break writes took the global audit lock | Write and audit only on a change |
| security L1–L4, L6–L9, L11–L13, L15 | Over-redacted session id; no KYC redaction keys; a 400 looked like a bad code; real mode gave 500; no absolute session lifetime; cacheable responses; token reprs; JWT `typ` and strict audience; `hide_parameters` untested; unbounded TTLs; staging unguarded; mock mounted every key on 0.0.0.0 | All fixed, with tests |
| contract #1 | Clients couldn't learn the current consent version | `Me.currentConsentVersion` / `consentRequired` + convention |
| contract #3–#5, #7–#14 | Undeclared statuses, looser request schemas, version bump, snake_case accepted, key format, replay rules, `excludedUntil` meaning, `/live/ticket` exemption, error text, ms checks, required fields | Contract 0.2.0 + strict inputs + contract tests |
| contract #6 | Drift only compares paths | B04 covered by request and response agreement tests; general tool → follow-up |

## Deviations from the plan

- **Contract 0.2.0, not 0.1.3.** The reviews tightened request schemas, which the README rule counts as breaking. The `Me` fields were added.
- **Migration 0002 does more than ADR-009:** four guards on the ungated paths (money review HIGH and MEDIUMs), with no ADR change. ADR-009's "never gated" list still holds; those paths now just have to be real.
- **`wallet.debit()` no longer accepts BID_DEBIT / ENTRY_FEE_DEBIT.** B03 tests now use the return debit for `debit()` mechanics and `spend()` for spend types.
- **Plan D9 was incomplete.** B04 writers also lock the `users` row, not only `user_limits`. It's now `FOR NO KEY UPDATE`, so join/bid inserts are never blocked by it.
- **New behaviour:**
  - a 30-day absolute session lifetime.
  - reuse audit in its own transaction.
  - 503 on lock timeouts.
  - `Cache-Control: no-store`.
  - staging guards.
  - `TelebirrUnavailable` from the real adapter instead of `NotImplementedError`.
- **Test files:** `test_refresh_concurrency.py` and `test_first_login_race.py` became `tests/concurrency/test_auth_concurrency.py`. New: `test_money_guards.py`, `test_review_fixes.py`, `tests/property/test_limits_breaks_props.py`.

## Decisions (settled 21 Nov 2026)

You asked me to choose what's best for the project. Each decision is written where the task that does the work will read it.

| # | Decision | Why | Recorded in |
|---|---|---|---|
| 1 | **`ADMIN_ADJUSTMENT` needs a two-admin approval, enforced in the DB.** B07 adds the trigger in the migration that creates approval records: same user and amount, two different admins, one entry per approval. Until then no code inserts one. | It fails closed in the database like the other money guards (rule 9). A separate DB role would still trust whatever admin path holds it. Nothing creates an adjustment before B07, so there's no gap in the meantime. | ADR-009 amendment; B07 spec (scope, criterion 6); B12 launch blockers |
| 2 | **Rate limits on `/auth/*` and `/me/*` writes: yes, built in B06 with its Redis limiter.** A generous per-IP limit plus a per-process cap on telebirr exchanges in flight for login, per session for refresh, per user for `/me` writes. Redis down falls back to a per-process limit. **B12 launch blocker**, together with `--forwarded-allow-ips` and an ingress body-size limit. | Security M4: fine to merge without them, not to go public. Per-IP limits alone would block carrier-NAT bursts, hence generous ones plus the in-flight cap. | B06 spec (scope, criterion 6); B12 spec (scope, criterion 4) |
| 3 | **Audit stays synchronous; no outbox-based audit in B07.** B12's load test adds a signup burst (50 new users/s for 5 min during a live drop). If the audit lock is the bottleneck, the gap plan moves consent and reuse audits to the outbox. | The audit row commits with the change it records. The lock is held only from the audit insert to commit. Consent happens once per user per version. Overflow is already a safe 503 + `Retry-After`. An outbox writer would add a second chain writer and a window in which a committed change has no audit row. | B07 spec; B12 spec (scope, criterion 4) |
| 4 | **Join and bid don't lock `user_limits` (plan D9).** The CLAUDE.md / TDD §5.2 lock order stays as it is. | A lowered limit can already be below today's spend, so a charge in flight when the limit drops is the same as one that committed just before it. The only visible effect is that the `PUT` response can miss that one charge, and the next `/me` shows it. A share lock would write to the row on every bid, add a lock to the hot path and tie drop locks to the global audit lock (concurrency review #6). | B05 and B06 specs; `app/modules/limits/README.md` |

## Follow-ups

- **B05/B06:**
  - Call `limits.assert_can_play` in join and bid, and assert `ON_BREAK` at the endpoints.
  - Consider parity triggers: `require_feature_flag('PAID_BIDDING_ENABLED')` on `bids WHERE paid_with='BALANCE'` and on `registrations WHERE entry_fee_santim > 0`.
  - The shared Redis rate limiter, also covering `/auth/*` and `/me/*` writes (decision 2, now B06 criterion 6).
  - No lock on `user_limits` in join/bid (decision 4).
  - Add new write routes to `ConsentedUserDep`; the meta test enforces it.
- **B07:** free-token restores (`grant_day` NULL) must respect the 3-held cap under the grant lock; the `ADMIN_ADJUSTMENT` approval trigger (decision 1, now B07 criterion 6). Audit stays synchronous (decision 3).
- **B08:**
  - The gateway needs only `load_jwt_keys(None, public)`.
  - Give WS tickets their own `typ`.
  - Make production key requirements per component (security L5).
- **B09:**
  - Compare the notify amount with the stored order.
  - Check `notifyTime` freshness and cap the body size before `json.loads`.
  - Never check `TOPUP_ENABLED` on the credit path.
  - The `topup_orders` forward-only trigger already allows a late PAID.
- **B12 / ops:**
  - A request-body size limit at the ingress.
  - Trusted proxy settings.
  - A documented ops override for a 6-month self-exclusion set with a stolen token.
- **Auth:** logout and "sign out other sessions" (contract); accepting the previous JWT key during rotation.
- **Contract tooling:** extend `tools/contract_drift.py` to compare declared statuses, headers and request bodies for every operation (B04 has tests for its own). FastAPI's generated 422 schema still says `HTTPValidationError`, but nothing reads it.
- **Retention:** purge `refresh_tokens` and `auth_sessions` after expiry (migrator job), like `idempotency_keys`.
