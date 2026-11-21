# B12 — Hardening

**Depends on:** all  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Prove the system meets TDD §10 targets and is safe to pilot.

## Scope
- Load: 20k viewers + 200 bids/s on one drop for 10 min; 20 drops in parallel (report p50/p95/p99, errors).
- Chaos: kill engine, kill a gateway, Postgres failover, Redis restart — drops still close correctly.
- Load: a signup burst during the live drop, 50 new users/s doing login + consent for 5 min. Report the audit-lock wait and the 503 rate (B04 decision 3).
- Security: dependency audit, bandit, auth/session review, rate limits, admin hardening checklist, secrets handling, logging PII scan.
- Launch blockers from B04 (decisions 1–2):
  - B06's `/auth/*` and `/me/*` rate limits checked through the real ingress.
  - uvicorn `--forwarded-allow-ips` set to the load balancer only.
  - A request-body size limit at the ingress.
  - B07's `ADMIN_ADJUSTMENT` approval trigger in place.
  - From B05: the join/leave rate limit (B06), and the admin ingress rule below.
  - From B05 (ADR-010): `/v1/admin/*` reachable only through the admin ingress. The public LB serves an
    allowlist of public prefixes matched on the normalised path, and refuses encoded `/` and `.`. The API also
    refuses percent-encoded admin paths. Consider a separate listener or mTLS for the admin app.
- Observability: OTel traces on bid path, Grafana dashboards + alerts from TDD §10.2.
- Runbooks in `docs/runbooks/` (engine failover, payment mismatch, cancel a drop, restore backup).

## Acceptance criteria
1. All TDD §10.1 targets met or a written gap plan.
2. Every chaos scenario ends with zero invariant violations.
3. Runbooks reviewed by Bereket.
4. The B04 launch blockers are closed. The signup burst gives no 5xx other than 503 + `Retry-After`, and the drop's bid p95 stays within target. If the audit lock is the bottleneck, the gap plan moves consent and reuse audits to the outbox.
