# B04 — Ports, telebirr mock, auth, me, preferences, limits, break

**Depends on:** B01  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Users can "log in from telebirr" locally (mock), accept consent, and manage settings and limits.

## Scope
- `app/shared/ports.py`: `TelebirrPort` (exchange_auth_code, create_order, query_order, refund, verify_notify), `SmsPort`, `PushPort`.
- `adapters/telebirr/mock.py` + `tools/telebirr_mock_server.py` (FastAPI app on :9090): auth code `test-<msisdn>` → user info (name, msisdn, kyc_level, dob); create order returns payload; `POST /simulate/pay/{order}` triggers a signed notify to our webhook; refund endpoint. Mock signs with a test RSA key in `tools/keys/` (dev only).
- `adapters/telebirr/real.py`: interface + RSA-PSS SHA-256 signing helpers and notify verification, behind `TELEBIRR_MODE=real|mock`. Real endpoint URLs/fields are TODOs referencing `docs/telebirr.md`.
- `modules/auth`: `POST /auth/telebirr`, `POST /auth/refresh` (rotation + reuse detection), ES256 JWT; dependency `current_user`; `consentRequired` gate (write APIs return `CONSENT_REQUIRED` until `/me/consent`).
- `modules/users`: upsert on `telebirr_open_id`; unique `handle` generation (`Name_NN`).
- `/me`, `/me/consent`, `/me/preferences`, `/me/limits` (lower now, raise after 24 h), `/me/break`.
- Free tokens: daily grant job (1/day, max 3 held, 30-day expiry) behind `FREE_TOKENS_ENABLED`.
- *Added 21 Nov 2026 (B03 decision 1):* **paid flags enforced in the database**, per
  `docs/decisions/ADR-009-flags-enforced-in-db.md`. New migration `0002_…` with `BEFORE INSERT` triggers:
  `BID_DEBIT` / `ENTRY_FEE_DEBIT` need `PAID_BIDDING_ENABLED`, new `topup_orders` need `TOPUP_ENABLED`;
  refunds, reversals, returns, admin adjustments and `TOPUP_CREDIT` are never gated. Map the trigger's
  SQLSTATE to `FLAG_OFF`. Dev/seed/tests switch flags ON as the migrator (dev-only helper).

## Acceptance criteria
1. Mock auth code → session; `/me` returns masked phone and defaults (`locale=am`, `showMaskedPhone=false`).
2. Write endpoints before consent → 403 `CONSENT_REQUIRED`.
3. Raising a limit sets `pending*` and takes effect only after 24 h (time-travel test); lowering is immediate.
4. Break `24h` → `breakUntil` set; join/bid endpoints later return `ON_BREAK` (assert in B05/B06).
5. Refresh token reuse revokes the family.
6. No PII in logs (test captures logs during auth flow and greps for msisdn).
7. With `PAID_BIDDING_ENABLED` / `TOPUP_ENABLED` OFF, direct app-role inserts of `BID_DEBIT`,
   `ENTRY_FEE_DEBIT` and new `topup_orders` fail (mapped to `FLAG_OFF`), while refunds, returns and the
   `TOPUP_CREDIT` of an existing order still succeed (ADR-009).
