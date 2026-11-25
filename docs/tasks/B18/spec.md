# B18 — Config, CORS, server time (paid bids only moved to B18a)

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Plan gate 25 Nov 2026 (the owner, through `/pm`): **split** (G1) — this task is part A (`/config`, CORS, `X-Server-Time`, the 001/006 tidy, B17's drift-CLI test, contract 0.13.1); paid bids only (018) moved to B18a. G2–G6 in `plan.md` §1.
**Depends on:** B17
**Blocks:** the phone demo (a phone browser can't reach the API without CORS)
**Read first:** `docs/v2-joint-plan.md` §5 (B18), Appendix A1, A6; drop-frontend requests 006, 009, 010, 018;
`app/shared/config.py`, `app/entrypoints/`, ADR-009, ADR-017

## Goal
The app reads one public `/config`, reaches the API from another origin, and reads the server's clock and
`Retry-After` on every response. Free bids can never come back.

## Scope
- `GET /config` (Appendix A1): public, `Cache-Control: public, max-age=60`, ETag; values from settings and the
  server-side flags (`flags.saferPlay` from the safer-play setting); the default drop terms validated at startup
  with the admin guardrails.
- CORS middleware: an origin allowlist from settings, `Access-Control-Expose-Headers: Retry-After, X-Server-Time`.
- `X-Server-Time` (epoch ms) on every response.
- Paid bids only (018): free-token fields deprecated and always 0 / BALANCE; `useFreeToken` optional and ignored;
  the admin flags route refuses to turn `FREE_TOKENS_ENABLED` on (O36).
- Tidy: shared `Unauthenticated` / `ConsentRequired` responses (001), `$defs/base.type` (006).

## Gates
`make verify`; contract-keeper, security-privacy (CORS allowlist, nothing personal in `/config`).
