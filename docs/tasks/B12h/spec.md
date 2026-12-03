# B12h — 503s in the contract

**Status:** split from B12c at its plan gate (3 Dec 2026, the project-lead's split, the owner's standing approval
of 27 Nov 2026; B12c's plan §0). Not started.
**Depends on:** after B21j's contract bump (the next free patch; B16g may take 0.13.37 first), so the bumps don't collide.
**Read first:** CLAUDE.md (rule 7, contract first), `contracts/README.md`, `contracts/openapi.yaml`,
`contracts/CHANGELOG.md`, `docs/tasks/B12/report.md` (the contract review L8), the B19b and B31 reports
(`/result`, `PUBLIC_LOG_MAX_IN_FLIGHT`, the shared reads)

## Goal
The frontend's generated types know every 503 the server can answer, and the drop-end result rush can't drain
the database.

## Scope
- **A 503 on every operation's contract entry** (B12 contract review L8): the convention covers it, but 24 of 38
  operations don't declare a 503, so the frontend's generated types lack it. Additive: a patch, with drop-frontend
  told.
- **`/result`'s in-flight cap** (B19b security-privacy MINOR 1's follow-up, report Follow-ups 1; B31 report §6):
  `/result` has no in-flight cap and runs more statements since 0.13.9. Put it under `PUBLIC_LOG_MAX_IN_FLIGHT` or
  its own cap (a 503 + `Retry-After` in the contract first), and add a B12 load scenario for the result rush at a
  drop's end. Include a winner who shows the mask, and readers with a token: those results are never shared, so
  every such read reaches the database (B31 security-privacy NIT 4). The per-process cache is done (B31).

## Acceptance criteria
1. Every operation in `contracts/openapi.yaml` declares its 503 (a meta test checks it); `make openapi` shows no
   drift; CHANGELOG and `info.version` bumped (a patch).
2. `/result` refuses past its cap with 503 + `Retry-After` (tested), and the load scenario exists (run with
   B12f's or §3's load runs, at the owner's word).

**Size:** S for the 503s alone, M with the `/result` cap. Perf required for the cap (the HTTP stack). **Panel:**
contract-keeper, security-privacy. **Owner decisions:** none (additive patch). Before the pilot (assumed).
