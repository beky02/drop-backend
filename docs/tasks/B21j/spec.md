# B21j — The in-progress rule on the leave and the top-up (020 in full)

**Status:** split from B21h at its close (29 Nov 2026): B21h's part B, its spec's scope 1, 3 and 4 (criterion 1 for
the leave, criteria 2 and 4), after part A (the sign-in and the sign-up, contract 0.13.25, B21h's merge). Proposed.
Not approved yet: **D1 is the owner's** (payments).
**Depends on:** B21h (part A, merged). For the leave: the perf on `main` first (`make perf AB=788b43c`, BACKLOG §3's
B20b + B21g row; both touch the bid path's perf tests).
**Blocks:** drop-frontend's request 020 moving to in-contract; F04e's top-up resend (A4b/G4) only if D1 = A.
**Read first:** `docs/tasks/B21h/spec.md` (scope 1, 3, 4 and D1 as written there), `docs/tasks/B21h/plan.md` and
`report.md` (part A), B21e's plan and report (`docs/tasks/B21e/`); `app/shared/idempotency.py` (`lock_key`,
`lock_key_nowait`, `claim`); `contracts/openapi.yaml` conventions ("A repeat while the first request with its key is
still running"), `components/responses/KeyBusy`, the root `x-pending` (B21h) and the top-up's 503 text ("B21h, D1");
drop-frontend's request 020 (`drop-frontend/docs/contract-requests/020-repeat-while-in-progress.md`); BACKLOG §4
`### B21j`.

## Goal
The leave and the top-up answer a same-key repeat while the first runs as the other keyed routes do, or the contract
says why they differ; no `x-pending` names B21h; request 020 is answered in full.

## Scope
B21h's spec scope 1 (the leave), 3 (the top-up create, D1) and 4 (the contract), as written there. Scope 4's "the
sign-in routes' own text" is done (0.13.25: verify's and sign-up's own 503 texts, kept in `OWN_IN_PROGRESS_RULE`). If
D1 holds the top-up with phase 2 (B20e), its contract line is retagged to that task and the root `x-pending` goes with
the leave. The contract's texts that name B21h (the conventions' "until B21h", the top-up 503's "B21h, D1") are
removed or retagged here.

## Criteria
B21h's criteria 1 (the leave), 2 (the top-up per D1) and 3 (the join's and the bid's answers unchanged); 4: no
`x-pending` names B21h or B21j, and 020 can move to in-contract (or, if D1 holds the top-up, the contract says which
task answers its item 2).

## Out of scope
Top-up phase-2 work (B09f, B09i, B09k, B09m) beyond D1's one answer.

## Gates
`make gate`; `make perf AB=main` (the leave: `app/modules/registrations`, the join's perf tests). Reviews:
concurrency-clock, contract-keeper; security-privacy if the top-up's new-orders slot moves lock space; ledger-money if
D1 = A.

## Open decisions (plan gate)
- **D1** (the owner's) as in B21h's spec (recommendation A), or the top-up held with phase 2 (B20e).
