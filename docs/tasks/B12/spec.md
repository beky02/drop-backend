# B12 — Hardening

**Depends on:** all  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Prove the system meets TDD §10 targets and is safe to pilot.

## Scope
- Load: 20k viewers + 200 bids/s on one drop for 10 min; 20 drops in parallel (report p50/p95/p99, errors).
- Chaos: kill engine, kill a gateway, Postgres failover, Redis restart — drops still close correctly.
- Security: dependency audit, bandit, auth/session review, rate limits, admin hardening checklist, secrets handling, logging PII scan.
- Observability: OTel traces on bid path, Grafana dashboards + alerts from TDD §10.2.
- Runbooks in `docs/runbooks/` (engine failover, payment mismatch, cancel a drop, restore backup).

## Acceptance criteria
1. All TDD §10.1 targets met or a written gap plan.
2. Every chaos scenario ends with zero invariant violations.
3. Runbooks reviewed by Bereket.
