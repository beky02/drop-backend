# B09d — Webhook and worker hardening — plan

Branch `task/B09d` from `main` at 19320be. **Approved 23 Nov 2026 with the readings below, time limit kept at 1.5 h**
(16:07–17:37). Reading and this plan took about 25 minutes (15:38–16:05) before that. My estimate for everything below is
about 2½ hours, so see §7.

## In short

B09g removed R10, the evidence scope, criterion 2 and the dependency on B09a. There is one webhook now. A signed
refund notify on it is kept, flagged and holds the order's credit. **So no decision is left to ask.** What is left:

- A replay of a finished message does no database work. Webhooks get a few slots of the pool, so they can't take
  the connections bids need.
- A copy that can be read when the stored ones couldn't is stored once more and processed.
- Every other spelling of `/v1/webhooks/…` is 404.
- The worker discards a malformed queue entry and keeps going. Today one entry can stop it.
- No driver or payload text in worker logs, exported traces or the Postgres log. `drop_readonly` can't read the
  digests or the claims.
- `webhook_messages` only moves forward. A cut-off body's socket is closed.
- Real storage figures and an alert on growth.

What I found while reading (each was reproduced by the B09 probe or by reading arq 0.28):

| Finding | Today |
|---|---|
| S2-1 | Every replay takes a pool connection, an advisory lock and a transaction. Copies of one message queue on that lock while holding their connections. A replayed refund notify also takes the user's wallet lock each time, so it can make that user's bids 503. |
| S2-6 | `{"t":"x",…}`, `{"f":[],…}` or `{"et":"x",…}` get past `deserialize_job`. arq then raises a `TypeError` outside its own `try` (`enqueue_job_try > job_try`, `self.functions[[]]`, `start_ms - enqueue_time_ms`). `_poll_iteration` re-raises it through `t.result()`, the worker stops, and on restart it reads the same entry again. |
| S2-9 | Once 3 malformed copies are stored, a copy that parses is processed from the first stored row. That row reported nothing, so `require_payment_report` refuses PAID: a 500 for good. A parser fix after a `WEBHOOK_MALFORMED` case, which is exactly when this happens, never lets the payment through the notify. |
| S2-10 | arq logs `! … failed, IntegrityError: <message>` with the traceback. asyncpg's message carries `DETAIL: Key (telebirr_trade_no)=(…)`. |
| S2-11 | Instrumentations put `str(exc)` into span events (`exception.message`, `exception.stacktrace`) and into status descriptions. `init_tracing` exports them as they are. |
| S2-12 | `_mark_paid` relies on the unique index in a race. Postgres then logs the trade number in `DETAIL`. `drop_readonly` can read `webhook_messages.digest`, `payment_events.body_sha256` and all of `idempotency_claims`. |
| S2-13 | `drop_app` has `UPDATE` on all of `webhook_messages`: it can set `copies` back, clear `processed_at` or swap `first_event_id`. |
| S2-14 | After a 400 for a body that timed out or was too large, the socket stays open. A client that keeps dribbling bytes keeps uvicorn's keep-alive timer from firing. |

## 1. Readings (say if you want another one)

1. **"Finished"** means nothing is left to do: the message was processed (or, if malformed, flagged and its hold
   taken) **and its 3 copies are stored**. Copies 2 and 3 are still stored and processed, as contract 0.10.1 says
   and as B09 criterion 1's test expects (`test_same_notify_three_times_one_credit`: three stored events).
   Criterion 8 asks for that test to keep passing. So a replay flood costs at most two transactions per message,
   cluster-wide, and nothing after that.
2. **"Opens no transaction"**: answered from the process's memory, with no statement at all. After a restart the
   first replay of a message in that process costs one `SELECT` on an autocommit connection (no `BEGIN`, no lock,
   no write). After that it is in memory too. The memory is a bounded LRU of 10,000 digests per process (about
   1 MB), and each entry only ever moves forward.
