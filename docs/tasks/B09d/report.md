# B09d — Webhook and worker hardening — report

**Date:** 23 Nov 2026 · **Branch:** `task/B09d` from `main` 19320be · **Contract:** 0.10.2 (wording only) ·
**Migration:** `0010_webhook_hardening` · **Time:** approved 16:07, limit 17:37 (1.5 h).
**No PR:** the repository has no remote (as for B09g). **Merged to local `main` on the user's instruction**
(23 Nov 2026, "do as you recommended"), not pushed.

**Status: done, merged with a red `make verify` for known reasons.** Criteria 3–8 are met by direct tests.
Criterion 1 is met for "no transaction" by direct tests. Its flood half ("an honest bid before the deadline is
accepted") rests on the slot test (30 of 30 connections before, at most 4 after) and the zero-statement tests: the
two direct bid-under-flood tests are skipped, because they measure the test's event loop, not the pool (below).
Their redesign is in B13.

- The review found criterion 5 unmet (findings 1 and 2). You said to fix them here: fixed in 7c49e37, failing
  tests first. `make smoke-reconcile` after the fix (real API, worker and mock processes): a lost notify credited
  in 119.5 s by the worker's own cron, with no discarded job in its log.
- `make verify` at c554fe4 (after that fix) exited 2: 3,150 passed, 3 failed. Two were this task's flood tests,
  which fail whenever coverage is on. The third, `test_bid_http_p95_reported`, fails on `main` alike under
  coverage (A/B below). The flood tests are now skipped. `make verify` was not run again after that: it would still
  be red for the p95 guard, which B13 moves out of the coverage run.

## In plain words
- A replay of a message we already finished costs no database work: the process remembers it, and after a
  restart one plain read is enough.
- Webhooks use at most 4 database connections per API process. A burst waits up to a second for one, then gets
  503, which telebirr retries. Bids keep the rest of the pool.
- If our parser refused a message three times and is then fixed, the next copy goes through. Today it got a
  500 for good.
- Only the plain spelling of the webhook (and admin) paths reaches them. Everything else is 404.
- A malformed job in Redis is thrown away, and the worker keeps going. Today one could stop it. (The first
  version of the check also threw away every cron job: the review found it, and it is fixed.)
- No trade number or other payload text reaches arq's log lines, exported traces or the Postgres log. The
  read-only role can't read the digests or the claims.
- The dedupe table only moves forward. After a body that was cut off, the socket is closed.
- Storage is measured: 213 MB a day at the global limit, more while Redis is down. An hourly alert watches it.

## Criteria and evidence
Files: **W** `tests/integration/test_b09d_webhooks.py`, **F** `tests/concurrency/test_b09d_flood.py`,
**K** `tests/integration/test_b09d_worker.py`, **Q** `tests/unit/test_worker_queue_shape.py`,
**T** `tests/unit/test_b09d_tracing.py`, **P** `tests/integration/test_b09d_privacy.py`,
**G** `tests/integration/test_b09d_db_guards.py`, **S** `tests/integration/test_b09d_socket.py`,
**M** `tests/integration/test_b09d_storage.py`.

| # | Criterion | Evidence | Before the fix | Result |
|---|---|---|---|---|
| 1 | A finished replay opens no transaction | W `test_processed_replay_runs_no_statement`, W `test_refused_replay_runs_no_statement[malformed, refund]` (0 statements), W `test_after_a_restart_one_autocommit_read` (1 `SELECT` under `AUTOCOMMIT`, then 0) | 3 to 9 statements per copy, a refund replay also took the wallet | Met |
| 1 | Flood: an honest bid before the deadline is accepted, as under forged bodies | F `test_honest_bid_accepted_under_a_replay_flood`, F `test_honest_bid_accepted_under_a_forged_flood` (120 requests in flight, the bid 1.5 s before the deadline → 201 and wins); F `test_webhooks_hold_at_most_their_slots` (peak connections ≤ 4) | the two bid tests **passed already** (see deviations); the slot test peaked at **30 of 30** connections | Met by the slot and statement tests. **The two bid tests are skipped** (they fail under coverage, also for the forged baseline): redesign in B13 |
| 3 | Three malformed copies don't suppress a parsed one | W `test_three_malformed_copies_dont_suppress_a_parsed_one` (credited from a 4th row that reported PAID; a 5th copy: 0 statements) | 500 (`require_payment_report`) | Met |
| 4 | Every other spelling is 404 | W `test_other_spellings_are_404[11 spellings]`, W `test_plain_spelling_still_works`, `test_admin_auth.py` unchanged | 4 spellings reached the route (200), a trailing `/` was 307 | Met |
| 5 | Malformed queue entries discarded, the worker keeps running | K `test_bad_entries_are_discarded_and_jobs_run` (real arq `Worker` on Redis, 9 bad entries, 2 good jobs ran, the bad keys gone), Q `test_refuses[16 shapes]`, Q `test_round_trips_jobs_and_results` | `TypeError` out of arq's poll loop stopped the worker | Met after the review's findings 1 and 2: K `test_cron_jobs_still_run` (a real arq cron job runs), Q `test_every_cron_job_of_the_worker_is_accepted` (all 7), Q `test_refuses` with huge `et`, `st` and a huge try. These failed first (5 strict xfails, 7b0b4ea) |
| 6 | No payload marker in worker logs, traces, the Postgres log; `drop_readonly` can't read the digests | K `test_failed_job_logs_no_payload_text`, T `test_exported_spans_carry_no_exception_text` (through `init_tracing`), P `test_trade_number_race_leaves_nothing_in_the_postgres_log` (the container's log), P `test_webhook_cases_leave_no_payload_in_the_postgres_log`, P `test_readonly_cannot_read_digests_or_claims[4]` | the marker was in all three; the reads succeeded | Met |
| 7 | The app role can't rewind dedupe state; a timed-out body's socket is closed | G `test_app_role_cannot_rewind[10]`, G `test_forward_moves_are_allowed`; S `test_cut_body_closes_the_socket[h11, httptools × deadline, too_large]` (EOF within 1 s while the client keeps sending) | 7 of the rewinds succeeded; the socket stayed open | Met |
| 8 | B09 criteria 1 and 2 still pass | `test_payment_webhook.py::test_same_notify_three_times_one_credit`, `::test_repeat_with_a_new_signature_one_credit`, `::test_forged_notify_stored_no_credit_400[12]`, `tests/concurrency/test_payments_concurrency.py`, `test_b09_review_webhooks.py`, all unchanged | — | Met |
| — | Storage figures and alert | M `test_unverified_row_size` (`build/b09d_storage.json`), M `test_growth_alert_fires_over_the_threshold`, M `test_growth_alert_quiet_below_it` | — | Done |

