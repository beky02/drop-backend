# Contract changelog

## 0.2.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). The B04 endpoints are new to the implementation, but the
request schemas below are stricter than 0.1.2 described them. **Frontend:** regenerate types, then check the
items marked **Frontend**. (A 0.1.3 draft existed only on the B04 branch; this entry replaces it.)

- **Breaking:** request bodies are exact. `additionalProperties: false` now applies to `/auth/telebirr`,
  `/auth/refresh`, `/me/consent`, `/me/limits`, `/me/break` and `PreferencesPatch`. Unknown fields, `null`,
  wrong JSON types (`"100"`, `1` for a boolean) and snake_case names → 422 `VALIDATION`. `authCode` and
  `refreshToken` are 1–512 characters; the consent `version` is 1–64.
- **Breaking:** `PUT /me/limits` takes at least one field, with maxima 30000 / 200000 (the defaults are the
  maximums). Lowering applies at once; raising back up to the default waits 24 h (one shared
  `pendingEffectiveAt`). **Frontend:** cap the limit inputs at ETB 300 / ETB 2,000.
- **Breaking:** `POST /me/consent` needs `version` = `Me.currentConsentVersion`, else 422.
- **Breaking:** `Idempotency-Key` must be a UUID in the standard hyphenated form (`pattern` added). It is
  required on every state-changing POST/PUT/PATCH/DELETE except `/auth/*` and webhooks.
- Additive: `ErrorCode.AGE_RESTRICTED` (403 on `POST /auth/telebirr`). The telebirr DOB is under 18, or there is
  no DOB and the KYC level is below 2; no account is created. `FORBIDDEN` there means suspended or closed.
  **Frontend:** handle the new value in exhaustive switches; show the 18+ screen.
- Additive: `Me.consentRequired` and `Me.currentConsentVersion` (required). The mini-app ships the rules for
  one version; if `currentConsentVersion` differs from it, reload. The server only bumps the version after
  that frontend is live. **Frontend:** use these, not `consentVersion`, to decide on the consent screen.
- Tightened: `Me.displayName` and `Me.excludedUntil`, and `Limits.pending*`, are now required (they were
  always sent, possibly `null`). `breakUntil` covers breaks and the 6-month self-exclusion (409 `ON_BREAK`).
  `excludedUntil` covers ops-set exclusions only (409 `EXCLUDED`).
- Responses now declared:
  - `/auth/telebirr`: 401, 403, 422, 502.
  - `/auth/refresh`: 401, 422.
  - `/me`: 401, 403.
  - `/me/consent`: 401, 403, 422.
  - `/me/preferences`, `/me/limits`, `/me/break`: 401, 403, 422.
- Conventions (`info.description`):
  - **Consent gate:** 403 `CONSENT_REQUIRED` on every authenticated write except `POST /me/consent` and
    `POST /live/ticket`.
  - **Idempotency-Key replay:** the same key with the same request returns the stored response; a different
    request → 422. The replay check runs after the session and consent checks, and only successes are
    stored.
  - **Sessions:** the refresh token travels in the JSON body and is single-use. Reusing one revokes the
    session, including its live access tokens; sessions end 30 days after login. **Frontend:** refresh
    single-flight, never retry a refresh with the same token, and on any refresh 401 (or a lost response)
    log in again with `POST /auth/telebirr`.
  - **503 `INTERNAL` + `Retry-After`** when the server is briefly busy. Nothing changed; retry with the same
    key.
  - `Cache-Control: no-store` on `/auth/*` and `/me*`.

## 0.1.2 — 2026-11-21
- Docs only (no schema change): `Wallet.balanceCapSantim` caps **new money** only. Refund and reversal credits (`ENTRY_FEE_REFUND`, `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`, `RETURN_REVERSAL`) may push `balanceSantim` above it, up to ETB 2,000 (B03 plan K1). **Frontend:** don't assume `balanceSantim <= balanceCapSantim`; clamp progress bars and treat negative top-up room as 0.

## 0.1.1 — 2026-11-20
- Additive: `ErrorCode` gains `INTERNAL` (status 500) so unhandled server errors still return a valid problem+json body. **Frontend:** after regenerating types, any exhaustive `switch` / `Record<ErrorCode, …>` (e.g. the i18n error map) fails type-check until it handles `INTERNAL`; map it to the generic "something went wrong" state.
- Additive: `Problem.errors` (VALIDATION only): `[{loc, msg, type}]` naming the fields that failed. Inputs are never echoed back.
- Note: operations don't declare `500`/`default` responses yet; any operation may return a `Problem` with `INTERNAL`. Declaring `default` on every operation is tracked as a follow-up.

## 0.1.0 — 2026-11-19
- Initial contract from TDD v1.2: auth, me, drops, registrations (entry fee), bids, wallet/top-ups/returns, awards/claims, live ticket, public log + daily hash, telebirr webhooks, admin drops/claims.
- WS schema: snapshot, registered, started, bid, phase.soon, paused, resumed, closed, cancelled, you, pong; client sub/unsub/ping.
- Golden CSVs: clock, phase, fee ladder, ladder validation (step ≤ 1.7×), limits, refund allocation, hash chain.
