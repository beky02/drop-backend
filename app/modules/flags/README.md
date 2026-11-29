# modules/flags

Feature flags from `feature_flags`. They default to OFF; a missing row counts as OFF.
**Task:** B03/B04 · **Status:** read side done. Writes (two approvals + clearance ref) come with the admin
task. Import `app.modules.flags.interface` only.

- `FlagKey`, `is_enabled(conn, key)` and `require(conn, key)` (409 `FLAG_OFF`). These read the committed row in the caller's transaction. A 5 s cache for hot-path pre-checks arrives with B06.
- **ADR-009:** the paid flags are also enforced **in the database** (migration 0002 `require_feature_flag()` triggers):
  - `BID_DEBIT` / `ENTRY_FEE_DEBIT` need `PAID_BIDDING_ENABLED`.
  - New `topup_orders` need `TOPUP_ENABLED`. B09 also reads it uncached when a retry would hand out a payment
    payload for an existing order. Crediting, refunding and returning never read it.
  - Refunds, reversals, admin adjustments and `TOPUP_CREDIT` are never gated.
- **The production guard** (B20d, ADR-021 §4) isn't a flag and isn't here: a process in production (fail closed)
  with `SAFER_PLAY_ENABLED` off takes no paid join and no bid, whatever these rows say (`Settings.paid_play_allowed`,
  checked by the join and the bid next to their `PAID_BIDDING_ENABLED` checks). `GET /config` still reports the rows.
  A new reader of `PAID_BIDDING_ENABLED` outside this module and `client_config` fails
  `tests/unit/test_b20d_paid_play_guard.py` until it takes the guard too. The top-up half is B20e.
  - A refusal is SQLSTATE `DRF01`. `wallet` maps it to 409 `FLAG_OFF`, and so do the problem handlers if anything slips through.
- `PRIZE_FULFILLMENT_ENABLED` moves no ETB and stays app-enforced.
- **`FREE_TOKENS_ENABLED` is locked OFF** (B18a, O36: no free bids, ever; ADR-009 amendment): migration 0013's
  `feature_flags_free_tokens_locked` refuses `enabled` for it, even as the migrator; it is not a `FlagKey` (no
  code reads it), `tools/dev_flags.py` refuses it, and 0004's trigger still refuses every `FREE_TOKEN` bid.
- Dev/test: `make flags-on` / `make flags-off` and `tools.dev_flags.set_flags` work as the migrator. They refuse unless both `DROP_ENV` and `deployment.env` are dev/test. Tests start with every flag OFF, and money tests use the `paid_flags_on` fixture.

**B06:** `is_enabled_cached(engine, key)`: the 5 s per-process cache of TDD §11.2, for pre-checks only (a
flag switched ON may still read OFF for 5 s). `clear_cache()` for tests. The money flags are enforced by DB
triggers whatever the cache says (ADR-009).

**Before switching a flag ON outside dev/test:**
- `TOPUP_ENABLED`: B09a, B09b, B09d, B09e, B09f and B09h are merged, the launch blockers in `docs/tasks/B12/spec.md` are
  closed and `RealTelebirr` is built.
- `PAID_BIDDING_ENABLED`: B09c is merged.