The failing tests landed first (2a2dbca): 42 strict xfails, each failing on the behaviour.

## Verification
| Run | Result |
|---|---|
| New tests before the fix (2a2dbca) | 18 passed, 42 strict xfails failing on the behaviour (the passes: spellings already 404, the forged-flood baseline, the replay flood, `DELETE`/`TRUNCATE` already refused, the webhook log cases) |
| Webhook, admin and B09 webhook suites after the fix (c690341) | 123 passed |
| `make verify` at 6557aca, 16:35–16:55, on AC power, load average about 3.5 | **Exit 2: 5 failed, 3,143 passed, 1 skipped, 12 xfailed**, `app/core` coverage 100%. Ruff, mypy, contract drift, import-linter, bandit and pip-audit passed (the steps before and after pytest ran). |
| The 5 failures run alone at 16:57 | **6 passed** (the three flood tests and the three below) |

The five failures:
- `test_b09d_flood.py::test_honest_bid_accepted_under_a_replay_flood` and
  `::test_honest_bid_accepted_under_a_forged_flood`: "the bid was still waiting" after 1.2 s. The **forged**
  baseline failed too. The 120 flood tasks share the test's event loop with the bid, and under the suite's load
  the loop, not the database, is the bottleneck. These two are timing tests: on a loaded machine they say
  nothing either way. A sturdier design is a follow-up (the flood in another process).
