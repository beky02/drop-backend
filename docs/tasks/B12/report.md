# B12 — Hardening — report

Branch `task/B12` from `main` at 91845d5, last commit 6cb1ffa (this report on top). Plan approved 25 Nov 2026
with A on D1–D10 (Q1, Q2 open). **Contract** 0.12.1 → 0.12.2 (patch) · **No migration** · **No new Python
dependency** · one new Docker image in the tests (`nginx:1.27-alpine`, pinned by digest) · **Golden CSVs:**
unchanged · **No PR:** the repository has no remote; `task/B12` merges to local `main` on your word.

**Where it stands.** Criterion 2 (chaos) and 4a (the ingress blockers) are met. Criterion 1 ends in a gap plan:
200 bids/s on one drop is missed on this laptop (one drop's write path tops out near 185 bids/s), and 20,000
viewers couldn't be measured from one macOS host. Criterion 3 waits for your runbook review. Criteria 4b and 4c
are not shown: the load runs at size were dropped to save time. `make verify` passed every step but bandit (one
missing marker, added in 6cb1ffa, bandit rerun green); `make perf AB=main` shows no regression on the bid path,
the engine or the gateway (its two failures, one in each arm, are load noise, shown below).

## Gates

- **`make verify` at 5d34b41** (25 Nov, AC power): ruff, format and mypy ok; pytest **4,376 passed, 1 skipped**
  (30 deselected: `perf`, `load`, `chaos`), coverage **100.00 %**, 30 min; contract drift ok; import-linter ok;
  pip-audit ok (no known vulnerabilities). **bandit failed** on one Low finding, B404 on `tools/heavy.py`'s
  `import subprocess` (new in B12): marked as `tools/perf.py`'s and `tools/gate.py`'s are, in 6cb1ffa, and
  bandit reran green. That commit changes a comment only, so the tests weren't run again.
- **`make perf AB=main` at 6cb1ffa** (25 Nov, AC power, ABBA: `main` r1, B12 r1, B12 r2, `main` r2; the last two
  above load 4, so marked): one failure in each arm, each not repeated by that arm's other round:
  - B12 r1: `test_join_wallet_wait_is_a_true_50_ms_under_a_chain_tight`: one join of 20 waited 125.3 ms (guard
    75 ms; the other 19 took 53.6–61.8 ms). Rerun alternately three times each at load below 2: `main` 63.9,
    64.3, 61.7 ms; B12 65.0, 64.1, 66.7 ms, all passing. Three B12 runs at load near 3.8 before that gave 63.5,
    64.7 and 75.0 ms (the last fails the strict `< 75`): the guard is load-sensitive, in both arms.
  - `main` r2 (load 4.2): `test_bid_http_p95_reported`, HTTP p95 210 ms (guard 150).
  - `test_bid_tx_p95_under_5ms_at_200_per_s` is the known xfail (B06) in all four rounds.

  | Metric (`main` r1 · B12 r1 · B12 r2 L · `main` r2 L) | Values |
  |---|---|
  | drop row held by a bid, p50 / p95 (ms) | 5.5 / 7.7 · 5.2 / 7.7 · 5.3 / 7.5 · 5.9 / 9.9 |
  | bid lock wait p50 (ms) | 109.5 · 103.1 · 103.7 · 117.6 |
  | bid HTTP p95 (ms) | 51.4 · 49.1 · 80.3 · 210.0 |
  | close latency, spread deadlines, p95 (ms) | 78 · 73 · 75 · 67 |
  | gateway fan-out, 5,000 sockets, p95 (ms) | 348 · 350 · 409 · 379 |
  | join under a wallet chain, max (ms) | 61.3 · 125.3 · 63.0 · 66.6 |
  | bid under a forged / replayed webhook flood (ms) | 49.9 / 36.9 · 48.8 / 33.7 · 44.8 / 33.3 · 47.2 / 34.7 |

  B12's code on these paths (the explicit commit in `tx()`, the request's commit holder, the 503 rule) adds a
  few attribute reads a request; the numbers show no difference beyond the noise. Full table: `build/b12-perf.log`.

