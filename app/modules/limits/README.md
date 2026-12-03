# modules/limits

Daily/monthly spend limits (Africa/Addis_Ababa), raise-after-24h, breaks; spend counters. Owns
`user_limits` and `spend_counters`.
**Task:** B03 (counters) / B04 (settings API, breaks, play gate) / B20c (safer play off) · **Status:** done.
Import `app.modules.limits.interface` only.

- **Safer play off** (B20c, ADR-021 §3): `SAFER_PLAY_ENABLED`, a deployment setting (default off in phase 1).
  The routers read it (`settings_of(request)`) and pass it down as `safer_play` (default True below them, the
  protective side: the top-up's `assert_can_play` keeps `ON_BREAK` that way). Off: `charge_counters` charges
  the same and judges nothing (never `LIMIT_REACHED_*`); `assert_can_play` / `BidLimits.check_play` answer
  `EXCLUDED` only; `PUT /me/limits` and `POST /me/break` take the key's lock, replay a stored response, else
  answer 409 `FLAG_OFF` without `lock_limits` (no `user_limits` row is created). `/me`'s limits view is unchanged.

- `charge_counters(conn, user_id, amount, now, *, limits=None, safer_play=True) -> SpendSnapshot`. Runs inside the caller's transaction, after the wallet lock. `wallet.spend` is the only caller.
  - B06: one statement creates or locks the `D:YYYY-MM-DD` and `M:YYYY-MM` rows (in that order) **and** adds `amount`.
  - Then `core.limits.limit_check` judges the pre-charge values (after − amount).
  - On a breach it gives the charge back (same transaction, same locks), then raises `LIMIT_REACHED_DAILY` / `LIMIT_REACHED_MONTHLY` (409): nothing is charged even if the caller catches it and commits (rows it created stay at 0; a rolled-back caller leaves none).
  - `limits`: effective limits the caller already read (the bid path); else they are read here.
  - `now` must be `db_now(conn)`.
- **B06:** `read_for_bid(conn, user_id) -> BidLimits` reads every `user_limits` column once, unlocked, inside the bid transaction after the registration lock. `BidLimits.check_play(now)` is the play gate at the bid's `now`; `BidLimits.effective(now)` gives the limits for `charge_counters`. `spent_now(conn, user_id, now)` gives today's and this month's spend, for a token bid's `you`.
- `effective_limits(conn, user_id, now)`: `user_limits` (defaults ETB 300/day and ETB 2,000/month if there is no row). A pending raise counts once `pending_effective_at <= now` (`core.limits.settle`).
- **B04:**
  - `PUT /me/limits` (consent-gated, Idempotency-Key) → `change_limits`, which runs `core.limits.apply_limit_change`.
    - Lower or equal: now, and it cancels that dimension's pending raise.
    - Higher: pending for 24 h. One shared `pending_effective_at`, so a new raise restarts it, unless the new value is ≤ the raise already pending.
    - The maximums are the defaults (plan D2).
    - Audited.
  - `POST /me/break {24h|7d|30d|6m}` → `take_break`. `break_until = max(current, now + duration)`, where `6m` = 6 calendar months in Addis time (plan D6). Audited.
  - `limits_view(conn, user_id, now)`: what `/me` and `PUT` return. Live limits (a matured raise folded in, not written), the pending raise, today's and this month's spend, and `breakUntil` / `excludedUntil` while in the future.
  - `assert_can_play(conn, user_id, now, *, safer_play=True)`: **the B05 join hook**. 409 `EXCLUDED` (checked first), then 409 `ON_BREAK` with `breakUntil`. Bids use `read_for_bid` + `check_play` (the same rule).
  - `restricted_user_ids(conn, ids, now)`: who is on a break or excluded, whatever the safer-play setting says
    (B20c plan D2, the owner): the free-token grant, B10 marketing, and since B22c the T−15 reminder (queued and
    sent), DROP_STARTING and OUTBID.
- **Audit:** a write that changes nothing (the same limits again, a shorter break) writes no row and takes no global audit lock (security review M3). `limits.changed` carries the previous state and whether a matured raise was folded in.
- **Locking (plan D9, settled by B04 decision 4):** settings writers lock `user_limits FOR UPDATE` (the row is created first) and nothing else, plus audit last. `assert_can_play`, `charge_counters` and the views read `user_limits` without a lock, and **join/bid never lock it**, so the CLAUDE.md lock order is unchanged.
  - A limit lowered while a charge is in flight applies to the next charge.
  - That's safe because a lowered limit may already be below today's spend.
  - The only visible effect is that the `PUT` response can miss that one charge; the next `/me` shows it.
- `excluded_until` is for ops-imposed exclusions. No B04 endpoint sets it.
- **Refunds give the room back** (B03 K7, settled by B07 plan D4): `give_back_counters(conn, user_id, amount,
  charged_at)` takes a refunded charge back off the Addis day and month it was charged to (`charged_at` = the
  `now` the charge used: a bid's `accepted_at`, a registration's `registered_at`), floored at 0, after the wallet
  lock. Only `wallet.refund_spend` calls it (the cancel; the old gate's postpone did until B25a, and since B25d the
  database refuses an `ENTRY_FEE_REFUND` or a `DROP_CANCEL_REFUND` for any drop that isn't CANCELLED). `/me` today's spend goes down after a refund.

- `give_back_counters` logs `limits.give_back_clipped` (user id and periods) when a counter held less than the
  refund and was floored at 0 (money review).