- `test_bid_perf.py::test_bid_http_p95_reported`: 189.8 ms against 150 ms. This guard failed on `main` under
  load too (B09b, B09c reports). The bid path's only change here is `RawPathGuard`'s check of each path (a
  lowercase, a regex and a prefix test).
- `test_bid_wallet_wait.py::test_busy_wallet_is_503_records_nothing_and_the_key_works_after`: one probe wait of
  25.98 ms against 25 ms (B09c's guard; B09l lists its weaknesses).
- `test_join_concurrency.py::test_many_users_join_paid_drop`: one join got 503 from B09c's 50 ms wallet bound
  (`registrations/service.py`). Joins don't touch the webhook slots.

| `make verify` at c554fe4, 17:08–17:30, on AC power, load average about 2.5 to 3 | **Exit 2: 3 failed, 3,150 passed, 1 skipped, 12 xfailed**, `app/core` coverage 100%, ruff, format and mypy clean. The gate stops at pytest, so contract drift, import-linter, bandit and pip-audit didn't run (they passed at 6557aca). Failed: the two flood bid tests and `test_bid_http_p95_reported` (545 ms) |
| Those three again with `--cov`, as `make verify` runs them (17:31) | **3 failed**: both flood tests ("the bid was still waiting", also for the forged baseline), p95 304 ms |
| `test_bid_http_p95_reported` alone with `--cov`, A/B alternating (17:32–17:33, load 5) | `main` 216.8 and 250.1 ms, this branch 169.5 and 243.2 ms: **both fail it alike**. Without coverage it passes alone. Not a B09d regression |

**The flood tests are this task's defect.** Their 120 flood tasks and the bid share one event loop in the test
process. With coverage on, that loop is too slow for the bid to be decided within 1.2 s, for the forged baseline
as much as for replays. So they measure the loop, not the pool, and they never told the fix from no fix (they
passed before it too). What does tell them apart is the slot test (30 of 30 connections before, at most 4 after)
and the statement counts. They need a redesign with the API in its own process (real sockets), or removal.

Earlier: **`make verify` didn't run after the fix for findings 1 and 2** (it takes about 21
minutes). What ran after it: the worker's tests (30 passed: queue shapes, the real arq worker with bad
entries, a cron job and a failing job, the pickle test, the schedule) and `make smoke-reconcile` (17:06–17:08): **1 passed**, a lost notify credited in 119.5 s, asked twice. The worker's
log ran `cron:reconcile_topups` 9 times and has no "deserializing job … failed" line.

