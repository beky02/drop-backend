# B09d — Webhook and worker hardening

> **Done 23 Nov 2026, merged to local `main`** ([report](report.md)): criteria 3–8 met by direct tests, criterion 1
> by the slot and statement tests (the two bid-under-flood tests are skipped, redesign in B13). The review's
> findings 3–5 are [B09m](../B09m/spec.md).

> **Reduced by [B09g](../B09g/spec.md) (22 Nov 2026):** there is one webhook, and a refund notify is only kept and flagged, so **R10, the
> evidence scope, criterion 2 and the dependency on B09a are gone**. The rest stands.

**Depends on:** B09, B09a (the durable word of success)
**Blocks:** exposing the webhook URLs publicly, and `TOPUP_ENABLED`
**Read first:** CLAUDE.md, TDD §7.2, ADR-011, ADR-015, `docs/tasks/B09/review-2.md`, `infra/README.md`

## Goal
Replays and junk can't cost unbounded work or storage, the worker can't be stopped by one queue entry, and rule 11
holds for logs, traces and hashes.

## Decision for the user: R10
A signed notify on the wrong URL can change a refund's state today with nothing stored.
- **A (recommended):** deduplicate it like the right URL's (at most 3 copies, stored before the unverified
  limit), then 400. Everything else that counts as unverified stays as R6 says.
- **B:** keep R6. The state change has no evidence.

## Scope
- **Replays (S2-1):** finished and malformed-finished copies are answered before any transaction. Misdirected
  ones go through the same path. Webhooks can't take the connections bids need (own pool or semaphore).
- **Evidence (S2-3, M2-L4):** as R10 decides, linked from the refund.
- **Suppression (S2-9, M2-L6):** a copy that parses better than the stored first one is processed from a new
  evidence row.
- **Path guard (S2-5):** the raw-path guard of `/v1/admin` also covers `/v1/webhooks/`.
- **Worker queue (S2-6):** `deserialize_job` checks the shape and types, so arq discards a bad job.
- **Privacy (S2-10, S2-11, S2-12):** no driver or payload text in worker logs, OTel exception events or the
  Postgres log (avoid the trade-number violation). `drop_readonly` can't read the unkeyed digest or the claims.
- **Dedupe state (S2-13):** `webhook_messages` only moves forward (column grants plus a trigger).
- **Sockets (S2-14):** `Connection: close` on the deadline and too-large answers.
- **Storage (S2-15):** real growth figures in ADR-015 and B12 (about 200 MB a day at the limits, more in a Redis
  outage) and an alert on growth.

## Acceptance criteria
1. A replay of a finished message (processed or malformed) opens no transaction. Under a replay flood an honest
   bid before the deadline is accepted, as it is under the same flood of forged bodies.
2. Every state change from a misdirected message has evidence as R10 decides, and storage per message is bounded.
3. Three malformed copies don't suppress a later well-parsed one.
4. Every percent-encoded or otherwise different spelling of a webhook path is 404.
5. Malformed queue entries are discarded and the worker keeps running its jobs.
6. No marker from a payload appears in worker logs, traces or the Postgres log. `drop_readonly` can't read the
   digests.
7. The app role can't rewind dedupe state. A timed-out body's socket is closed.
8. B09 criteria 1 and 2 still pass.

## How this task runs (agreed 22 Nov 2026, after B09's two review rounds)
- **Decision first:** R10 is asked in this task's plan, alone, before any code that depends on it.
- **Failing test first**, starting from `docs/tasks/B09/probes/security.py.txt`. It must fail on the behaviour, not on a missing name.
- **One reviewer, one pass:** `security-privacy`, on this task's diff. Anything new it finds becomes a listed task, not
  another round. If it shows that a criterion below isn't met, that is reported to the user.
- **Time limit: 1.5 h.** At the limit, stop and report, done or not.
- Small commits that each pass. Migrations 0006 and 0007 are never edited: new schema takes the next free number.
  B09's six fixes share files, so they run one at a time.
