# B06 — Bid transaction — report

**Branch:** `task/B06` (on top of `main` 9cdad0b) · **Status:** done, except **criterion 5, which is not met on
this laptop** (numbers and gap plan below). `make verify` is green after the four reviews; criterion 5 shows in
it as an xfail carrying the numbers.
**PR:** not opened: the repo has no git remote (same as B01–B05). Title when it is opened:
`B06: Bid transaction`.

## What changed

- **Contract 0.3.0 → 0.4.0** (committed before the code, then corrected after the contract review; the
  CHANGELOG has **Frontend** notes):
  - `POST /drops/{dropId}/bids` declares every status: 401, 403, 404, 409 (codes in decision order, with
    `lateByMs` / `shortfallSantim` / `breakUntil`), 422, 429, 503.
  - The bid idempotency rule: a key's first decision is final (stored 201 **or** 409); 401/403/404/422/429/503
    are never stored.
  - Free-token semantics; `BidRequest` is exact.
  - 429 `RATE_LIMITED` + `Retry-After` on `/auth/*`, the four `/me/*` writes, join and leave. Login's 503.
  - The refresh retry exception (a problem+json 429/503 didn't use the token).
  - `components.headers.RetryAfter`, `responses.RateLimited` and `Busy`.
  - WS `you`: description only (seq semantics, out-of-order rule, best effort for the outbid user). No schema
    change.
- **Migration `0004_bids`** (0001–0003 untouched):
  - `bid_attempts.request_hash`, `status_code`, `response_json` (all or none; 201 only for ACCEPTED);
  - `bids_free_token_flag`: FREE_TOKEN bids need `FREE_TOKENS_ENABLED` in the DB (ADR-009 amendment);
  - an index on `bid_attempts (drop_id, decided_at)`.
- **`app/core/bidding.py`** (tests first; core stays at 100%): `check_drop`, `check_member`, `late_by_ms`,
  `FINAL_STATUSES`.
- **`modules/bids`** (was a stub): router, service (pre-checks, the locked transaction, rejections in their own
  transaction, stored answers, same-key races decided by the unique key), repo, final-status cache, `you`
  builders, timings (`metrics`), README.
- **Interface additions:**
  - `drops.lock_for_bid` / `record_bid`;
  - `registrations.lock_for_bid` (the lock and the DB clock in one statement) / `record_bid` / `member_state`;
  - `free_tokens.use_one` / `count_usable_now`;
  - `flags.is_enabled_cached` (5 s);
  - `users.bid_identity` (handle and opt-in phone mask);
  - `limits.read_for_bid` / `BidLimits` / `spent_now`.
- **Money path changes, reviewed** (all in `wallet`/`limits`):
  - `charge_counters` charges both counters in one statement, checks `core.limits` on the values before, and
    gives a refused charge back before raising;
  - `wallet.spend` checks the balance, then charges the counters, then books the ledger row, so every refusal
    is raised before anything is written;
  - bid-only options: `limits=`, `savepoint=False`, `fresh_key=True` (only for `BID_DEBIT` keyed
    `bid:<ref_id>`).
- **Rate limits** (`app/shared/ratelimit.py`, ADR-011):
  - Redis fixed windows (Lua), with the same-request pass for bid retries;
  - a per-process fallback with a 1 s circuit and an O(1)-bounded memory;
  - keyed subject hashes; IPv6 keyed by /64;
  - the login in-flight cap.
  - Wired into auth (login per IP; refresh per session, unknown tokens per IP, reused tokens never limited),
    the `/me` writes, join/leave and bids.
- **Trusted proxy:** uvicorn's `ProxyHeadersMiddleware` inside the app with `TRUSTED_PROXY_IPS` (validated;
  required in staging/production). uvicorn runs with `--no-proxy-headers`, and the image with
  `--no-access-log`.
- **Outbox:** topic `user.<id>` (private `you` events); `outbox.checked` for inserts inside another statement.
- **Invariants:** `free_token_link`; the bid chain also checks that `accepted_at` never goes down and is before
  the previous bid's deadline.
- **Docs:**
  - ADR-011 (rate limits, trusted proxy) and the ADR-009 amendment;
  - module READMEs and an infra note;
  - hand-offs written into the B07, B08 and B12 specs.

## Acceptance criteria ↔ evidence

