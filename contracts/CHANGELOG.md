# Contract changelog

## 0.1.3 — 2026-11-21
- Additive: `ErrorCode` gains `AGE_RESTRICTED` (403 on `POST /auth/telebirr`): the telebirr KYC date of birth is under 18, or there is none and the KYC level is below 2. No account is created. **Frontend:** handle the new value in exhaustive switches; show the "18+ only" screen. `FORBIDDEN` on the same endpoint means the account is suspended or closed.
- Additive: `POST /auth/telebirr` documents `502` (`INTERNAL`, telebirr unreachable; retry with a fresh auth code). `401`/`403`/`422` responses are now declared on `/me`, `/me/consent`, `/me/preferences`, `/me/limits`, `/me/break`.
- Docs (conventions in `info.description`): the consent gate (403 `CONSENT_REQUIRED` on every authenticated write except `POST /me/consent` until the current version is accepted); Idempotency-Key replay (same key + same request → stored response; different request → 422 `VALIDATION`); sessions (refresh token in the JSON body, single-use; reusing one revokes the session, including live access tokens). **Frontend:** run refreshes single-flight and never retry a refresh with the same token, or the user is logged out.
- `PUT /me/limits`: request now `minProperties: 1`, `additionalProperties: false`, and `maximum` 30000 / 200000 (the defaults are the maximums). Description states the pending-raise rules (one shared `pendingEffectiveAt`).
- `POST /me/consent`: `version` must be the server's current version (else 422). `POST /me/break`: `6m` is the 6-month self-exclusion; a break never shortens an existing one.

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
