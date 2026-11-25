# B12a — Observability: metrics, dashboards, alerts, purges

**Depends on:** B12 (written there, plan D1 = A, 25 Nov 2026)
**Read first:** CLAUDE.md, docs/tdd.md §10.2, `app/shared/observability.py`, `app/modules/bids/metrics.py`,
`infra/README.md`, `docs/runbooks/`, `docs/tasks/B12/report.md`

## Goal
Ops can see a live drop and is woken up when it goes wrong, before the pilot: every TDD §10.2 dashboard and alert,
and every alert the B12 spec lists, from metrics the processes export through OpenTelemetry. A pilot blocker in
B12's view (close drift, outbox lag and invariant violations must page someone).

## Scope
- **OpenTelemetry metrics** (the SDK and the OTLP exporter are already dependencies; traces exist since B01):
  a `MeterProvider` next to the `TracerProvider` in `init_tracing`, the same scrubbing rules (no personal data,
  no per-user labels anywhere).
- **Bids** (`app.modules.bids.interface.add_observer`, B06, B09l): histograms of `tx_ms`, `lock_wait_ms`,
  `hold_ms` and `request_ms` per try (latency panels use `request_ms`: it includes a busy bidder's earlier tries
  and pauses; it still leaves out the router's two limit calls and the pre-checks, so it stays below HTTP
  latency), a counter of outcomes by reason code, `clock_behind_ms` (B15). Alert on the `BUSY` rate and on
  `RETRY_LIMITED` (the per-user bid limit refused a busy bid's retry).
- **Joins**: a label-free counter of join-gate refusals (B09l: they are 503 `INTERNAL`, so a 5xx SLO counts double
  taps; the counter lets the SLO subtract them).
- **Audit**: the audit lock's wait (B12 measured it by sampling `pg_locks`; S3's numbers in the B12 report).
- **Engine** (B07): actions by kind and outcome, `engine_action_busy`, close drift (`drop.closed` `driftMs`),
  relay lag (commit → publish), `engine_work_overdue`, leadership changes.
- **Gateway** (B08): sockets, subscriptions, fan-out lag (relay publish → send), the coalescing ratio, resyncs,
  close codes, `live_slow_client_closed`, ticket issue and redeem failures, `live_session_check_failed`.
- **RED metrics per endpoint** (TDD §10.2): rate, errors by status class (503 apart from 500), duration.
- **Dashboards** (Grafana JSON in `infra/observability/`): bids/s, rejection codes, lock wait on the drop row,
  deadline drift, connected sockets, outbox lag; one per live drop and one per process kind.
- **Alerts** (rules in `infra/observability/`), each pointing at its runbook:
  - TDD §10.2: outbox lag > 2 s, close drift > 1 s, a nightly invariant violation, error rate > 1 % (500s, not
    503s), payment reconciliation mismatch (with the telebirr phase).
  - B07: `engine_work_overdue`; repeated `engine_action_failed` for one drop; `engine_action_busy`.
  - B08: `live_session_check_failed`; a gateway's feed down past its grace.
  - B15 / infra README: any `bids.clock_behind`; chrony's step lines; a host whose clock and the database's
    differ by minutes (over 5 minutes every notify looks future-dated, B09).
  - B09: worker or Redis down (payments and notifications wait). The top-up alerts (`topups.reconcile_backlog`,
    `topup_waiting_with_room`, the case counts) wait for the telebirr phase.
- **Purges** (a worker job, migrator role): published outbox rows older than a retention, keeping every `drops`
  topic row a consumer still needs (B10: the notification worker reads the `drops` topic from the outbox table),
  and old `notifications` rows with them (B10 follow-up).

## Acceptance criteria
1. Every metric above is exported (tests with an in-memory metric reader), with no per-user label and no
   personal data (a test that scans the exported data points' attributes).
2. Every TDD §10.2 dashboard and alert exists as code and names its runbook; a test checks that each alert's
   expression names only metrics the code exports.
3. The purge keeps every row a consumer still needs (tests), runs as the migrator, and is idempotent.
4. A `make load` run (any B12 scenario) shows on the dashboards: a short screenshot or the exported series in the
   report.