All run in `make verify` (Testcontainers Postgres 16 + Redis 7; the API in-process via `httpx.ASGITransport`).
Numbers are from this laptop: macOS, Docker Desktop, `SELECT 1` p50 **0.36–0.40 ms** per statement.

| # | Criterion | Evidence |
|---|---|---|
| 1 | 500 virtual users × random bids for 60 s → invariants hold | `tests/concurrency/test_bid_soak.py::test_500_users_random_bids_60s_invariants_hold`, through the API with real limits, paid entry, tokens and stale fees. Last run (`build/bid_soak.json`), **5,824 requests**:<br>• 4,776 accepted;<br>• 492 FEE_CHANGED, 474 NO_BIDS_LEFT, 44 RATE_LIMITED, 25 INSUFFICIENT_FUNDS, 13 ALREADY_LEADING;<br>• **0 × 5xx**.<br>Afterwards:<br>• `check_all` → `[]`;<br>• seqs exactly 1..4776 and the outbox `bid` events in the same order;<br>• nobody over 10 bids;<br>• each BALANCE bid exactly one `BID_DEBIT` of its fee, and no orphan debits;<br>• per-user entry + bid debits ≤ ETB 168;<br>• `deadline_after` non-decreasing, and the drop's deadline is the last one;<br>• every 201 = one bid = one ACCEPTED attempt; every 409 = one REJECTED attempt. |
| 2 | Bid vs closer race (B07 stub closer): never both "accepted" and "closed before it" | `tests/concurrency/test_bid_vs_closer.py` with `tests/_closer.py`:<br>• `::test_bids_at_t_minus_5ms_race_the_closer`: 20 rounds × 20 bidders. Each burst is aimed so its first request reaches the drop lock at T−5 ms (the lead is measured, then steered round by round). Per round: accepted ⇔ the closer didn't close at T; every accepted bid is before the deadline it saw and before `closed_at`; `closed_at` = the final deadline; 409s are only TOO_LATE (`lateByMs ≥ 0`) or NOT_LIVE. Both outcomes are required. Last verify run: **6 closed at T / 14 extended**, with first decisions landing −43…+33 ms around T (earlier runs 7/13 and 9/11).<br>• `::test_closer_holds_lock_bids_wait_then_not_live` and `::test_bid_commits_first_closer_reschedules` pin each order.<br>• `test_bid_concurrency.py::test_bid_waiting_on_drop_lock_past_deadline_is_too_late` (concurrency review M1): a bid that waits on the drop row across the deadline is TOO_LATE. It fails if the clock is read before the lock (checked with the reviewer's mutation). |
| 3 | `expectedBidNumber` mismatch → `FEE_CHANGED`, not charged | `test_bids_api.py::test_expected_bid_number_mismatch_fee_changed_not_charged[stale_lower\|ahead]`: nothing written except the REJECTED attempt; the same key replays the same 409; the right number then gets 201. `tests/unit/core/test_bidding.py` covers the order. |
| 4 | Leader bidding again → `ALREADY_LEADING` | `test_bids_api.py::test_leader_bidding_again_already_leading`: not charged; after someone else bids, the same user is accepted. |
| 5 | p95 transaction time < 5 ms at 200 bids/s (report numbers) | **Not met here.** `tests/concurrency/test_bid_perf.py::test_bid_tx_p95_under_5ms_at_200_per_s`: service layer, Poisson arrivals, transaction time = BEGIN → COMMIT with the lock wait included (plan D16). The hard assertions are regression guards; the criterion is an xfail with the numbers. See **Criterion 5** below. |
| 6 | Rate limits: 429 + `Retry-After`, nothing written; others unaffected; untrusted forwarded header ignored; Redis stopped → fallback limits | `tests/integration/test_rate_limits.py` (22 tests):<br>• over each limit (bid per drop, bid per user across drops, login IP, refresh per session, unknown refresh tokens per IP, the four `/me` writes, join, leave): 429, problem+json, `Retry-After ≥ 1`, and `snapshot_counts` unchanged;<br>• a refused refresh token still works later;<br>• the login in-flight cap → 503 with `Retry-After: 1`, and telebirr saw only `cap` exchanges;<br>• another IP, session, user or drop is unaffected;<br>• untrusted vs trusted `X-Forwarded-For`, where the right-most untrusted hop wins and prepended addresses don't change the key;<br>• a same-key bid retry passes the 700 ms limit;<br>• a dedicated Redis container is stopped mid-test: no 5xx, and the fallback still answers 429. Redis unreachable from the start behaves the same.<br>Also `tests/unit/test_ratelimit.py`, and `tests/meta/test_write_routes_rate_limited.py` (every user write route calls the limiter). |