3. **"Own pool or semaphore"**: a semaphore. `WEBHOOK_MAX_IN_FLIGHT` (default 4) slots per process, for all of a
   webhook's database work, verified or not. A request beyond that gets 503 + `Retry-After: 1` at once, which the
   contract already declares. telebirr retries, and reconciliation catches a notify lost meanwhile. With the API's
   pool of 10 + 10, bids keep at least 16 connections. Reading the body, checking the signature, the rate limit and
   the memory lookup happen before a slot is taken. An own pool would add 4 Postgres connections per process and
   bound nothing more.
4. **"Misdirected ones go through the same path"**: there is no second URL since B09g. I read it as: the signed
   refund notify on the payment URL is a "malformed-finished" message like any other.
5. **"Parses better"**: the same signed fields give the same parse with the same code. The case is a parser that
   changed between copies (a fix after a `WEBHOOK_MALFORMED` case). Rule: the first copy that parses is stored as
   its own row even after 3 copies, at most once per message (`parsed_event_id`, set once). The payment is
   processed from that row. Storage per message is then at most 4 rows.
6. **"Otherwise different spelling"** of a webhook path: percent-encoding anywhere, another case, an empty segment
   (`//`) or a trailing slash, which today is a 307 redirect. All are 404, and nothing is stored. I apply the same
   stricter rule to `/v1/admin`, which today catches only percent-encoding and case. Say if admin should stay as it
   is. A query string isn't part of the path, so I leave it alone.
7. **"The digests" and "the claims"** for `drop_readonly`: `webhook_messages.digest`, `payment_events.body_sha256`
   and the whole of `idempotency_claims`. The nightly invariants read none of them. `idempotency_keys.request_hash`
   isn't named, so it stays readable (listed as a follow-up).
8. **"An alert on growth"**: an hourly worker job counts the unverified rows of the last hour, through the
   primary key's range (ids are UUIDv7, so no scan of the whole table). Above `WEBHOOK_UNVERIFIED_ALERT_PER_HOUR`
   (default 1,000, about 1 MB) it sends the Sentry warning `unverified webhook bodies growing`. Unlike the
   per-process alert at the limit, it sees every process, and a Redis outage.
9. **The Postgres log.** I avoid the trade-number violation in the code. Before its check, `_mark_paid` takes a
   transaction-scoped advisory lock on the trade number, so the second of two racing settles sees the first's
   commit and never reaches the unique index. The `IntegrityError` catch stays as a fallback. The lock order
   becomes **wallet → topup_orders → the trade number's advisory lock**. Nothing waits on anything while holding
   that lock, and it is the last lock taken. `infra/README.md` also gets `log_error_verbosity = terse` for
   production as a second line of defence. That is a superuser setting, so it is a deployment step, not a migration.

## 2. Conflicts between documents (not resolved silently)

1. **CLAUDE.md rule 3** still says "Payments (ADR-015): wallet → topup_orders → return_refunds". `return_refunds`
   is retired (B09g), and reading 9 adds the advisory lock. I'll update ADR-015 and the topups README. I'll
   **propose** the CLAUDE.md edit in the report and not make it, as B09g did.
2. **The spec still lists B09a as a dependency** in its header. Its banner says that dependency is gone. I follow
   the banner.
3. **ADR-015** says "(Intended; not yet true for the work per copy: B09d.)" and the B09 report says "about 200 MB a
   day". This task replaces both with measured figures (§3.8).
4. **Criterion numbering**: criterion 2 is gone (B09g). I keep the spec's numbers 1, 3–8 so the report maps
   one-to-one.

## 3. Design

### 3.1 Replays (S2-1): `webhooks.py`, `router.py`
- `handle()` order: digest → **memory** (a finished copy of this kind: processed, or refused if this copy doesn't
  parse) → answered → **slot** → one autocommit read of the message → finished? remember it, answer → else the
  write path as today (advisory lock, store up to 3, process).