## Review
One `security-privacy` pass on `19320be..task/B09d` (read-only; it ran the deserializer against
`WorkerSettings.cron_jobs` and arq's `run_job` on a stub pool). **It found that criterion 5 is not met.** I
confirmed findings 1 and 2 myself (16:46). Nothing from it is fixed: the agreed process is one pass, and a
criterion it shows unmet goes to you.

| # | Severity | Finding | Criterion | Confirmed | Status |
|---|---|---|---|---|---|
| 1 | **Blocker** | `deserialize_job` allowed no colon in the function name, but arq queues every cron job as `cron:<name>`. All 7 of `WorkerSettings.cron_jobs` are refused: reconciliation, waiting credits, settlement, invariants, free tokens, the heartbeat and the new growth alert would never run, with an ERROR line each tick. My tests used plain names only, and the one test that runs the real cron (`tests/smoke/test_reconcile_smoke.py`) isn't in `make verify`. | 5 not met | yes, 7 of 7 refused | **fixed** (7c49e37) |
| 2 | High | `et` (and `st`, `ft`) have no upper bound. `"et":999999999999999` passes, then arq's `ms_to_datetime` raises outside its own `try` and stops the worker again. | 5 not met | yes, accepted | **fixed** (7c49e37) |
| 3 | Medium | A queue member scored `-inf` stops the worker (`int(score)` in arq's `start_jobs`), and 100 members scored `0` starve every job. Both are scores, which the deserializer never sees. Both need Redis write access. | 5 as worded | by reading | open (proposed as a listed task) |
| 4 | Low | A copy that arrives while copy 3 is still settling runs settle again (idempotent, inside a slot). So does every copy of a message whose processing keeps failing. | 1 met as read | by reading | open |
| 5 | Low | `drop_app` can INSERT a `webhook_messages` row already marked finished for a message that hasn't come yet, which would suppress it. The trigger covers updates only. | 7 met as worded | by reading | open (needs migration 0011) |
| 6 | Low | Two wrong comments in `webhooks.py`: "503 at once" (it waits 1 s), "about 1 MB" (measured about 1.95 MB). | — | yes | **fixed** (B09d close commit) |

Fix proposed for 1 and 2 (about 15 minutes, within the time limit if you say so now): only the registered names
(each function's and each cron job's `cron:` name) and `et`/`st`/`ft` up to `datetime`'s limit, with the 7
cron names and the huge times in the unit test's lists, failing first. Then `make smoke-reconcile` once.
**You said to fix 1 and 2 here (17:03). Done in 7c49e37**: a name may carry arq's `cron:` prefix (an unknown
name is still arq's own "function not found"), and `et`, `st`, `ft` are at most 2100-01-01, a try at most 1,000.

Where it found nothing: worker logs, traces and the Postgres log (rule 11), `drop_readonly`'s grants, what
the memory can answer, the cost of a replay or a flood, the path guard (no bypass found, `%0A` included),
the trigger and grants against rewinds, and the sockets.

## Deviations and things you should check
- **The slot waits up to 1 s before its 503** (`WEBHOOK_SLOT_WAIT_S`). The plan said "503 at once". With that,
  12 genuine copies sent at once got eight 503s (`test_concurrent_copies_are_still_three`), and so would any
  burst of real notifies. A waiting request holds its socket, not a connection, so the cap on connections is
  the same.
- **The two flood tests didn't fail first.** Without the fix a processed replay takes a connection for about
  2 ms, so the pool turned over fast enough for the bid. The work per replay (criterion 1's statement counts)
  and the connections held (the slot test: 30 of 30) did fail first. The bid tests stay as guards.
- **The slot test first failed on its own setup**: 40 open top-ups hit the balance cap. I changed it to unknown
  orders and ran it on the red commit (2a2dbca), where it failed on the behaviour (30 connections). Then it ran on
  the fix.
- **Existing tests changed** because 0010 changes grants and columns: `test_db_roles.py` (the read-only role's
  tables; `drop_app` has `UPDATE` on `webhook_messages` by column only) and `test_migrations.py` (two
  columns).
- **Admin paths are stricter too** (plan reading 6): a trailing slash or `//` under `/v1/admin` is now 404, not
  a redirect.
- `tests/_db.py`'s `pg_url` keeps its container, so `postgres_log()` can read the server's log.

## Follow-ups
- **B09m** (listed): the review's findings 3, 4 and 5 (bad queue scores, settle run again by a copy that arrives
  mid-settle, an INSERT of a row already finished; 5 needs migration 0011). ADR-015 notes finding 4.
- **B13** (proposed): `make verify` without the timing guards (they run under coverage and measure it), a
  `make perf` with an A/B against `main`, and the flood tests redesigned with the API in its own process.
- `idempotency_keys.request_hash` is still readable by `drop_readonly` (plan reading 7: not named here).
- `log_error_verbosity = terse` in production is a deployment step (`infra/README.md`). It isn't checked anywhere.
- The memory is per process: N processes cost at most one read per finished message each.

## Proposed CLAUDE.md edit (not made)
- Rule 3: "Payments (ADR-015): **wallet → topup_orders → return_refunds**" becomes "Payments (ADR-015):
  **wallet → topup_orders → the trade number's advisory lock**" (`return_refunds` is retired since B09g).
