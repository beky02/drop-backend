# B17 — V2 contract 0.13.0, contract first

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Depends on:** nothing
**Blocks:** every other V2 task on both sides (drop-frontend's V0 syncs this version and builds on mocks)
**Read first:** CLAUDE.md (rules 5, 7, 8, 11), `docs/v2-joint-plan.md` §2, §3, §4 and **Appendix A** (the brief),
`contracts/README.md`, `contracts/CHANGELOG.md`, `tools/contract_drift.py`, drop-frontend's contract requests
001–020 (Appendix B maps them)

## Goal
One contract bump, **0.13.0**, that holds every phase-1 shape agreed with drop-frontend, so the mini-app can build
every V2 screen against mocks while the backend implements task by task.

## Scope
- `contracts/openapi.yaml` and `ws-events.schema.json`: every shape in the plan's Appendix A (A1–A9), with the
  error codes, the check orders, the replay rules ("a replay of verify or sign-up mints a new session") and the
  DropStatus → V2 mapping written into the descriptions.
- `x-implemented: false` on every operation, WS message, response field, request field and query parameter that no
  task has built yet; not-built response fields are optional until the task that builds them makes them required
  (plan §4). `tools/contract_drift.py` reads the mark instead of its own list; their tests xfail.
- CHANGELOG 0.13.0 with Frontend (mini-app) and Frontend (admin) notes: every breaking item (no spectators,
  `JOIN_CLOSED`, the bid log while LIVE, no hard stop, postpone, safer play off), every deprecation, and a
  **field → task** list for each marked item.
- **Golden files unchanged** (B26 moves them).
- Draft ADR-018 (phone login, sign-up token, replay mints, demo money, the age condition before paid flags),
  ADR-019 (join while live, no spectators, lobby, bid log while live), ADR-020 (no hard stop, "Last call",
  admin postpone), ADR-021 (safer play off in phase 1). Note the TDD/PRD sections each one changes (plan §7).

## Not in this task
Any implementation. The CLAUDE.md wording changes (rule 5, rule 9, rule 11) are listed for the owner, not made.

## Gates
`make verify` (contract drift, WS schema), contract-keeper and security-privacy review.
