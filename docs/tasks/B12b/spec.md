# B12b — Security hardening after B12

**Depends on:** B12 (written there, plan D1 = A, 25 Nov 2026)
**Read first:** CLAUDE.md, docs/tdd.md §8.2, ADR-010, ADR-011, ADR-014, ADR-017, `infra/README.md`,
`infra/deploy/nginx/README.md`, the B05, B06 and B08 reports

## Goal
Close what B12's security scope left: the gateway's database role, the rate-limit items ADR-011 deferred, Redis's
credentials, the admin checklist, and a written secrets policy. Before any public launch; most before the pilot.

## Scope
- **A column-restricted gateway role** (B08 plan D38, ADR-014): the internet-facing gateway builds phone masks
  without being able to read MSISDNs, names or birth dates (a migration: column-level `SELECT`, or a view that
  exposes the mask inputs only), and keeps refusing write privileges and replicas at startup. Also takes B09's
  D11 (`payment_events.raw_body` is unreadable to that role already; check it stays so).
- **The rate-limit items ADR-011 defers** (B06 security review M3, M4, L5; concurrency review L7; B09l L2):
  - failure-counted login limits per address under a high overall ceiling (one carrier-NAT neighbour can't lock
    out the rest);
  - a per-address share of the telebirr in-flight cap (a few addresses holding slow exchanges can't fill it);
  - answering `NOT_REGISTERED` without the drop lock (an unlocked read of the registration on a LIVE drop; the
    bid path: `make perf AB=main` required);
  - a single half-open Redis probe when the limiter's circuit closes.
- **Redis** (B07, B09): TLS (`rediss://`) for the private `user:<id>` events wherever Redis is reachable beyond
  the app's network; separate credentials per process kind, with `arq:*` denied to all but the worker
  (`infra/README.md`).
- **Admin** (B05): the client address in admin audit rows (trustworthy now that `TRUSTED_PROXY_IPS` is the
  ingress, B12); a list of admin public keys for rotation; a deny list or an `admins` table if a 1 h token
  lifetime after removal is too long; the **admin hardening checklist** (VPN or allowlist, TOTP at the identity
  proxy, two ADMIN/OPS accounts at least, key rotation, who may approve what) in `docs/`.
- **The ops override for a self-exclusion set with a stolen token** (B04 follow-up): a two-admin route or a
  documented migrator procedure with an audit row; then its runbook.
- **Secrets handling** (TDD §8.2): where each key lives (secrets manager or HSM), who can read it, yearly rotation,
  what a leaked key needs (the JWT, admin, merchant and telebirr keys; `RATE_LIMIT_KEY_SECRET`; Redis and database
  passwords). A document, plus the startup refusals that already exist (listed).
- **CI** (B01 follow-up): pin every GitHub Action to a commit SHA.
- **From the B12 re-reviews (security), left for this task:**
  - the admin listener answers before it checks the source (`return`/`rewrite` run before `allow`/`deny`),
    and its problem+json types name DROP: a `geo` map and `return 444` first for an address outside the
    allowlist (contract: its 403 becomes a closed connection);
  - the load harness's PII scan doesn't know every secret it handed out: the viewers' tickets, the signup
    clients' tokens and S4's admin tokens (have each client write what it received to a 0600 file `scrub()`
    deletes); it searches no personal data but phone numbers (the mock's names, open ids, dates of birth); a
    national number written with separators and no prefix slips past it; the Postgres and Redis container
    logs of load and chaos runs aren't scanned;
  - the forwarding headers are probed through `proxy_api.conf` only (the admin and live snippets have a config
    check): probe them too;
  - the ticket travels in the `/v1/live` URL: move it out (e.g. `Sec-WebSocket-Protocol`), so no log line can
    ever carry it.
- **The ingress's last HTML answers** (B12 contract re-review N3): a request line or header too long to read
  gets nginx's own 414 or 400 page (494 inside), and its 502/504 pages carry no `Cache-Control`. Map 414 and
  494 to the problem+json 400 (`error_page 414 494 =400 /_drop/400;` in `infra/deploy/nginx/drop/problems.conf`),
  with an ingress test each, and update the contract's ingress convention.
- **Caching the immutable public reads** (B11 follow-up 4): a finished drop's `log.csv` and a sealed daily root
  never change; caching them needs the contract's `Cache-Control: no-store` rule changed (contract first). B12
  added the per-address limit at the edge.
- **A security review sweep** with the `security-privacy` reviewer over auth and sessions, the admin surface and
  the ingress, findings fixed or justified.

## Acceptance criteria
1. The gateway runs as a role that can't read `users.msisdn`, names or birth dates, and still sends the masks
   (tests as that role).
2. Each deferred limiter item has a test, or a written decision not to do it.
3. Production refuses a Redis URL without TLS when its host is outside the private network (or the decision is
   written), and the worker's queue is unreachable with the API's credentials (test or documented ACL).
4. The admin checklist and the secrets document are reviewed by Bereket.
5. Every workflow step in `.github/workflows/` is pinned by SHA.
