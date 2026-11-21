# B06 — Bid transaction — plan

**Branch:** `task/B06` (from `main` 9cdad0b) · **Status:** approved 21 Nov 2026 as written (recommended option for D1–D17).
**Sources:** `spec.md`; TDD §0, §3.3, §4 (`bids`, `bid_attempts`, `free_tokens`, `spend_counters`), §5.1, §5.2,
§5.3 (closer, for the race), §5.4, §6.2 (`bid`, `you`), §8.1, §8.3, §10.1–10.3, §11.2; CLAUDE.md rules 1–11;
ADR-002, ADR-006, ADR-008, ADR-009; B03 invariants; B04 report (decisions 2 and 4); B05 plan and report
(hand-offs, migration 0003 guards); `contracts/openapi.yaml` 0.3.0, `ws-events.schema.json`,
`golden/clock_cases.csv`, `fee_ladder_cases.csv`, `hash_chain_cases.csv`, `limits_cases.csv`.
**No golden CSV changes.** No change to `ws-events.schema.json` (`bid` and `you` already exist).
**No new dependencies:** `redis` (redis-py 5.3, `redis.asyncio`) and `uvicorn` (its `ProxyHeadersMiddleware`)
are already installed.

## 1. Acceptance criteria → tests

DB/API tests are `@pytest.mark.slow` (Testcontainers Postgres 16 + Redis 7) and run in `make verify`. API tests
drive the real app in-process through `httpx.ASGITransport`. "Not charged / writes nothing" means: no new rows in
`bids`, `ledger_entries`, `spend_counters` changes, `free_tokens` unchanged, registration and drop head unchanged,
wallet balance and version unchanged, no outbox row (and, for 429, no `bid_attempts` / `idempotency_keys` row).
Bidders for the load tests are created straight in the DB (user, consent, session, wallet via `TEST_CREDIT`,
registration) with access tokens minted from the test JWT key: 500 logins through the telebirr mock would take
minutes.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | 500 virtual users × random bids on one drop for 60 s → seq contiguous, no user > 10 bids, each BALANCE bid has exactly one ledger debit, spend ≤ ladder total + entry, deadline never decreases | `tests/concurrency/test_bid_soak.py::test_500_users_random_bids_60s_invariants_hold`: 500 tasks through the API, each looping random think time (0.2–2 s) → `POST /bids` with its own idea of `expectedBidNumber` (≈10 % deliberately stale), ≈20 % token bids, ≈5 % users funded below the ladder. Paid entry fee drop; `DROP_SOAK_S` (default 60) for local runs. After the run: `invariants.check_all` → `[]`; and, explicitly: seqs are exactly 1..n; per user `count(bids) ≤ len(ladder)`; every BALANCE bid has exactly one `BID_DEBIT` of its fee and no `BID_DEBIT` lacks a bid; per user entry + Σ bid debits ≤ `max_spend`; `deadline_after` non-decreasing in seq and `drops.deadline_at` = the last one; every 201 ↔ one bid row ↔ one ACCEPTED attempt; every 409 ↔ one REJECTED attempt; one outbox `bid` event per bid, seq 1..n; zero 5xx. Prints the outcome counts per code (into the report). |
| 2 | Bid vs closer race (B07 stub closer): deadline T, bids at T−5 ms all succeed or are TOO_LATE consistently; never both "accepted" and "closed before it" | `tests/concurrency/test_bid_vs_closer.py` with `tests/_closer.py` (the TDD §5.3 close transaction: `FOR UPDATE`, close only if LIVE and `clock_timestamp() >= deadline_at`, `closed_at = deadline_at`, else report the new deadline):<br>• `::test_bids_at_t_minus_5ms_race_the_closer` — 40 rounds, each a fresh LIVE drop with `deadline_at = T` on the DB clock, 20 bidders fired at T−5 ms (scheduled against a measured DB-clock offset) while the closer fires at T. Per round: every 201 has a bid with `accepted_at <` the deadline it saw and `< closed_at`; no bid has `accepted_at >= closed_at`; if the closer closed, `closed_at` = the last bid's `deadline_after` (or T with no bids); every 409 is `TOO_LATE` (with `lateByMs ≥ 0`) or `NOT_LIVE` and has no bid row; the drop is never CLOSED while a later bid exists. Both outcomes (some rounds closed at T, some extended) must occur, else the timing didn't exercise the race and the test fails.<br>• `::test_closer_holds_lock_bids_wait_then_not_live` (deterministic: the closer holds `FOR UPDATE` past T; bids are seen waiting in `pg_locks`; it commits CLOSED → every bid `NOT_LIVE`, nothing charged).<br>• `::test_bid_commits_first_closer_reschedules` (deterministic: a bid at T−5 ms commits; the closer at T sees `clock < deadline_at` and doesn't close).<br>• `::test_bid_after_deadline_before_closer_too_late` (deadline passed, closer not run: `TOO_LATE`, `lateByMs` = now − deadline). |
| 3 | `expectedBidNumber` mismatch → `FEE_CHANGED`, not charged | `tests/integration/test_bids_api.py::test_expected_bid_number_mismatch_fee_changed_not_charged[stale_lower\|ahead]`: 409 `FEE_CHANGED`, not charged, one REJECTED attempt with reason `FEE_CHANGED`; a same-key retry returns the same 409. `tests/unit/core/test_bidding.py::test_fee_changed_*`. |
| 4 | Leader bidding again → `ALREADY_LEADING` | `test_bids_api.py::test_leader_bidding_again_already_leading`: A bids (201), A bids again with the right number → 409 `ALREADY_LEADING`, not charged; B bids, then A's next bid is accepted. `test_bidding.py::test_already_leading_*`. |
| 5 | p95 transaction time < 5 ms on a laptop at 200 bids/s (report numbers) | `tests/concurrency/test_bid_perf.py::test_bid_tx_p95_under_5ms_at_200_per_s`: 30 s of paced arrivals (Poisson, mean 200/s) straight into the service layer (one `tx()` per bid, no HTTP or auth), 1,000 funded bidders on one drop. **Transaction time = BEGIN → COMMIT returned, lock wait included.** Asserts p95 < 5 ms and writes `build/bid_perf.json`: p50/p95/p99/max of the tx time, of the drop-lock hold time (lock acquired → commit) and of the lock wait, the achieved rate, rejections, and the baseline round trip (`SELECT 1` p50) so the numbers can be read on another machine. `::test_bid_http_p95_reported` adds the in-process HTTP p95 (reported, asserted only against TDD's 150 ms). |
| 6 | Rate limits: over each limit → 429 `RATE_LIMITED` + `Retry-After`, writes nothing; another IP/session/user unaffected; a forwarded header from an untrusted peer doesn't change the key; with Redis stopped, the fallback still limits | `tests/integration/test_rate_limits.py`:<br>• `::test_over_limit_429_writes_nothing[bid_same_drop\|bid_user_cap\|login_ip\|refresh_ip\|refresh_session\|me_consent\|me_preferences\|me_limits\|me_break\|join\|leave]` (limits set low in the test settings; the 429 is problem+json with an integer `Retry-After` ≥ 1; row counts before/after equal; a refused refresh token still works afterwards).<br>• `::test_login_in_flight_cap_503_retry_after` (the telebirr mock is held; cap+1 concurrent logins → the extra one gets 503 `INTERNAL` + `Retry-After`, and the mock saw only `cap` exchanges).<br>• `::test_other_subject_unaffected[ip\|session\|user\|drop]`.<br>• `::test_untrusted_peer_forwarded_header_ignored` and `::test_trusted_proxy_forwarded_header_used` (`TRUSTED_PROXY_IPS` set; ASGI peer trusted vs untrusted; right-most untrusted address wins).<br>• `::test_bid_same_key_retry_passes_the_bid_limit` (a timeout retry replays instead of 429).<br>• `::test_redis_stopped_fallback_still_limits` (a dedicated Redis container is stopped mid-test: no 5xx, and the in-memory fallback still answers 429 over the limit) and `::test_redis_unreachable_from_start_limits`.<br>`tests/unit/test_ratelimit.py`: fixed window, `Retry-After` rounding up, same-key pass for bids, fallback circuit (one Redis timeout, then 1 s without Redis), memory bound, settings parsing and the staging/production guards. |

**Spec scope beyond the six criteria**

| Scope item | Test(s) |
|---|---|
| Pre-checks before the tx: JWT/consent, flags (5 s cache), rate limit, cached final status | `test_bids_api.py::test_bid_before_consent_403`, `::test_paid_bid_flag_off_409[precheck]`, `::test_token_bid_flag_off_409`, `::test_closed_drop_rejected_without_the_lock` (after one `NOT_LIVE` on a CLOSED drop, the next bid answers while a side transaction holds the drop `FOR UPDATE`) |
| Every reject code of the contract, in TDD order | `test_bids_api.py`: `::test_not_live[SCHEDULED\|PAUSED\|CLOSED\|AWARDED\|NO_WINNER\|CANCELLED]`, `::test_too_late_late_by_ms`, `::test_not_registered_spectator`, `::test_not_registered_refunded`, `::test_no_bids_left` (3-fee ladder → the 4th), `::test_insufficient_funds_shortfall_not_charged`, `::test_limit_reached_daily` / `_monthly` (rows from `limits_cases.csv`), `::test_excluded_checked_before_on_break`, `::test_on_break_has_break_until` (closes B04 criterion 4 for bids), `::test_flag_off_between_precheck_and_debit_db_refuses` (ADR-009 trigger → `FLAG_OFF`, nothing written), `::test_unknown_or_draft_drop_404`, `::test_body_not_exact_422[*]`. Order: `tests/unit/core/test_bidding.py` (every pair of failing conditions answers the earlier code). |
| Locked tx exactly as TDD §5.2, `core.clock.new_deadline` on the DB clock | `test_bids_api.py::test_accepted_bid_writes_everything` (bid row, `BID_DEBIT`, day/month counters, `bids_used`/`spent_santim`, drop head `last_seq`/leader/`deadline_at`/`last_bid_hash`, ACCEPTED attempt, outbox `bid`), `::test_deadline_reset_follows_the_phase` (bids before and after a phase boundary; never shorter), `::test_deadline_capped_at_safety_stop` |
| Lock order drop → registration → free token / wallet → spend_counters; no `user_limits` lock (B04 decision 4) | `tests/concurrency/test_bid_concurrency.py::test_bid_not_blocked_by_user_limits_lock`, `::test_bids_take_locks_in_order` (each step paused in turn with a side transaction holding the next row; `pg_locks` shows what the bid holds), `::test_many_bidders_one_drop_seq_contiguous` (100 users at once) |
| Hash chain: `bids.hash = core.hashchain.hn(...)`, `drops.last_bid_hash` updated | `test_bids_api.py::test_hash_chain_links_genesis_and_previous` (recomputed with `core.hashchain` from the stored rows), `::test_genesis_filled_on_first_bid_when_missing` (D6); the `bid_hash_chain` invariant after every multi-bid test |
| Outbox `bid` + private `you` (bidder and previous leader) | `test_bids_api.py::test_bid_event_payload_matches_ws_schema` (with `serverTime` added, as B08 will), `::test_you_events_for_bidder_and_previous_leader` (topic `user.<id>`; both validate against WS `you`; bidder `isLeader: true`, previous leader `false`), `::test_phone_mask_only_if_opted_in` |
| Rejections in `bid_attempts`, their own small tx; `TOO_LATE` has `lateByMs` | `::test_rejection_recorded_with_reason_and_times` (`received_at ≤ decided_at`, reason, no `bid_id`), `test_bid_concurrency.py::test_rejection_recorded_after_drop_lock_released` (the attempt insert doesn't wait for the drop row) |
| Idempotency: a replay returns the stored response | `test_bids_api.py::test_same_key_replays_201_same_body`, `::test_same_key_replays_stored_409`, `::test_same_key_different_body_422`, `::test_same_key_other_drop_422`; `test_bid_concurrency.py::test_same_key_concurrent_one_bid` (both answer the same 201), `::test_same_key_two_drops_concurrent_one_bid` (one 201, one 422, one debit) |
| Free tokens (B04 module, used here) | `::test_free_token_bid` (token used with `used_bid_id`, no ledger entry, no counters, `spent_santim` unchanged, fee recorded), `::test_token_requested_none_usable_falls_back_to_balance`, `::test_expired_or_voided_token_not_used`; `test_bid_concurrency.py::test_two_token_bids_one_token` (`SKIP LOCKED`) |
| From B05 (0003): counters only grow, ladder frozen | covered by the 0003 guards; `test_bids_api.py::test_fee_is_the_frozen_ladder_fee` (`bid_fee_wrong` invariant clean) |
| Contract beyond path drift | `tests/contract/test_b06_responses_match_contract.py`: every bid response in these flows (201, replays, 401/403/404/409/422/429/503) and every rate-limited route's 429/503 validates against its declared schema, ms UTC times, problem+json, the code is one the status lists, `Retry-After` present where declared; `BidRequest` accepts and refuses the same bodies as the code |
| Migration 0004 | `tests/integration/test_migrations.py` (up/down from empty, round trip, column set), `tests/integration/test_b06_db_guards.py` (attempt columns, the FREE_TOKEN flag trigger, append-only still holds) |
| No PII in logs (rule 11) | `tests/integration/test_no_pii_in_logs.py::test_b06_flows_log_no_pii` (bids incl. rejections, rate-limited routes, Redis-down warnings, at DEBUG: no MSISDN spelling, name, token, IP or Redis key) |
| Core logic, tests first | `tests/unit/core/test_bidding.py`, `tests/property/test_bidding_props.py` (random bid streams through `check_bid` + `new_deadline`: accepted ⇒ registered, not leader, `now < deadline`, `bid_no ≤ len(ladder)`; per-user bids ≤ ladder length; spend ≤ ladder total; deadline never decreases; the winner is the last accepted bid) |

## 2. Files

### 2.1 Contract first (`contracts/openapi.yaml` 0.3.0 → **0.4.0**, CHANGELOG with **Frontend** notes) — D14

Committed before any code.
- `POST /drops/{dropId}/bids`:
  - declare 401, 403 (`CONSENT_REQUIRED | FORBIDDEN`), 404 (`NOT_FOUND`), 422 (`VALIDATION`), 429 (`RATE_LIMITED`,
    `Retry-After` header), 503 (`INTERNAL`, `Retry-After`);
  - 409: the codes in decision order, and which carry `lateByMs` / `shortfallSantim` / `breakUntil`;
  - the idempotency rule for bids (D1): "a bid's first decision is final: a retry with the same key returns the
    stored 201 or 409 (same status and body). 401/403/404/422/429/503 are never stored. Use a new key per tap;
    reuse it only to retry a request whose answer you didn't get";
  - `useFreeToken: true` with no usable token falls back to balance (D5); token bids don't count toward the
    spend limits and `balanceAfterSantim` is then the unchanged balance;
  - `BidRequest`: `additionalProperties: false` (the global convention already says so).
- 429 `RATE_LIMITED` + `Retry-After` on `/auth/telebirr`, `/auth/refresh`, `/me/consent`, `/me/preferences`,
  `/me/limits`, `/me/break`, `POST`/`DELETE /drops/{dropId}/registrations`. `/auth/telebirr` also 503 + `Retry-After`
  (too many telebirr exchanges in flight; the auth code was not used).
- Conventions: a **Rate limits** paragraph (429 + `Retry-After` seconds; nothing was changed; retry after it with
  the same key). Sessions paragraph: a refresh answered 429 or 503 did **not** use the token, so retry it once
  after `Retry-After` (D13).
- `components.headers.RetryAfter` (integer seconds) reused by every 429/503.
- `info.version` 0.4.0 in the contract and `create_app`.

### 2.2 Migration `0004_bids` (0001–0003 untouched)

- `bid_attempts`: add `request_hash bytea`, `status_code smallint CHECK (status_code BETWEEN 200 AND 599)`,
  `response_json jsonb` (D3). `CHECK ((request_hash IS NULL) = (status_code IS NULL) AND (status_code IS NULL) =
  (response_json IS NULL))`; the app always writes all three. Still append-only.
- `bids_free_token_flag`: `BEFORE INSERT ON bids WHEN (NEW.paid_with = 'FREE_TOKEN') EXECUTE FUNCTION
  require_feature_flag('FREE_TOKENS_ENABLED')` (D5; ADR-009 amendment). BALANCE bids are already covered: they need a
  `BID_DEBIT`, which the 0002 trigger gates.
- Index `bid_attempts (drop_id, decided_at)` for support lookups and B12 dashboards (rejections per drop).
- Downgrade drops all three. Same rules as 0002/0003 (statements one by one, pinned `search_path`).

### 2.3 `app/core` (tests first; stays at 100 % coverage)

- New `app/core/bidding.py`, pure:
  - `check_drop(status, now_ms, deadline_ms, leader_is_me) -> "OK" | "NOT_LIVE" | "TOO_LATE" | "ALREADY_LEADING"`
  - `check_member(registered, bids_used, ladder, expected_bid_number) -> BidSlot(bid_number, fee) | "NOT_REGISTERED"
    | "NO_BIDS_LEFT" | "FEE_CHANGED"`
  - `late_by_ms(now_ms, deadline_ms)` (≥ 0)
  - `FINAL_STATUSES` (CLOSED, AWARDED, NO_WINNER, FULFILLED, FORFEITED, CANCELLED: never LIVE again; D9)
- Uses `core.fees.next_fee`, `core.clock.new_deadline`/`phase_index`, `core.hashchain.hn`/`h0`/`iso_ms` unchanged.
- Tests: `tests/unit/core/test_bidding.py`, `tests/property/test_bidding_props.py`.

### 2.4 `app/shared`

- `ratelimit.py` (new): `RateLimiter` (Redis fixed window via one Lua script: `INCR` + `PEXPIRE` on the first hit,
  returns count and PTTL; the bid interval via `SET key <idempotency key> PX 700 NX`, where an existing value equal
  to this request's key passes), per-process in-memory fallback with the same semantics (bounded, expired entries
  swept), Redis op timeout 100 ms and a 1 s circuit after an error, `Policy` (count, window), `RateLimited` →
  `ProblemError(RATE_LIMITED, 429, retry_after=ceil(ms/1000))`. Subjects are hashed into the key (no raw IP or id
  in Redis or logs). FastAPI dependency factory `rate_limit(policy_name, subject)`. `InFlightCap` (non-blocking
  counter; over the cap → 503 `INTERNAL` + `Retry-After: 1`).
- `outbox.py`: topic `user.<user_id>` → channel `user:<user_id>` (private events, TDD §5.4).
- `config.py`: the limit settings (table in §3.4), `redis_op_timeout_ms` (100), `trusted_proxy_ips` (list; default
  `["127.0.0.1"]`; must be set explicitly in staging/production), `telebirr_max_in_flight` (64). Validation:
  positive counts/windows; `TRUSTED_PROXY_IPS` explicit outside dev/test.

### 2.5 Modules (imports only through `interface.py`)

- **`modules/bids`** (owns `bids`, `bid_attempts`; replaces the stub): `router.py` (`POST /drops/{dropId}/bids`),
  `schemas.py` (`BidIn` exact, `BidAcceptedOut`), `service.py` (pre-checks, the locked tx, rejection recording,
  replay), `repo.py` (fixed statements), `status_cache.py` (final statuses, per process), `you.py` (builds `you`
  payloads; `interface` exports it for B08's snapshot), `metrics.py` (lock wait / hold / tx time to an observer;
  default no-op, called after commit, never logs inside the tx), `interface.py`, README.
- **`modules/drops`**: `lock_for_bid(conn, drop_id) -> DropForBid` (`FOR UPDATE`; 404 for missing/DRAFT) and
  `record_bid(conn, drop_id, seq, leader, deadline, hash, genesis)` (`last_seq = seq` guarded by
  `last_seq = seq - 1`; `genesis_hash = coalesce(genesis_hash, :g)`; `version + 1`).
- **`modules/registrations`**: `lock_for_bid(conn, drop_id, user_id)` (`FOR UPDATE`) and
  `record_bid(conn, drop_id, user_id, bid_number, balance_fee)` (`bids_used = :n WHERE bids_used = :n - 1`,
  `spent_santim + balance_fee`; D4).
- **`modules/free_tokens`**: `use_one(conn, user_id, bid_id, now) -> uuid | None` (TDD's `FOR UPDATE SKIP LOCKED`,
  earliest expiry first, `FREE_TOKENS_ENABLED` checked in the same statement); README status.
- **`modules/flags`**: `is_enabled_cached(engine, key)` (5 s per-process cache, TDD §11.2), only for pre-checks.
- **`modules/users`**: `bid_identity(conn, user_id) -> (handle, phone_mask | None)` (mask from
  `core.phone.public_phone_mask`; the MSISDN never leaves the module).
- **`modules/wallet`, `modules/limits`**: unchanged unless criterion 5 needs it (§5 risk 1); any change there gets
  the `ledger-money` review.
- **Rate limits on existing routes**: `auth/router.py` (login: IP + in-flight cap around the exchange only;
  refresh: IP, then an unlocked session lookup and the per-session limit, before the existing transaction),
  `users/router.py` + `limits/router.py` (`/me/*` writes: per user), `registrations/router.py` (join/leave: per
  user). Each runs after authentication and before any transaction.
- **`app/entrypoints/api.py`**: `AppResources.redis` (built from `REDIS_URL`; tests inject theirs),
  `app.state.limiter`, `app.state.telebirr_in_flight`, uvicorn's `ProxyHeadersMiddleware(trusted_hosts=
  TRUSTED_PROXY_IPS)` as the outermost middleware, the bids router, `version="0.4.0"`. `Dockerfile` and
  `tools/dev.sh` run uvicorn with `--no-proxy-headers` so the forwarded header is read in exactly one place (D12).

### 2.6 Tests and helpers

- `tests/_bidders.py`: bulk bidders straight in the DB (users, consent, sessions + minted access tokens, wallets
  via `TEST_CREDIT`, registrations with the entry fee via `wallet.spend`), and `live_drop(...)` (LIVE with
  `started_at`, `deadline_at`, `genesis_hash`, on the DB clock).
- `tests/_closer.py`: the B07 stub closer (TDD §5.3 close tx). B07 swaps in the engine's closer and reruns the
  race test.
- `tests/_api.py`: the app gets the test Redis; limit overrides per test.
- `tests/meta/test_write_routes_gated.py`: unchanged rule; `POST /bids` must be consent-gated (it is, by design).
- Contract route xfail: `POST /drops/{dropId}/bids` turns into a pass. `GET /drops/{dropId}/bids` (public log)
  stays xfail (B11).

### 2.7 Docs

- READMEs: bids (new), drops, registrations, free_tokens, flags, users, `app/shared` notes for the limiter.
- ADR-009 amendment (FREE_TOKEN bids gated in the DB). ADR-011 "Rate limits and the trusted proxy" (D10–D13).
- Hand-offs written into specs: **B07** (set `genesis_hash` at start; the closer replaces `tests/_closer.py` and
  reruns criterion 2; relay `user.<id>` → `user:<id>`; status cache relies on final statuses never reopening),
  **B08** (`bid` already carries `phoneMask`; `you` payloads come ready on `user:<id>`, add `serverTime`; build
  the snapshot `you` with `bids.interface.you_payload`), **B12** (`TRUSTED_PROXY_IPS` replaces the
  `--forwarded-allow-ips` blocker; tune the limits under load; per-process fallback × process count).
- `report.md` at the end.

## 3. Behaviour (so you can veto)

### 3.1 `POST /drops/{dropId}/bids`

**Pre-checks, outside any transaction, cheapest first** (TDD §5.2 "before the transaction"):
1. `ConsentedUserDep` (JWT, live session, ACTIVE, consent) → 401 / 403. Body and `Idempotency-Key` → 422.
2. Rate limits (§3.4) → 429 + `Retry-After`. **Nothing is written.**
3. Status cache: a drop this process already saw in a final status → 409 `NOT_LIVE` without the lock (D9).
4. Flags, 5 s cache: `useFreeToken: false` needs `PAID_BIDDING_ENABLED`, `true` needs `FREE_TOKENS_ENABLED`, else
   409 `FLAG_OFF` (D5).
5. `users.bid_identity` (handle, phone mask) on a pooled connection: handles never change, so reading it here keeps
   one round trip out of the locked transaction.

**The locked transaction** (`tx()`, READ COMMITTED, `lock_timeout` 2 s), in TDD §5.2 order:
0. Replay: `bid_attempts (user_id, key)` → stored status + body, or 422 if the request hash (method, concrete path,
   body) differs. Reads `clock_timestamp()` as `received_at`.
1. `drops.lock_for_bid` (`FOR UPDATE`) → 404 if missing or DRAFT. 2. `now = db_now_ms()` **after** the lock: one
   `now` for every check, `accepted_at` and the new deadline (ADR-002).
3. `core.bidding.check_drop`: `NOT_LIVE` → `TOO_LATE` (+ `lateByMs`) → `ALREADY_LEADING`.
4. `registrations.lock_for_bid` (`FOR UPDATE`); `core.bidding.check_member`: `NOT_REGISTERED` (none or REFUNDED) →
   `NO_BIDS_LEFT` → `FEE_CHANGED`; fee = `fee_ladder_santim[bid_no]` (frozen since publish).
5. `limits.assert_can_play`: `EXCLUDED` → `ON_BREAK` + `breakUntil`. No lock on `user_limits`.
6. `bid_id = uuid7()`. Token wanted → `free_tokens.use_one` (`SKIP LOCKED`). None usable → balance.
7. Balance → `wallet.spend(BID_DEBIT, BID, bid_id, "bid:<bid_id>", now)`: wallet lock, then day/month counters →
   `INSUFFICIENT_FUNDS` + `shortfallSantim` / `LIMIT_REACHED_DAILY|MONTHLY`. SQLSTATE `DRF01` (flag turned off since
   the pre-check) → `FLAG_OFF`.
8. `reset_s, deadline = core.clock.new_deadline(...)`; `phase = core.clock.phase_index(...)`;
   `prev = last_bid_hash or genesis_hash or h0(frozen terms)` (D6); `hash = core.hashchain.hn(prev, drop, seq,
   handle, bid_no, iso_ms(now))`, `seq = last_seq + 1`.
9. `registrations.record_bid`, `drops.record_bid`, then one bids statement: `INSERT bids` + `INSERT bid_attempts`
   (ACCEPTED, `response_json` = the 201 body) + outbox `bid` on `drop.<id>`:
   `{type, dropId, seq, bid: {seq, handle, phoneMask, at}, deadlineAt, leaderHandle, bidCount, phaseIndex, resetS}`
   (B08 adds `serverTime`).
10. COMMIT → 201 `BidAccepted` (`balanceAfterSantim` = the ledger's `balance_after`, or the current balance for a
    token bid).

No network calls, no logging, no audit row inside it (the global audit lock would serialise every drop's bids; the
ledger, `bids` and `bid_attempts` are the record).

**After commit (D7):** one small transaction writes the private `you` events on `user.<bidder>` and
`user.<previous leader>` (when there was one and it isn't the bidder) with the full WS `you` fields read fresh.
Then the metrics observer.

**A rejection** (any `ProblemError` from steps 1–7) rolls the whole transaction back, so nothing is charged. Then a
**separate small transaction** inserts the REJECTED attempt (`reason`, `received_at`, `decided_at` = the `now` of
step 2, `expected_bid_number`, the 409 body) with `ON CONFLICT (user_id, idempotency_key) DO NOTHING`. On a
conflict (a same-key request recorded first) it returns that stored answer (or 422 if the request differs). A final
status seen in step 3 goes into the status cache. 404, 422, 429 and 503 are never recorded (D2).

**Same key at once.** No advisory lock: the unique `(user_id, idempotency_key)` decides. A duplicate that reaches
the drop lock after the original committed is either rejected (`ALREADY_LEADING`) → its rejection insert
conflicts → it returns the stored 201; or accepted (someone outbid in between) → its own attempt insert violates
the unique constraint → the whole transaction rolls back (no second charge) → it returns the stored 201. The same
key on two drops → one 201, one 422.

### 3.2 `you` payload

`{type: "you", dropId, seq, isRegistered, entryPaidSantim, bidsUsed, spentSantim (entry + bid fees),
nextBidNumber, nextFeeSantim, balanceSantim, freeTokens, isLeader, todaySpentSantim, dailyLimitSantim,
monthSpentSantim, monthlyLimitSantim, breakUntil}`, read without locks through the registrations, wallet, limits and
free_tokens interfaces. B08 adds `serverTime` and reuses the builder for the snapshot.

### 3.3 Status cache, flag cache

- Status cache: drop id → final status, per process, bounded LRU (10,000). Filled only from decisions made under
  the lock. Final statuses never change, so it never needs invalidating.
- Flag cache: 5 s per process (TDD §11.2), pre-checks only. After a flag is switched ON, pre-checks may answer
  `FLAG_OFF` for up to 5 s. After it's switched OFF, the DB triggers refuse paid and token bids at once.

### 3.4 Rate limits (defaults in settings; D11)

| Route | Subject | Default | Over it |
|---|---|---|---|
| `POST /drops/{id}/bids` | user + drop | 1 per 700 ms (a retry with the same key passes) | 429, `Retry-After: 1` |
| `POST /drops/{id}/bids` | user (any drop) | 10 per 1 s (stops spraying unknown drop ids) | 429 |
| `POST /auth/telebirr` | client IP | 600 per 60 s (carrier NAT) | 429 |
| `POST /auth/telebirr` | process | 64 telebirr exchanges in flight | 503 `INTERNAL`, `Retry-After: 1` |
| `POST /auth/refresh` | client IP | 600 per 60 s | 429 |
| `POST /auth/refresh` | session | 10 per 60 s | 429 (token not used) |
| `/me/consent`, `/me/preferences`, `/me/limits`, `/me/break` | user (shared bucket) | 30 per 60 s | 429 |
| `POST`/`DELETE /drops/{id}/registrations` | user (shared bucket) | 20 per 60 s | 429 |

- Fixed windows starting at the first hit. A burst at a window edge can reach 2× the count (documented; the bid
  interval is exact because its window starts at the bid).
- Redis down or slower than 100 ms → that process's in-memory limiter with the same limits for 1 s, then Redis is
  tried again. Never unlimited, never a 500. With N API processes the fallback allows up to N× the limit. One
  warning per outage (`ratelimit.redis_unavailable`, no keys).
- Client IP: the ASGI peer, unless the peer is in `TRUSTED_PROXY_IPS`; then the right-most `X-Forwarded-For`
  address that isn't a trusted proxy (uvicorn's `ProxyHeadersMiddleware`).

## 4. Conflicts and decisions (not resolved silently)

| # | Topic | What the docs say | Recommendation |
|---|---|---|---|
| D1 | Are rejections replayed? | Contract convention: "only successes are stored, a request that failed is re-evaluated". TDD §5.2 step 0: "if `bid_attempts(user_id, key)` exists → return stored outcome"; §3.3: both outcomes are recorded; `bid_attempts` is `UNIQUE (user_id, idempotency_key)`. | Follow the TDD for bids: **a key's first decision is final**, 201 or 409. A retry after a lost response gets the true answer at the time (e.g. `TOO_LATE`), not a fresh evaluation. The UI makes a new key per tap (TDD §9), so a new tap after a top-up is evaluated afresh. The contract documents bids as the exception. |
| D2 | Which rejections are recorded | TDD §3.3 lists `RATE_LIMITED` among bid reasons ("both are recorded"); criterion 6 says a rate-limited request "writes nothing". | Record every 409 (pre-check or locked). Never record 401/403/404/422/429/503: they aren't bid decisions, and recording 429s or unknown-drop 404s would let a flood write rows. |
| D3 | Where the stored answer lives | `bid_attempts` has no response or request hash, so a replay can't return "the same body" (`lateByMs`, `shortfallSantim`, the balance of a token bid) or detect a reused key. | Migration 0004 adds `request_hash`, `status_code`, `response_json`. |
| D4 | Token bids and `spent_santim` | TDD §5.2 SQL adds the fee to `spent_santim` for every bid. The B03 invariant `registration_spent_mismatch` (and the wallet README) say `spent_santim` = BALANCE bid fees only. | Follow the invariant: a token bid adds to `bids_used` only. It books no ledger entry, doesn't count toward the spend limits (no money moves) and isn't in `spentSantim` or `feesCollectedSantim`. `bids.fee_santim` still records the ladder fee (the `bid_fee_wrong` invariant). |
| D5 | Token bids and flags | TDD pre-check: `FREE_TOKENS_ENABLED` "for token bids". TDD: no usable token → "fall back to balance". ADR-009: tokens are app-enforced, no DB trigger. | `useFreeToken: true` with `FREE_TOKENS_ENABLED` OFF → `FLAG_OFF` (never charges money instead). ON but no usable token → balance, which then needs `PAID_BIDDING_ENABLED`. Add a DB trigger on FREE_TOKEN bids too (amends ADR-009), so a flag switched OFF stops token bids at once, as it does paid ones. |
| D6 | Genesis hash before B07 | TDD §8.1: `hash_0 = h0(drop, start_at, ladder, phases)`. Nothing sets `drops.genesis_hash` yet (only the seed); the invariant uses it "when set". | The first bid uses `genesis_hash`, or `h0` of the frozen terms when it's NULL, and fills `genesis_hash` (`coalesce`). Both give the same value. B07's start sets it (written into its spec). |
| D7 | `you` events in the bid tx? | Spec: outbox `bid` + `you` for the bidder and the previous leader. TDD: keep the tx < 5 ms. Building two full `you` payloads costs ~6 extra reads under the drop lock. | The `bid` event commits with the bid. The two `you` events go in **one small transaction right after the commit** (still outbox, still commit-first). If the process dies in between they're lost: the bidder has the 201, the previous leader sees the new `leaderHandle` in `bid`, and a snapshot is exact. Alternative: same tx, at the cost of hold time. |
| D8 | Phone mask in `bid` events | B08 spec: "masking at event build time". The event is built in the bid tx. | Build it here from `users.bid_identity` (opt-in as of the bid, read before the tx). The MSISDN stays inside the users module; B08 forwards `phoneMask` as is. |
| D9 | "Drop is LIVE in cache" | TDD pre-check. A cached "not LIVE" for SCHEDULED or PAUSED, or a cached deadline, can be wrong while a start, resume or bid is in flight under the lock. | Reject without the lock only for **final** statuses (and only after this process saw one under the lock). Everything else goes to the lock, which decides. Bids on a SCHEDULED drop briefly take the lock; the UI shows no bid button before LIVE. |
| D10 | Same-key retry vs the 700 ms limit | A retry after a 500 ms client timeout would get 429 instead of its stored answer. | The bid limiter stores the idempotency key: the same key passes. A second, generous per-user cap stops one user spraying random drop ids (each id is its own 700 ms window). |
| D11 | Limit values | Spec: "a generous per-IP limit", "limits come from settings". No numbers anywhere. | The table in §3.4. **Product/ops call**; B12 tunes them under load. |
| D12 | Where the client IP comes from | B12/B04: "uvicorn `--forwarded-allow-ips` set to the load balancer only". The Dockerfile runs `--proxy-headers` (uvicorn trusts 127.0.0.1 by default). | `TRUSTED_PROXY_IPS` setting + uvicorn's own `ProxyHeadersMiddleware` inside the app (testable), and uvicorn runs with `--no-proxy-headers`, so the header is read once. Required explicitly in staging/production: with a default, every user behind the LB would share one login bucket. B12's blocker is reworded. |
| D13 | Retrying a refresh after 429/503 | Contract: "never retry a refresh with the same token". | The limiter runs before the token is touched, so after 429 (or 503) the token is unused: retry it once after `Retry-After`. Contract and CHANGELOG say so. Login 503 (in-flight cap): the code was not sent to telebirr; retry with it (a fresh one if it expired). |
| D14 | Contract version | README: breaking → minor while < 1.0. 429 now comes from login, refresh, `/me` writes, join and leave; bid replays return stored 409s; `BidRequest` is exact. | **0.4.0**, "Breaking for the mini-app" section. Mostly declarations, but clients must handle 429 on those routes. |
| D15 | Older names in the TDD | `LIMIT_REACHED`, `paused_total_s`, `DUPLICATE` (TDD §3.3), no `ON_BREAK` in the bid list. | Follow the contract and ADR-008: `LIMIT_REACHED_DAILY`/`_MONTHLY`, `paused_total_ms`, `ON_BREAK`. No `DUPLICATE`: a same-key retry returns the stored answer instead. |
| D16 | Criterion 5's measurement | "p95 transaction time < 5 ms on a laptop at 200 bids/s". | Measured at the service layer, BEGIN → COMMIT returned, **lock wait included**, Poisson arrivals at 200/s for 30 s. Lock hold and wait reported separately, with the round-trip baseline (Docker Desktop on macOS adds latency to every statement). |
| D17 | Criterion 1 duration in `make verify` | 60 s on every verify run (≈ +70 s; B05 verify was 3 min 44 s). | Keep 60 s in `make verify` (it is the criterion); `DROP_SOAK_S` shortens it for local loops. |

## 5. Risks

1. **p95 < 5 ms on this laptop.** A balance bid is ~20 statements (BEGIN, `lock_timeout`, replay, drop lock, clock,
   registration lock, play gate, the wallet's ~9 inside `spend`, three writes, COMMIT). Through Docker Desktop's VM
   a round trip is likely 0.15–0.3 ms, so the hold time could be 3–6 ms before queueing. If the first measurement
   misses, in this order, re-measuring after each: (a) fold the replay read into the drop-lock round trip where
   safe and the bid/attempt/outbox inserts into one statement (bids-owned tables + outbox); (b) let `wallet.spend`
   skip its savepoint and its replay lookup for server-generated `bid:<uuid7>` keys (the whole tx rolls back on any
   rejection anyway); (c) read `user_limits` once for both the play gate and the counters. (b) and (c) touch
   wallet/limits: `ledger-money` review. If it still misses, the report says so with the numbers and a gap plan
   for B12 (e.g. measuring on Linux, a PL/pgSQL hot path).
2. **The 60 s soak is in-process.** 500 asyncio clients share one event loop and a 20-connection pool, so the DB
   sees at most ~20 concurrent transactions. It proves the invariants under real interleaving, not production
   throughput (B12 does k6 load).
3. **Race test timing.** Firing at T−5 ms depends on the event loop. The test measures the DB-clock offset first,
   repeats 40 rounds and requires both outcomes, so a mistimed run fails instead of passing vacuously.
4. **Rejections cost a second transaction.** A storm of late taps at the close writes one attempt row each (no drop
   lock). The per-drop limit bounds it to ~1.4 rows/s per user.
5. **Fixed-window bursts and per-process fallback.** Up to 2× at a window edge; N× during a Redis outage. Both
   documented in ADR-011.
6. **`lock_timeout` (2 s) under extreme contention** → 503 + `Retry-After` (the existing convention); the bid
   rolled back, so a same-key retry is safe.
7. **Frontend:** new 429s on login/refresh/me/join/leave, and the bid replay rule. The CHANGELOG marks them.

## 6. Follow-ups (outside B06)

- **B07:** set `genesis_hash` at start; the real closer replaces `tests/_closer.py` and reruns criterion 2; relay
  `user.<id>`; pause/resume/cancel never reopen a final status (the status cache relies on it).
- **B08:** forward `bid` (has `phoneMask`) and `you` (ready on `user:<id>`), add `serverTime`; snapshot `you` from
  `bids.interface.you_payload`.
- **B11:** `GET /drops/{id}/bids` (public log) and the CSV.
- **B12:** tune §3.4 under load; `TRUSTED_PROXY_IPS` = the LB; dashboards from `bids.metrics` (lock wait, hold,
  rejections per code).
