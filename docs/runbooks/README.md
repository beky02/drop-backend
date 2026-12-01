# Runbooks (B12)

What to do when something breaks, for whoever is on call. Each runbook says how you notice, what to check,
what to do, how to confirm it's fixed, and which test exercises the same failure (`make chaos`, plan §4.2), so
the steps here are the ones the system was seen to recover with.

| Runbook | When |
|---|---|
| [engine-failover.md](engine-failover.md) | The drop engine stopped, hangs, or two think they lead |
| [postgres-failover.md](postgres-failover.md) | The primary database is gone or must be switched |
| [redis-outage.md](redis-outage.md) | Redis is down, restarted, or cut a gateway |
| [gateway-restart.md](gateway-restart.md) | A live gateway died, is restarted, or is deployed |
| [cancel-a-drop.md](cancel-a-drop.md) | A drop must be cancelled (or postponed, paused, resumed) |
| [restore-backup.md](restore-backup.md) | Data must come back from a backup; the quarterly restore drill |
| [db-clock-step.md](db-clock-step.md) | The database host's clock jumped |
| [paid-flags.md](paid-flags.md) | A paid flag goes on (or off) in production; the safer-play guard refuses paid play (B20d) |
| [render-staging.md](render-staging.md) | The Render staging (B28): first deploy, smoke checklist, later deploys, free → paid, secrets |

Not here yet:
- **Payment mismatch** (one entry per `finance_cases` kind): with the telebirr phase (B12 plan D1), once B09f
  lets finance close a case. `TOPUP_ENABLED` stays OFF until then.
- **Lifting a self-exclusion set with a stolen token** (B04 follow-up): needs a two-admin route or procedure;
  B12b decides.

General rules, whatever the incident:
- **The database decides.** Never fix a drop, a bid or a balance by hand in SQL. Money and drop state change
  only through the API, the engine or a reviewed migration (CLAUDE.md rules 2–4). If something looks wrong in
  the money, stop and run the invariants first (`make invariants` against the read-only role).
- **Two people** for anything that pauses, cancels or moves money (ADR-013).
- **Write it down**: what you saw, what you did, at what time (Addis), in the incident note. Ids only: never a
  phone number, a token or a ticket (rule 11).
- **After any incident**, run the invariants (`make invariants`, or wait for the nightly) and check that every
  drop that ended meanwhile has `closed_at = deadline_at` (the `close_time_wrong` invariant).
