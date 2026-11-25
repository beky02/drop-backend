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
- ~~Draft ADR-018–021~~ → **B17a** (the owner, 25 Nov 2026, plan D3): a doc-only task alongside; each V2 task
  amends the ADR and TDD/PRD sections it changes.

## Acceptance criteria (added at the plan gate, 25 Nov 2026)
The ten rows of `plan.md` §3: every item C1–C50 in 0.13.0 with its mark and task; the drift tool reads the marks;
the implemented view strips exactly them; today's server matches that view; both files valid as written and as
viewed; no new required response or WS field; the CHANGELOG lists every mark, breaking item and request; 0.13.0 in
the contract and the app; golden unchanged; `make verify` green with the reviewers' verdicts.

## Not in this task
Any implementation. The CLAUDE.md wording changes (rule 5, rule 9, rule 11) are listed for the owner, not made.

## Gates
`make verify` (contract drift, WS schema), contract-keeper and security-privacy review.