## Chaos (criterion 2): `make chaos` at 75cdc50, 25 Nov, on AC power — 5 passed in 8 min 19 s

Each scenario: the processes as at launch (2 API, 2 gateways, an engine leader and a standby, the telebirr mock),
2,000 viewers and 50 bids/s on one drop for 40 s, the fault 10 s into the bidding, and `Run.check` at the end
(zero invariant violations of any severity, every answer matching what was stored for its key, every request
answered, no process dead that the test didn't kill, no unhandled exception, every viewer at the last bid and the
close, a clean PII scan). Each D10 bound is checked only after the run shows the fault came first. Numbers:
`build/chaos_c*.json`.

| | Fault | Bid answers | D10 bound → measured | Viewers |
|---|---|---|---|---|
| C1 | SIGKILL of the engine leader with a drop overdue (the standby paused for the milliseconds of the kill, so the close is its sweep) | 1,982 × 201 | standby leads ≤ 2 s → **0.95 s**; overdue drop closed ≤ 3 s after its deadline → **1.49 s** (`closed_at = deadline_at`) | 2,000 of 2,000 saw the end |
| C2 | SIGKILL of one of two gateways (1,000 sockets) | 1,982 × 201 | a drop due 2 s after the kill: on time in the DB → **53 ms**; its close at every viewer ≤ 10 s → **passed** (asserted; the run didn't record the figure: every viewer's close came within 186 ms of the close itself) | 1,000 reconnected, 0 ticket 5xx, 2,000 saw the end |
| C3 | Postgres primary SIGKILLed, nothing at its address for 3.2 s, the synchronous replica promoted | 1,813 × 201, 169 × 503 + `Retry-After`, **0 × 500** | a drop due 1 s into the outage closes ≤ 5 s after the new primary takes connections → **about 0.7 s** (3.0 s after its deadline) | 2,000 of 2,000, none behind |
| C4 | Redis gone 15 s, back empty | 1,982 × 201 (bids went on) | a drop that closed during the outage: on time in the DB → **83 ms**; its close at every viewer ≤ 10 s after Redis was back → **passed**, about 4.4 s (derived from the viewers' close times and the outage's end; the run didn't record the figure) | 2,000 closed with 1013, 400 ticket 503s, all back, 2,000 saw the end |
| C5 | a gateway stopped 10 s (SIGSTOP), Redis cut both gateways' subscriptions | 1,982 × 201 | each gateway resyncs and no gap stays → **passed** | none behind |

- **C3 had no COMMIT in flight at the kill** this time (no 500, so no same-key retry and no replay). The 500 path
  (a lost COMMIT: 500, then the bidder's retry with the same key gets the stored answer) is allowed and checked by
  `Run.check`, but this run didn't exercise it; the integration test covers a COMMIT that never left
  (`tests/integration/test_db_unreachable.py`), and a real in-flight COMMIT test is in B12c (concurrency review L3).
- Bid p95 stayed 32–43 ms in every scenario; fan-out p95 233–270 ms.
- **Not rerun after the second review round:** 5d34b41 made `Run.check` stricter (a key that may have committed
  must end decided, a process must stop cleanly, the sampler survives a failover) and made C2/C4 record their
  viewer figure. The recorded runs had no unsure answer, so the first wouldn't have tripped; how each process
  stopped wasn't recorded then. `make chaos` (about 10 min) before merging would run all of them.

## What changed

**App code**
- **D5 (contract 0.12.2):** a request that can't reach the database answers 503 `INTERNAL` + `Retry-After: 1`,
  not 500: a refused, lost or timed-out connection, a full pool, a server starting up or shutting down, too many
  connections, a standby refusing writes. The engine's connect marks what failed there
  (`DatabaseUnreachableError`, within `DB_CONNECT_TIMEOUT_S`, 2 s on the API; SQLAlchemy's dialect still parses
  the URL), so another component's network error, or a database certificate the client refuses, stays a 500.
  The API waits at most `DB_POOL_TIMEOUT_S` (2 s) for a pool connection. Logged errors name the type of the
  error they wrap.
- **One rule for every 503** (`app/shared/errors.py::_shed`): a 503 promises that nothing was changed, so once a
  transaction of the request has committed (`db.committed_here()`, one holder per request, child tasks
  included), any 503 (lock timeout, unreachable database, a cap) becomes a 500. Only a route whose contract
  documents a 503 after a commit opts out, in code: `POST /wallet/topups` and the payment webhook
  (`db.allow_busy_after_commit()`). A connection lost during the COMMIT itself is `CommitOutcomeUnknownError`:
  500, logged `db_commit_outcome_unknown` (it may have committed).
- **`tx()`**, rewritten with an explicit commit, re-raises the body's own error when its rollback fails only
  because the connection is gone. **Found by B12's own test:** before, the rollback's `InterfaceError` replaced
  the body's error, so a bid rejection during a failover came out as a database error.
- **D6 (ADR-017):** `API_SURFACE` = `public` | `admin` | `all`. A public process answers 404 to every spelling of
  `/v1/admin/*` (also behind a `root_path`, and any path with a `.` or `..` segment); an admin process serves
  `/v1/admin/*` and `/healthz` only; a refused WebSocket is closed with 1008 (and uvicorn's request line for it,
  which holds the IP and the query, is dropped, as the gateway does). Staging and production refuse `all`.
  Each process logs `api_started` with its surface.

**The reference ingress** (`infra/deploy/nginx/`, ADR-017): public and admin nginx servers rendered from
templates, with its own `nginx.conf` (the image's port-80 server and 1,024 connections a worker are gone), only
`DROP_*` variables rendered, literal dot segments and a `#` refused, its own answers as problem+json with
`Cache-Control: no-store` (the 429 with `Retry-After`), the edge's `X-Request-ID`, keep-alive to the API below
uvicorn's, an access log of the path as sent (cut at the query), `/v1/live` errors at `emerg` only. Its README
lists what any other load balancer must do.

**Test and run tooling**
- `make load` / `make chaos` (`tools/heavy.py`): outside `make verify` and `make perf`, refuse on battery and
  below 3 GiB free, run under `caffeinate`. Markers `load` and `chaos`; the gate deselects them, the timing scan
  leaves `tests/load/` and `tests/chaos/` out like `tests/smoke/`, and a meta test checks every test there carries
  its mark.
- `tests/_stack.py` (the processes as subprocesses), `tests/_logscan.py` (the PII scan), `tests/load/`
  (harness and scenarios), `tests/chaos/` (faults, a primary + synchronous replica behind a TCP switch),
  `tests/ingress/` (a real nginx in front of real processes).
- Every load and chaos run ends with `Run.check` (plan §4.4): no invariant violation; every acknowledged bid in
  the log once; every answer matching what `bid_attempts` stored for its key; no 5xx but 503 + `Retry-After`,
  and a 500 only where a lost COMMIT explains it (matched by request id), retried with its key; every request
  answered; no process dead that the test didn't kill; no unhandled exception in any log; every viewer at the
  last bid and the close; the PII scan of every log and client output.

**Docs:** seven runbooks (`docs/runbooks/`), ADR-017, the B12a/b/c specs, `infra/README.md`, `.env.example`,
KICKOFF's table, TDD §10.3/§12 (k6 → `tests/load`), the B12 spec's status line, CLAUDE.md (markers, commands).

## Criteria ↔ evidence

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | All TDD §10.1 targets met, or a written gap plan | **gap plan** (below) | the chaos runs at 2,000 viewers × 50 bids/s, B06's and B08's measurements, two S1 attempts that measured this laptop rather than the server |
| 2 | Every chaos scenario ends with zero invariant violations | **met** | `make chaos`, 5 of 5 (table above) |
| 3 | Runbooks reviewed by Bereket | **waiting for you** | `docs/runbooks/` (README + seven runbooks), each naming the test that exercises it |
| 4a | The B04/B05 launch blockers that need an ingress are closed | **met** | the table below; `tests/ingress/test_ingress.py` runs in `make verify` through a real nginx |
| 4b | The signup burst gives no 5xx but 503 + `Retry-After`, and the drop's bid p95 stays within target | **not shown** | S3 at size (50 signups/s for 5 min during a drop) wasn't run: you dropped the load reruns on 25 Nov to save time. Only a smoke-size S3 ran (5 signups/s for 20 s, 100 viewers, 20 bids/s): no 5xx, bid p95 28 ms during the burst. That checks the harness, not the criterion |
| 4c | If the audit lock is the bottleneck, the gap plan moves consent and reuse audits to the outbox | **open** | D9's rule needs S3 at size; the smoke run's longest audit-lock wait was 13.7 ms. The decision waits for that run |

**Criterion 4a: the launch blockers**

| Blocker | Closed by |
|---|---|
| `/auth/*`, `/me/*` limits through the ingress | `tests/ingress/test_ingress.py::test_auth_limit_passes_through_the_ingress`, `::test_me_writes_limit_passes_through_the_ingress` |
| `TRUSTED_PROXY_IPS` = the LB only | `::test_the_edge_sets_the_forwarding_headers_itself` (what a process gets for a forged request), `::test_client_forwarded_header_is_replaced`, `::test_two_clients_two_buckets`; at startup, B06's `tests/unit/test_shared_basics.py::test_trusted_proxy_ips_must_be_narrow_networks_outside_dev` |
| A body size limit at the ingress | `::test_body_over_the_limit_is_413_at_the_edge`, `::test_webhook_path_is_closed_and_capped`, `::test_admin_body_limit` |
| `ADMIN_ADJUSTMENT` approval trigger | B07: `tests/integration/test_b07_db_guards.py::test_admin_adjustment_without_approval_refused` and its siblings |
| The join/leave limit | B06: `tests/integration/test_rate_limits.py::test_join_over_limit`, `::test_leave_over_limit` |
| `/v1/admin/*` only through the admin ingress | `::test_admin_paths_never_pass_the_public_ingress`, `::test_encoded_separators_double_slashes_and_dot_segments_are_400`, `::test_admin_ingress_serves_admin_only`, `::test_admin_ingress_refuses_other_networks`, `::test_the_public_api_never_serves_admin_even_when_reached`; D6: `tests/unit/test_api_surface.py` |
| The API refuses encoded admin paths | B05: `tests/integration/test_admin_auth.py::test_encoded_or_odd_admin_paths_404` |

## Load (criterion 1)

**What ran.** You dropped the load reruns on 25 Nov to save time, so S2, S3, S4 and K have no run at size. The
harness itself is checked: smoke-size S3 and K runs, and a small S4 after the review fixes (200 registrations,
50 bidders: the cancel answered 200 in 0.9 s, every refund per drop matched the paid bids, the spend counters
matched the ledger, every answer matched what was stored). S1 ran twice at size, and neither attempt measured
the server:

| Run | What happened | What it showed |
|---|---|---|
| S1, 20,000 viewers, 200 bids/s | 16,258 viewers connected; 15,009 bids failed to connect | macOS gives each outgoing connection its own local port (16,384); viewers, bidders and the processes' pools all come from 127.0.0.1. `fits()` now refuses such a run before it seeds |
| S1, 12,000 viewers, 200 bids/s | one bid client: 5,274 × 201 in the first 150 s, then nothing; median latency 14 s, then over 60 s; 5,280 client pool timeouts; the drop closed mid-run (2,683 `NOT_LIVE`) | the open-loop client queued every arrival it couldn't send and ran at 99 % CPU, so the run measured the client. The bid client now sheds arrivals beyond its in-flight cap and counts them |

**Measured elsewhere, on the same laptop:**
- **One drop's write path** (B06, `build/bid_perf.json`, 24 Nov, in-process): 200 bids/s offered, **180.8
  achieved**; the drop row is held 5.4 ms a bid (p95 7.2 ms), so one drop tops out near 185 bids/s whatever the
  rest of the stack does. HTTP bid p95 at low load 44.5 ms (`build/bid_http_perf.json`).
- **One gateway's fan-out** (B08, `build/gateway_fanout.json`): 5,000 sockets at 50 bids/s, commit → client p95
  **352 ms**, a third of a core.
- **The chaos runs** (above): 2,000 viewers on two gateways at 50 bids/s with the whole stack: bid p95 32–43 ms,
  fan-out p95 233–270 ms, close at the viewers p95 ≤ 204 ms, engine drift 53–83 ms.

### Gap plan

| TDD §10.1 target | Here | Gap and plan |
|---|---|---|
| 20,000 concurrent viewers per drop | 2,000 held through every fault (chaos); 5,000 on one gateway (B08) | **Not measured.** One macOS host can't open 20,000 client sockets plus the bids (16,384 local ports). Run S1 on Linux, clients on their own hosts, before launch (owner: ops, with the staging environment). Size: ≤ 20,000 sockets a gateway (`GATEWAY_MAX_SOCKETS`), 16,384 connections an nginx worker (a proxied socket holds two) |
| 200 bids/s burst per drop | one drop's ceiling ≈ 185 bids/s on this laptop (5.4 ms hold) | **Missed on this hardware.** Each bid holds the drop row for its whole transaction (one write path per drop, rule 3): 5.4 ms here, so about 185 bids/s at most. What could move it: fewer statements under the lock (each is a round trip, 0.33 ms here); the hold measured on the production database (its CPU and network aren't Docker Desktop's VM); or a lower burst target for the pilots (PRD §11.2: a 5,000-user cohort, one drop a day). None of these is in B12a/b/c: it needs your call |
| Bid API p95 ≤ 150 ms (server) | 32–43 ms at 50 bids/s with the whole stack; 44.5 ms at low load | **Met below saturation**; above about 185 bids/s on one drop, latency grows with the queue on the drop row. The pool wait (2 s) and the lock timeouts now answer 503 instead of queuing |
| Bid acknowledgement p95 ≤ 500 ms (client, 4G) | can't be measured here | server p95 + the 4G round trip, measured on phones in the 20-person test (TDD §10.3) or on staging |
| Event fan-out p95 ≤ 1 s | 233–270 ms (2,000 viewers, 50 bids/s); 352 ms (5,000 sockets, one gateway) | **Met at the sizes measured**; not measured at 20,000 × 200 bids/s (with S1 on Linux) |
| Close latency ≤ 1 s (deadline → `closed`) | engine drift 53–83 ms; at the viewers p95 ≤ 204 ms | **Met at the sizes measured.** During an outage the bound is D10's instead (C1–C4) |
| 99.9 % availability during live drops | can't be measured before launch | C1–C5 show what each failure costs and that each recovers; the SLO and its alert are B12a |

Also owed before launch: S3 at size (criterion 4b, and D9's audit-lock decision), S4 at launch size (B12c's
batched-cancel decision), S2 (20 drops at once) and K (the knee with 1, 2 and 4 API processes). Each is one
`make load SCENARIO=…` (about 70 min in all; S1 and S2 need Linux at 20,000 viewers).

## Reviews

Four reviewer agents read `git diff main...task/B12` after the first evidence runs (no High finding in any).
Their findings and what became of each; "B12c" means written into `docs/tasks/B12c/spec.md`.

**ledger-money**

| # | Finding | Outcome |
|---|---|---|
| F1 M | S4 could pass without a cancel | fixed: S4 asserts 200 + CANCELLED (`DROP_CANCEL_MAY_FAIL=1` accepts a refused cancel, then nothing may be refunded) |
| F2 M | "no 409 wrote a bid" was checked nowhere | fixed: every answer is held to `bid_attempts` for its key (`Run._answers_match`) |
| F3 M | C3 forbade the 500 that D5 prescribes; no end-to-end test of a replay | fixed: a 500 is allowed when a lost COMMIT explains it (request id), and is retried with its key |
| F4 L | S4's phase-1 server errors weren't checked | fixed: both phases go through `Run.check` |
| F5 L | refund counts global, compared with client 201s | fixed: per drop, against the DB's paid bids |
| F6 L | spend counters after a cancel unchecked | S4 checks them against the ledger; the invariant is B12c |
| F7 L | lock-timeout and problem 503s ignored `committed_here()` | fixed: one rule for every 503 (`errors._shed`), the documented exceptions opt in (`db.allow_busy_after_commit()`) |
| F8 L | only `tx()` marks a commit | fixed: `tests/meta/test_commits_go_through_tx.py` |
| F9 L | the cancel runbook had no 500 case | fixed |
| F10 L | the worker's statement timeout and a stalled synchronous standby | runbook note; the decision is B12c |

**concurrency-clock**

| # | Finding | Outcome |
|---|---|---|
| M1 | connect failures classified by exception type (`localhost`, EHOSTUNREACH → 500) | fixed: the engine's connect (since the second round, the dialect's `async_creator_fn`) marks every failure to reach the server (`DatabaseUnreachableError`); a `localhost` test |
| M2 | no connect or statement timeout (a black-holed database → the ingress's 504) | connect: fixed (2 s); statement timeout and a black-hole switch: B12c |
| M3 | C3 forbade the prescribed 500 | fixed (as F3) |
| M4 | C3's 5 s bound was never exercised | fixed: 3 s outage, the drop due inside it, the precondition asserted |
| M5 | transport failures and dead processes passed | fixed: unanswered requests, process liveness and `unhandled_exception` lines fail a run |
| L1 | C1's overdue-close path wasn't exercised | fixed: the standby is paused for the kill, the drop is overdue before anyone leads |
| L2 | C2/C4's viewer-side bound was never asserted | fixed: a watched quiet drop whose deadline the fault moves into itself |
| L3 | a COMMIT that never left is "outcome unknown"; the in-flight case is untested | B12c |
| L4 | lock-timeout and cap 503s ignored `committed_here()` | fixed (as F7) |
| L5 | the commit flag in a `ContextVar` missed child tasks | fixed: one mutable holder per request |
| L6 | `close_time_wrong` is true by construction | B12c: the `deadline_at = last bid's deadline_after` invariant |
| L7 | the no-leak test didn't test the same context | fixed: through `httpx.ASGITransport` |
| — | `tx()` lost SQLAlchemy's closed-transaction guard; one saturated drop can drain a process's pool | B12c |

**security-privacy**

| # | Finding | Outcome |
|---|---|---|
| M1 | literal `.`/`..` segments passed the edge in a spelling nginx never matched | fixed: refused (400) at both listeners; the API 404s them too |
| M2 | the guards missed admin paths under a uvicorn `root_path` | fixed: the guards check the route path as Starlette routes it |
| M3 | the image's own `nginx.conf` and port-80 `default.conf` stayed active | fixed: the repo's `nginx.conf` replaces it (16,384 connections a worker, no stock server) |
| L1 | the forwarding-header test couldn't tell "set" from "append" | fixed: the probe records what a process got for a forged request |
| L2 | gaps in the PII scan | fixed: prefix windows, the run's phones in every spelling, missing/empty logs, client outputs, configs 0600, the ingress scan at fixture teardown |
| L3 | a client-chosen `X-Request-ID` passed the edge | fixed: the edge's own id, logged at nginx |
| L4 | keep-alive race between nginx (60 s) and uvicorn (5 s) | fixed: 4 s upstream keep-alive |
| L5 | the edge's own errors were HTML, its 429 had no `Retry-After` | fixed: problem+json, no-store, `Retry-After` on 429 |
| L6 | a refused WebSocket logged an ERROR and answered 500 | fixed: closed with 1008 |
| L7 | a global `OSError` handler turned any network error into "nothing changed" | fixed: only `DatabaseUnreachableError` |
| L8 | envsubst rendered every defined variable | fixed: `NGINX_ENVSUBST_FILTER=^DROP_`, tested with decoys |
| L9 | S4 dropped phase-1 tokens from the scan | fixed: every phase's tokens |

**contract-keeper**

| # | Finding | Outcome |
|---|---|---|
| M1 | the ingress's 429 on public log reads was undeclared and not problem+json | fixed: declared on the three operations, problem+json with `Retry-After` |
| M2 | D6 wasn't in the contract or the CHANGELOG | fixed: the admin endpoints rule, `servers` descriptions, the admin console's call-out |
| L1 | CHANGELOG wording ("wording only", "as with every 503") | fixed |
| L2 | the operation 503 texts named only lock waits | fixed |
| L3 | the 500 sentence (saved in part; refresh; bids) | fixed |
| L4 | "now answers 503" claimed too much | fixed in code (classified at the connect) and in the wording |
| L5 | ADR-017 claimed more than the code did | fixed: the code now does what the ADR says, with the documented exceptions named |
| L6 | the guards' 404s lacked `Cache-Control: no-store` | fixed |
| L7 | the ingress's own answers weren't in the contract | fixed: a convention line |
| L8 | 24 of 38 operations don't declare a 503 | B12c (additive) |
| I1–I4 | the 2 s bound in the CHANGELOG; `tx()`'s kept error; the global handler; 25006 inside `snapshot()` | I1, I3 fixed; I2 needs nothing; I4 B12c |

**Second round.** The same four reviewers re-read the fix commits (504bf14, dafa9f0, 75cdc50), read-only,
before the final gates. Every first-round finding was fixed or moved as the tables say, except the three
below that only the second round showed to be incomplete. Their new findings, all fixed in 5d34b41 unless
the outcome says otherwise:

| Reviewer | # | Finding | Outcome |
|---|---|---|---|
| money, concurrency | M | C3's same-key retries (3 × 1 s) all landed inside the 3.3 s outage, so a lost COMMIT would end undecided and skip the check | fixed: retried until a decision or 30 s; a run fails if a key that may have committed never gets one. (The recorded C3 had no unsure answer at all, so its result stands) |
| money, concurrency | L | the connector built asyncpg's options itself: several hosts, `prepared_statement_cache_size` (a 500 on every request) and a refused certificate (a 503 forever) broke | fixed: SQLAlchemy's dialect parses the URL again (`async_creator_fn`); a refused certificate stays an error |
| concurrency | L | C3's precondition couldn't fail; its lower bound was missing | fixed: the close must come after the cut |
| money, concurrency | L | C2/C4's viewer assertion ran before `Run.check` (an uncommitted edit) | fixed: asserted after |
| concurrency | L | C3's sampler stopped at the fault; a process that hangs or exits badly at shutdown passed | fixed |
| money | L | an undecided bidder re-entered K's next step with the same number | fixed: it retires |
| money | L | S4's spend query lets a `DISPUTE_REFUND` give limit room back, `refund_spend` doesn't (latent) | B12c decides |
| contract | M | the admin ingress's own answers (404 off `/admin/*`, its 403 outside the allowlist) weren't in the contract; the console guidance was incomplete | fixed in the contract and CHANGELOG |
| contract | L | the admin body limit is 64 KiB, the contract said 16 | fixed |
| contract | L | nginx's 414, its "header too large" 400 and its 502/504 are HTML without `Cache-Control` | written in the contract; the problem+json mapping is B12b |
| security | L | `/v1/live` at `crit` still logged the ALERT lines of a socket flood, which quote the ticket | fixed: `emerg` |
| security | L | a `#` in the path got past the refusal (nginx ends the path there, uvicorn drops the fragment) | fixed, tested |
| security | L | the API didn't drop uvicorn's WebSocket request line (IP and query); the test processes ran at `warning`, so no scan saw INFO lines | fixed: the filter in the API, the processes at uvicorn's own level |
| security | L | refused requests were logged as `/_drop/400` | fixed: the path as sent, cut at the query |
| security | L | the admin listener answers before it checks the source | B12b |
| security | L | scan gaps: tail leaks, client outputs 0644, secrets the clients received, personal data, container logs | windows and 0600 fixed; the rest B12b |
| security | L | the `root_path` unit test didn't model uvicorn's `raw_path`; only `proxy_api.conf` was probed | fixed (under a root_path the guard fails closed, now asserted); the three snippets are checked; probing the other two is B12b |
| security | L | `DatabaseUnreachableError` hid its cause in the log | fixed: every logged error names the type it wraps |

**Found while fixing:** the lock-timeout part of F7 first broke the payment webhook's documented 503
(`tests/contract` caught it): the explicit opt-in came from that. The ingress's new error pages first turned
nginx's own 400 for a request it can't parse (`%00` in the path) into a 500 ("empty URI in redirect to named
location"): 400 is a path location now, and the test covers it.

## Deviations from the plan
- **The load reruns were dropped** (your call, 25 Nov, to save time): criterion 4b is not shown and 4c is open;
  S2, S3, S4 and K have no run at size. The harness is checked by smoke-size runs and a small S4.
- **S1 at 12,000 viewers, not 20,000**, on this laptop (the macOS port ceiling), and neither S1 attempt measured
  the server (above).
- **Contract 0.12.2 is more than wording:** D5 turns a 500 into a 503 (same statuses, same retry rule), and the
  reviews added D6's admin address, the ingress's own answers and the 429 on three public reads. Still a patch:
  nothing breaks a client written for 0.12.1 (`contracts/README.md`'s rule; the contract review agreed).
- **Every 503 after a commit is a 500**, not only an unreachable database's (money review F7): wider than D5 as
  planned. The two routes whose contract documents a 503 after a commit opt out in code.
- **Plan §4.3 said no spelling of `/v1/admin` reaches the API:** per the security review, a literal
  `/v1/admin/../drops` would have (nginx matches the normalised path but forwards the path as sent; the public
  API's guard would then have answered 404). It is refused at the edge now, and tested.
- **C1 pauses the standby** for the kill (the plan: SIGKILL the leader a second before a deadline), so the
  overdue-close path runs every time; **C3 holds the outage 3 s** (the plan: as fast as the switch).
- **Beyond plan §4.4**, every run also checks each answer against what was stored for its key, that every
  request got an answer, that no process died, and that no unhandled exception was logged.
- **Not in the plan:** `DB_CONNECT_TIMEOUT_S` (2 s on the API), the API's `api_started` log line, the ingress's
  own `nginx.conf` and problem pages.

## Follow-ups
- **You:** review the runbooks (criterion 3); decide the 200 bids/s target (gap plan); Q1 (Linux hardware for
  S1/S2 at 20,000 viewers) and Q2 (disk: 5.3–5.6 GiB free during these runs) are still open.
- **Before merging:** `make chaos` (about 10 min), so the checks 5d34b41 made stricter run once.
- **Before launch, `make load`:** S3 at size (criterion 4b, D9), S4 at launch size (B12c's batched-cancel
  decision), S2, K; S1 and S2 on Linux at 20,000 viewers.
- **B12a** (observability), **B12b** (security), **B12c** (money and capacity, including the review items above)
  have their specs; the telebirr items stay in the telebirr phase.