- `Finished` is set in memory only from what the database said: `copies = 3` and `processed_at` (this copy
  parses) or `refused_at` (it doesn't).
- The unverified store also takes a slot, after its rate limits.
- `app.state.webhook_in_flight = InFlightCap(settings.webhook_max_in_flight)`.

### 3.2 Suppression (S2-9)
- `webhook_messages.parsed_event_id`: the first copy whose parse reported a state. It is set once, and also as a
  4th row when the 3 copies are all malformed. The payment is processed from `parsed_event_id`.
- `webhook_messages.refused_at`: the malformed handling is done (case opened, refund hold taken). It is set once.
  A refused message still lets a copy that parses through.

### 3.3 Path guard (S2-5): `api.py`
`AdminPathGuard` becomes `RawPathGuard` for `/v1/admin` and `/v1/webhooks`. Under either prefix (matched
case-insensitively on the decoded path), the raw path must equal the decoded one, the prefix must be in its own
case, and there may be no empty segment and no trailing `/`. Otherwise 404 before routing.

### 3.4 Worker queue (S2-6): `worker.py`
`deserialize_job` returns only the shapes arq writes. A job is exactly `t` (int ≥ 0 or null, not bool), `f`
(`[a-z_][a-z0-9_]{0,63}`), `a` (list), `k` (object), `et` (int ≥ 0). A result record has those plus `s` (bool),
`r`, `st`/`ft` (int ≥ 0) and optional `q`/`id` (str). Anything else raises, and arq discards the entry as
"deserializing failed".

### 3.5 Privacy (S2-10, S2-11, S2-12)
- **Worker logs:** a `logging.Filter` on `arq.worker`, `arq.jobs`, `arq.connections` and `arq.utils`, installed in
  `startup` after arq's own `dictConfig`. Exceptions in a record's args become their type name. `exc_info` becomes
  a text of frames and exception types without messages (the same as `safe_error_fields`).
- **Traces:** `init_tracing` wraps the OTLP exporter in `ScrubbingSpanExporter`. On export, exception events keep
  `exception.type` and `exception.escaped` only, and an error status keeps its code without its description.
- **Postgres log:** reading 9.
- **`drop_readonly`:** column grants on `webhook_messages` without `digest` and on `payment_events` without
  `body_sha256`. `idempotency_claims` is revoked.

### 3.6 Dedupe state (S2-13): migration `0010_webhook_hardening`
- `ADD COLUMN parsed_event_id uuid REFERENCES payment_events` and `ADD COLUMN refused_at timestamptz`. Backfill
  `parsed_event_id = first_event_id` where that event reported a state.
- `REVOKE UPDATE … FROM drop_app`, then `GRANT UPDATE (copies, processed_at, parsed_event_id, refused_at)`.
- `webhook_messages_forward_only` trigger (BEFORE UPDATE). `copies` never goes down. `processed_at`,
  `parsed_event_id` and `refused_at` go from NULL to a value only, and never change after that. `route`, `digest`,
  `first_event_id` and `created_at` never change. A `TRUNCATE` trigger refuses. There is still no `DELETE` grant.
- The readonly grants of §3.5.
- Downgrade: refuses while any `webhook_messages` row has `parsed_event_id` or `refused_at` set (0008's rule:
  don't lose payment data). Otherwise it restores 0009's grants.
- 0006–0009 are not edited.

### 3.7 Sockets (S2-14)
`ProblemError` gets `close: bool`. The handler then adds `Connection: close`, and uvicorn closes the socket after
the answer (h11 and httptools both honour it). This is set on the deadline 400, and on the 400 or 429 for a body we
didn't read to its end.

### 3.8 Storage (S2-15)
A test measures the bytes per unverified row (8 KiB bodies, 1 KiB kept, with indexes) and writes
`build/b09d_storage.json`. ADR-015, B12 and `infra/README.md` get the figures:

- at the global limit, 120 a minute, which is 172,800 rows a day;
- in a Redis outage, each API process's own windows, so N times that;
- signed messages: at most 4 rows each.

The alert is reading 8.

### 3.9 Contract 0.10.2 (patch, wording only; first commit)
Changes to the webhook's description:

- only the plain spelling reaches it;
- finished copies are answered without being stored or processed;
- a copy that reads when the stored ones didn't is stored once and processed;
- after a body that didn't arrive whole, the connection is closed;
- the 503 also covers too many notifies in progress.

**Frontend:** nothing (clients never call it). The API's `version` is bumped to match.

## 4. Criteria → tests

Failing tests come first, as `xfail(strict=True)`, starting from `docs/tasks/B09/probes/security.py.txt` (N1, N5,
N6). Each fails on the behaviour, not on a missing name. The fix commits remove the marks.

| # | Criterion | Test(s) | Fails today because |
|---|---|---|---|
| 1 | A finished replay opens no transaction | `tests/integration/test_b09d_webhooks.py::test_processed_replay_runs_no_statement` (probe N1's listener: 0 statements, 200, nothing stored); `::test_refused_replay_runs_no_statement[malformed, refund]` (0 statements, 400, no wallet lock); `::test_after_a_restart_one_autocommit_read` (a new app on the same DB: 1 `SELECT`, no `BEGIN`, then 0) | 3 and 5 statements per copy |
| 1 | Flood: an honest bid before the deadline is accepted, as under forged bodies | `tests/concurrency/test_b09d_flood.py::test_honest_bid_accepted_under_a_replay_flood` (live drop, 200 replays in flight the whole time, honest bid 300 ms before the deadline → 201 and wins); `::test_honest_bid_accepted_under_a_forged_flood` (the baseline, passes today); `::test_webhooks_hold_at_most_their_slots` (uncached copies: the pool's checked-out connections from webhooks ≤ 4) | replays take the bid pool's connections and queue on the lock |
| 3 | Three malformed copies don't suppress a parsed one | `test_b09d_webhooks.py::test_three_malformed_copies_dont_suppress_a_parsed_one` (3 copies refused by the parser, then the same signed fields with a parser that reads them → 200, credited, `paid_event_id` is the new row, which reported PAID; 4 rows; a 5th copy runs 0 statements) | 500, nothing credited |
| 4 | Every other spelling of a webhook path is 404 | `test_b09d_webhooks.py::test_other_spellings_are_404[…]` (raw ASGI scopes: `%77ebhooks`, `webhooks%2Ftelebirr%2Fpayment`, `%76%31`, `paymen%74`, `WEBHOOKS`, `V1`, `//`, a trailing `/` → 404, nothing stored); `::test_plain_spelling_still_works`; `tests/integration/test_admin_auth.py` keeps passing (admin spellings) | four spellings reach the route, a trailing `/` is 307 |
| 5 | Malformed queue entries are discarded, the worker keeps running | `tests/integration/test_b09d_worker.py::test_bad_entries_are_discarded_and_jobs_run` (a real arq `Worker` on Redis: probe N6's four, plus non-UTF-8, a list, a bool try and a long name, then two good jobs → `main()` returns, both ran, the bad keys are gone); `tests/unit/test_worker_queue_shape.py::test_refuses[…]`, `::test_round_trips_jobs_and_results` | `TypeError` out of `run_job` stops the worker |
| 6 | No payload marker in worker logs, traces, the Postgres log; `drop_readonly` can't read the digests | `test_b09d_worker.py::test_failed_job_logs_no_payload_text` (a job raising an asyncpg-style error with the marker in its message and `DETAIL` → the captured records have the type and frames, not the marker); `tests/unit/test_b09d_tracing.py::test_exported_spans_carry_no_exception_text`, `::test_init_tracing_wraps_the_exporter`; `tests/integration/test_b09d_privacy.py::test_trade_number_race_leaves_nothing_in_the_postgres_log` (K-10's race with marker trade numbers, then the container's log); `::test_webhook_cases_leave_no_payload_in_the_postgres_log` (malformed, refund, conflict, mismatch, unknown order); `::test_readonly_cannot_read_digests_or_claims`; `tests/integration/test_invariants.py` keeps passing | the marker is in all three; the reads succeed |
| 7 | The app role can't rewind dedupe state | `tests/integration/test_b09d_db_guards.py::test_app_role_cannot_rewind[…]` (`copies` down, `processed_at`/`refused_at`/`parsed_event_id` cleared or changed, `first_event_id`/`digest`/`route` changed, `DELETE`, `TRUNCATE` → refused); `::test_forward_moves_are_allowed` | all of the updates succeed |
| 7 | A timed-out body's socket is closed | `tests/integration/test_b09d_socket.py::test_cut_body_closes_the_socket[h11, httptools][deadline, too_large]` (real uvicorn on a free port; raw socket; 400 with `connection: close`, then EOF within 1 s while the client keeps sending) | open until keep-alive, longer while bytes come |
| 8 | B09 criteria 1 and 2 still pass | `test_payment_webhook.py::test_same_notify_three_times_one_credit`, `::test_repeat_with_a_new_signature_one_credit`, `::test_forged_notify_stored_no_credit_400[…]`, `tests/concurrency/test_payments_concurrency.py`, `test_b09_review_webhooks.py`, all unchanged | (guards) |
| — | Storage figures, growth alert | `tests/integration/test_b09d_storage.py::test_unverified_row_size` (writes `build/b09d_storage.json`; guard < 1,500 B a row); `::test_growth_alert_fires_once_over_the_threshold` and `::test_growth_alert_quiet_below_it` | (new) |

Review: `security-privacy`, one pass, on this task's diff. What it finds that is new becomes a listed task. If it
shows a criterion isn't met, I report that to you.

## 5. Files

| File | Change |
|---|---|
| `contracts/openapi.yaml`, `contracts/CHANGELOG.md` | 0.10.2, the webhook's wording (§3.9) |
| `migrations/versions/0010_webhook_hardening.py` | §3.6 and the readonly grants |
| `app/modules/topups/webhooks.py`, `repo.py`, `router.py` | memory, slot, autocommit read, `parsed_event_id`, `refused_at`, `Connection: close` |
| `app/modules/topups/payments.py`, `repo.py` | trade-number advisory lock in `_mark_paid` |
| `app/entrypoints/api.py` | `RawPathGuard`, the slot, version 0.10.2 |
| `app/entrypoints/worker.py` | `deserialize_job` shapes, the arq log filter, the hourly growth job |
| `app/shared/errors.py` | `ProblemError.close` → `Connection: close` |
| `app/shared/observability.py` | `ScrubbingSpanExporter` |
| `app/shared/logging.py` | the job-error filter (shared with `safe_error_fields`) |
| `app/shared/config.py` | `WEBHOOK_MAX_IN_FLIGHT` (4), `WEBHOOK_UNVERIFIED_ALERT_PER_HOUR` (1,000) |
| `tests/_db.py` | `pg_url` keeps its container, `postgres_log()` |
| `docs/decisions/ADR-015-payments.md` | Webhooks (replays, slots, copies), lock order, storage figures |
| `docs/tasks/B12/spec.md`, `infra/README.md` | storage figures, the alert, `log_error_verbosity = terse`, `WEBHOOK_MAX_IN_FLIGHT` |
| `app/modules/topups/README.md`, `docs/tdd.md` §7.2 (one line) | the same rules |

No new dependency. `opentelemetry-sdk` is already one.

## 6. Risks

- **The flood test is a timing test** on a laptop that steps its clock (memory: run on AC power). The deadline
  margin is 300 ms and the assertion is the bid's 201, not a latency. Without the fix the bid waits for the pool for
  seconds, so the margin is wide.
- **The memory is per process.** Behind N processes a flood costs at most one read per message per process. That
  is bounded by the genuine signed messages an attacker holds.
- **503 under a flood** can delay a genuine notify. telebirr retries and reconciliation asks within 5 minutes
  (B09b). Replays of finished messages never take a slot, so only new or unfinished messages compete for one.
- **Sockets test** depends on uvicorn internals (h11 and httptools). If one of them ignores `Connection: close`
  for a request whose body wasn't consumed, I'll close the transport explicitly and say so.
- **Stricter admin spellings** (reading 6) turn today's 307 for `/v1/admin/…/` into 404.

## 7. Order of work and the time limit

My estimate is about 2½ hours. Most of it is the failing tests and one `make verify` (about 18 minutes). At the
1.5 h limit I stop and report, done or not, in this order of value:

1. contract 0.10.2 → 2. failing tests → 3. migration 0010 → 4. replays, slot, suppression (criteria 1 and 3)
→ 5. path guard and sockets (4, 7b) → 6. worker shape and log filter (5, 6a) → 7. trace scrubber and trade lock
(6b, 6c) → 8. storage figures and alert → 9. `make verify`, review, report.

At 1.5 h I expect to be around step 6. Either keep the limit, so the rest becomes a listed task, or raise it to 3 h
so this lands in one PR.