### Criterion 5 — numbers and gap

| Run | Achieved | Tx time p50 / p95 | Drop-row hold p50 / p95 | Lock wait p50 / p95 |
|---|---|---|---|---|
| 200/s, 30 s (verify) | **155/s** (saturated) | 2,561 / 3,710 ms | 5.9 / 10.0 ms | 122 / 187 ms |
| 100/s, 20 s | 103/s | 9.5 / 30 ms | 5.0 / 7.1 ms | 1.5 / 21 ms |
| HTTP, 50/s, 10 s (`test_bid_http_p95_reported`) | — | 25 / 50 ms request time | — | — |

- **The cause is round trips.** While the drop row is held, a bid makes 10 statements: registration + clock,
  `user_limits`, wallet lock, counters, ledger row, wallet, registration, drop, bid + outbox + attempt, COMMIT.
  At ~0.37 ms each through Docker Desktop's VM, plus one event loop running every request, that is ~5 ms of
  hold. One row then serves at most ~170–190 bids/s.
- **What was done** (plan risk 1, in order):
  - the first version held the row for 20 statements (7.6 ms p50, 124 bids/s);
  - the outbox and the bidder's `you` were folded into the bid statement;
  - `spend` dropped its savepoint and its replay lookup for fresh keys;
  - the counters are charged in one statement;
  - the clock is read with the registration lock;
  - `user_limits` is read once.
  - That reached 9 statements and 4.1 ms. The money and concurrency reviews then moved the `user_limits` read
    back under the drop lock (the spec says "in its transaction"): 10 statements, ~5 ms.
- **The server target in TDD §10.1 is met:** bid API p95 ≤ 150 ms (in-process HTTP p95 at 50/s: 50 ms). The
  200 bids/s burst target is not met on this machine.
- **Gap plan** (written into the B12 spec):
  1. Measure on the target hardware (Linux, no VM: round trips of ~0.05–0.15 ms would put the hold near
     1–2 ms).
  2. Run several API processes.
  3. If it still misses, a PL/pgSQL locked section (one round trip). That needs golden-CSV parity tests for the
     clock and hash-chain logic it would duplicate.
  4. Or raw asyncpg on the hot path.

## Spec scope beyond the criteria

- **Every reject code, in TDD order** (`test_bids_api.py`, about 56 tests):
  - NOT_LIVE for each non-live status; TOO_LATE with an exact `lateByMs`; NOT_REGISTERED (spectator or
    refunded); NO_BIDS_LEFT on a 3-fee ladder; INSUFFICIENT_FUNDS with `shortfallSantim`;
    LIMIT_REACHED_DAILY/MONTHLY (nothing written); EXCLUDED before ON_BREAK; ON_BREAK with the same
    `breakUntil` as `/me`;
  - FLAG_OFF: in the pre-check, from the DB trigger after a stale cache, for tokens with the flag off, and for a
    token fallback with paid bidding off;
  - 404 (missing/DRAFT, never recorded), 422 for 10 non-exact bodies and for the key, 401/403.
- **Effects:**
  - `test_accepted_bid_writes_everything` (bid, debit, counters, projections, attempt, outbox);
  - the phase reset is never shorter; capped at the safety stop;
  - the hash chain recomputes from `genesis_hash`; the genesis is filled on the first bid when missing (D6);
  - the frozen ladder fee.
- **Events:**
  - the `bid` payload and both `you` payloads validate against the WS schema (with `serverTime`);
  - `phoneMask` only with the opt-in; no MSISDN in any event.
- **Idempotency:**
  - a 201 replay; a stored 409 survives a top-up (D1);
  - another body or another drop → 422;
  - concurrent same-key requests → one bid. This includes the accepted-then-unique-violation path, which now
    checks debits, wallet, counters and `check_all` directly.
- **Lock order** (`test_bid_concurrency.py`): drop → registration → wallet → day → month, each held in turn, with
  every earlier lock held and none after it.
