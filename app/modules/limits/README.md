# modules/limits

Daily/monthly spend limits (Africa/Addis_Ababa), raise-after-24h, breaks; spend counters.
**Task:** B03 (counters) / B04 (settings API, breaks, exclusion) · **Status:** counters done.

Import `app.modules.limits.interface` only.

- `charge_counters(conn, user_id, amount, now) -> SpendSnapshot`: inside the caller's transaction, after the
  wallet lock. Locks the `D:YYYY-MM-DD` and `M:YYYY-MM` rows (in that order), applies
  `core.limits.limit_check` to the pre-charge values, then adds `amount`. Raises
  `LIMIT_REACHED_DAILY` / `LIMIT_REACHED_MONTHLY` (409); the rolled-back transaction leaves nothing behind.
  `now` must be `db_now(conn)`.
- `effective_limits(conn, user_id, now)`: `user_limits` (defaults ETB 300/day, ETB 2,000/month if no row);
  a pending raise counts once `pending_effective_at <= now`.
- Not decided yet (plan K7, B07): whether refunds give counter room back. `charge_counters` only adds.
