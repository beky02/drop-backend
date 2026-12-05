# modules/client_config

`GET /config`: what the app reads at boot (B18, contract 0.13.1 `Config`, joint plan A1). Public and the same
for everyone: no session, nothing personal, no time. Import `app.modules.client_config.interface` only.

- **Values:** the process's settings (`app/shared/config.py`, the B18 block: consent version and links, support,
  hosts, `minAppBuild`, the OTP numbers B16 enforces, the bid ceiling and ping interval B21 enforces, the default
  drop terms, B33's `display`: `LAUNCH_MODE` and `MIN_PLAYERS_TO_SHOW`, false and 50 by default) and two feature flags (`TOPUP_ENABLED`, `PAID_BIDDING_ENABLED`) through the flags' 5 s cache.
  `flags.saferPlay` is the `SAFER_PLAY_ENABLED` setting (G2: only this route reads it until B20). `handle` and
  `claimName` are `core.text_rules` (B16c and B23 enforce them). Where `otpLogin`, `telebirrLogin` and
  `money.demo` come from: `service.py`.
- **Checked at start-up** (`Settings`): the default drop terms (five phases, Last call last: B26a) pass today's admin guardrails without `maxDurationS`
  (`core.fees`, `core.schedule.validate_phases(…, None)`, `validate_phase_kinds`); staging and production refuse
  the dev placeholders.
- **Caching:** canonical JSON, a strong ETag (SHA-256), `If-None-Match` → 304. `Cache-Control: public,
  max-age=60` and `Vary: Origin` come from the API's response-headers middleware (`no-store` on errors).
- `flags` only drive what the app shows: a write a flag refuses answers 409 `FLAG_OFF` whatever this says.