- **Other concurrency tests:**
  - no `user_limits` lock (B04 decision 4);
  - a break committed during the lock wait is seen (ON_BREAK);
  - two token bids with one token;
  - 100 bidders at once give seq 1..100;
  - rejections are recorded with the drop row free.
- **Contract:** `tests/contract/test_b06_responses_match_contract.py`:
  - every bid status, all 12 409 codes, the 503 from a lock timeout (never recorded) and a stored-409 replay
    validate against the declared schema;
  - extension members appear exactly with their codes; `Retry-After` on 429/503;
  - every rate-limited route's 429 and login's 503;
  - `BidRequest` schema = code.
- **DB, migrations, invariants, logs:**
  - `test_b06_db_guards.py`; migration up/down;
  - `test_invariants.py`: `free_token_link`, and a re-hashed out-of-order chain is caught;
  - `test_no_pii_in_logs.py::test_b06_flows_log_no_pii`.

## Full gates

- `make verify` (final run on `1deb813`): **exit 0**, 7 min 3 s.
  - ruff clean; mypy strict "no issues found in 235 source files".
  - **1,578 passed, 20 xfailed.** 19 xfails are contract routes for later tasks (B05 left 20; the B06 bid
    route now passes); the 20th is criterion 5 with its numbers.
  - `app/core` coverage **100.00%** (575 statements, 222 branches).
  - Contract drift OK (19 operations not implemented yet); import-linter 6 kept, 0 broken; bandit clean;
    pip-audit "No known vulnerabilities found".
  - In this run: the race 7 closed at T / 13 extended; perf at 200/s 140/s achieved, hold p50 6.8 / p95 9.8 ms
    (slower than the standalone run while the rest of the suite shares the machine).
- Before the harness fix, the run on `f50e7e1` gave 1,578 passed, 19 xfailed, and 1 failure. That failure was
  the perf harness itself (the idle-bidder queue ran dry at saturation), now fixed. `app/core` coverage was
  100.00% (575 statements, 222 branches), and mypy strict reported "no issues found in 235 source files".
- `make golden`: no diff. `contracts/golden` is untouched.

## Reviews

All four reviewers ran. None found anything HIGH. Everything below is fixed and tested unless it says
"recorded".

| Reviewer | Finding | Fix |
|---|---|---|
| money M1 / concurrency M2 | `user_limits` read before the transaction (the spec says in it): a break committed during the lock wait wasn't seen | Read under the drop lock again (+1 statement); `test_break_committed_during_the_lock_wait_is_seen` |
| money M2 / contract M1 | A token request falling back to the balance with paid bidding off answered INSUFFICIENT_FUNDS | FLAG_OFF (uncached check on the fallback); test |
| money L1 / L2 | With `savepoint=False`, or a direct `charge_counters` caller, a caught LIMIT_REACHED could commit a partial charge (`test_limits_api` hit it in verify) | Counters before the ledger row, and a refused charge is given back: every refusal happens before any write; two tests |
| money L3 | `fresh_key` unrestricted | Only `BID_DEBIT` keyed `bid:<ref_id>` |
| money L5 | No free-token link invariant | `free_token_link` + detection test |
| money L4 | No DB trigger linking a bid to its debit/token | Recorded for B12 (hot-path cost); the invariants detect it nightly |
| money L6 | Test gaps (monthly limit writes, the unique-violation path) | Assertions added |
| concurrency M1 | Nothing pinned "now is read after the drop lock" (a mutation passed every test) | Pin test (fails on the mutation), plus `accepted_at` order in the `bid_hash_chain` invariant |
| concurrency M3 / contract M2 | The `you` seq/ordering rules weren't in the contract | WS `you` description + CHANGELOG **Frontend** |
| concurrency L1–L2 | Replay timings inside the transaction; the previous leader's `you` delayed the 201 | Timings after the transaction; that `you` is a Starlette background task after the response |
| concurrency L3–L6, L8 | Day/month order unpinned, the SKIP LOCKED claim, round labels, sorted soak events, no pauses in the property test | Fixed or reworded |
| concurrency L7 | No single half-open Redis probe; one extra hit when the store switches | Recorded in ADR-011 |
| security M1 | The per-session refresh limit could hold off reuse detection (a probe confirmed it) | A used token is never limited; test (bucket full → reuse still revokes) |
| security M2 | FLAG_OFF pre-check stored attempts for any random drop id | An unlocked existence check first: 404, unrecorded |
| security M3 | Per-IP refresh/login buckets: one carrier-NAT neighbour can lock out the rest | Refresh: per IP for unknown tokens only. Login: recorded for B12 (failure-counted limits) |
| security M4 | IPv6 gets unlimited buckets; the in-flight cap can be filled by a few IPs | IPv6 keyed by /64. A per-IP slot share is recorded for B12 |
| security L1, L2, L3, L4 | O(n) fallback sweep; `TRUSTED_PROXY_IPS` accepted `0.0.0.0/0`/garbage; real IPs in uvicorn's access log; an unkeyed IP hash | O(1) eviction + a sweep at most every second; entries parsed and ≥ /8 or /32; `--no-access-log`; `RATE_LIMIT_KEY_SECRET` |
| security L5, L6 | Non-registered users take the drop lock; gateway proxy headers; join/leave fan-out; no meta test for limits | Meta test added; the rest are recorded in the B08/B12 specs and ADR-011 |
| contract M3, L1–L10 | Login 503 wording (two causes), the refresh exception too broad, the `RateLimited` wording, FLAG_OFF order, CHANGELOG markers, `feesCollectedSantim`, key namespace, SKIP LOCKED fallback, `1.0` integers, `Problem` minimums, missing contract cases | Fixed in 0.4.0 (unreleased); contract tests for the bid 503, MONTHLY and a stored 409. CORS exposing `Retry-After` is recorded for whoever adds CORS |

## Deviations from the plan

- **Criterion 5 is reported, not passed** (plan risk 1 allowed this). The test asserts regression guards and
  xfails the 5 ms criterion with its numbers. The approved plan said "asserts p95 < 5 ms"; keeping that would
  leave `make verify` red on this machine.
- **The hot path changed shape for performance:**
  - the clock is read with the registration lock (one statement);
  - the outbox `bid` event and the bidder's `you` go into the bid statement;
  - `spend` has bid-only options;
  - counters are charged in one statement and given back when refused;
  - `spend` reorders its steps (balance → counters → ledger).
  All of these went through the money and concurrency reviews.
- **The bidder's `you` commits with the bid**; only the previous leader's runs after the response (plan D7 had
  both after the commit). That is cheaper and also exactly-once for the bidder.
- **Refresh rate limits changed during review:** per session for live tokens, per IP for unknown tokens only,
  none for reused tokens (plan §3.4 had per IP for all, plus per session).
- **A WS schema description change** (`you`). The plan said no change to `ws-events.schema.json`; it is wording
  only, with no structural change.
- **Race test rounds:** 20, not the plan's 40 (each round takes ~1.5 s). Both outcomes are still required in
  every run.
- **Added during review:**
  - settings `RATE_LIMIT_KEY_SECRET`;
  - `TRUSTED_PROXY_IPS` validation;
  - `--no-access-log` in the image;
  - the `free_token_link` invariant;
  - the meta test for rate limits.
- **Pre-check order:** FLAG_OFF comes before the final-status cache (contract order), and a FLAG_OFF on a
  missing/DRAFT drop answers 404.

## Follow-ups

- **B07** (in its spec):
  - set `genesis_hash` at start;
  - replace `tests/_closer.py` and rerun the race test;
  - relay `user.<id>`;
  - never leave a final status for LIVE;
  - cancel refunds `BID_DEBIT`s and restores tokens.
- **B08** (in its spec):
  - forward `bid` (with `phoneMask`) and `you`, adding `serverTime`; apply `you` by seq;
  - build the snapshot `you` with `bids.interface.you_payload`;
  - the gateway's proxy headers and access log;
  - coalesce `registered`.
- **B12** (in its spec):
  - the criterion 5 gap plan;
  - `TRUSTED_PROXY_IPS` = the LB;
  - tune the ADR-011 limits;
  - the deferred limiter items (failure-counted login limits, a per-IP in-flight share, NOT_REGISTERED without
    the lock, a single half-open probe);
  - the bid ↔ debit/token trigger;
  - OpenTelemetry on `bids.metrics`.
- **Frontend:** the 0.4.0 CHANGELOG items marked **Frontend**. When CORS is added, expose `Retry-After`.
- **Product** (money review L7, by design): a token held by a concurrent bid that later rolls back means that
  bid paid from the balance (`paidWith: BALANCE` says so).
