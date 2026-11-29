# B21e — A repeat while its key's first request runs answers 503 at once, on every keyed route (020)

**Status:** split from B21c at its plan gate (29 Nov 2026, the owner's standing approval); part 2 of 2 (B21c: the bid
decision ceiling, contract 0.13.20). Done: part 1 merged into main d6a4d4b (29 Nov 2026); D1 (the owner's, payments) moved to B21h with part 2.
**Depends on:** B21c (merged; the contract's root `x-pending` is this task's since 0.13.20); B22a (merged first: it
rewrites `app/modules/users/router.py`, which this task changes).
**Blocks:** drop-frontend's request 020 (accepted, "the in-progress rule for every keyed route"); F04e's top-up resend
(A4b/G4) relies on it only if D1 = A.
**Read first:** drop-frontend's request 020 (`docs/contract-requests/020-repeat-while-in-progress.md`) and joint plan
Appendix A6 / Appendix B's 020 row; `contracts/openapi.yaml` conventions ("A repeat while the first request with its
key is still running", the root `x-pending`), every keyed route's `503`; `app/shared/idempotency.py` (`lock_key`,
`replay`, `claim`, `store`); the join's in-progress answer (`app/modules/registrations/service.py`, contract 0.12.1:
another join with the same key or another answers 503 at once); BACKLOG §4 "### B21c" (its last row, now this
task's; it becomes `### B21e` when B21c's board changes are applied); B21c's report (what part 1 left).

## Goal
A request whose Idempotency-Key is still held by its first request answers 503 `INTERNAL` + `Retry-After` at once:
nothing changed or stored by the repeat, and the first goes on. Retried after the delay, it gets the first's stored
response, or a fresh evaluation if the first failed. One helper does it for every keyed route.

## Scope
1. **One helper** in `app/shared/idempotency.py`: take the key's advisory lock without waiting
   (`pg_try_advisory_xact_lock` in `lock_key`'s lock space, `(scope, owner, key)`); not granted → 503 `INTERNAL` +
   `Retry-After: 1` at once, before any row lock and before anything is written. Granted → as `lock_key` today
   (held until commit). No extra round trip where a route already takes `lock_key` (it replaces that call).
2. **Every keyed route takes it first**, before any row lock (CLAUDE.md rule 3's order then follows):
   - user routes: `/me/consent`, `/me/preferences` (`app/modules/users/router.py`, today `lock_user` first, then the
     key: **BACKLOG §4's row** — a ticked live join's `store()` waits up to 2 s for a concurrent same-key consent or
     preferences write, so the drop's bids queue behind the join; taking the key first, as the join does, ends it),
     the rename (`PATCH /me/handle`, already `lock_key` first), limits (`app/modules/limits/router.py`), support
     (`app/modules/support/router.py`), the claim (`app/modules/claims/router.py`), auth's keyed routes
     (`app/modules/auth/router.py`: OTP verify and sign-up, B16's hashed replay state — check what "in progress"
     means there and keep B16's rule that a replay mints a new session);
   - admin routes (`scope="admin"`: drops, lifecycle, claims, users, test credit);
   - the join keeps its own answer (0.12.1: another join, same key or not, 503 at once), unchanged;
   - **bids differ** (B21c): a same-key repeat gets the first's decision; unchanged;
   - the top-up create (`POST /wallet/topups`): **D1**.
3. **Contract:** the root `x-pending` (B21e) removed; the conventions text names the routes that differ (bids; the
   join's own rule; the top-up per D1) and drops "Until B21e some routes may make the repeat wait"; each keyed route's
   503 description gains "or a request with this Idempotency-Key is still in progress" (020's item 2 wording for the
   top-up, if D1 = A). A patch (wording; the 503 exists on every keyed route) unless a route had no 503 documented:
   then that route's 503 is added (additive). CHANGELOG under **Frontend (mini-app)** and **Frontend (admin)**;
   request 020 answered.

## Criteria
1. For each route family (users, limits, support, claims, auth, admin, top-ups per D1), a repeat while the first
   holds its key answers 503 + `Retry-After` at once (no wait: it returns while the first is still held), nothing
   stored by it, and the first completes normally. A test per family, the first held by a holder that lets go only
   after the repeat answered.
2. A repeat after the first committed replays the stored response; after the first failed (rolled back), it is
   evaluated afresh. A test per family (one of each is enough where the families share the helper's code path).
3. BACKLOG §4's row: a ticked live join and a concurrent same-key `/me/consent` (and `/me/preferences`): the join's
   `store()` never waits for the consent's audit lock; the drop's bids don't queue behind it. A concurrency test.
4. The join's and the bid's in-progress answers are unchanged (their existing tests green).
5. No `x-pending` naming B21e is left (a mark test); 020's status in drop-frontend can move to in-contract.

## Out of scope
The bid ceiling (B21c). Top-up phase-2 work (B09f, B09i, B09k, B09m) beyond D1's one answer.

## Gates
`make gate` (it reaches `app/shared/idempotency.py`: most slow tests; ask the owner before a run over ~15 min).
`make perf AB=main` only if the join's or the bid's path changes (it shouldn't: they keep their own answers).
Reviews: concurrency-clock (the try-lock, the lock order where `lock_user` moves), security-privacy (auth's keyed
routes, admin scope), contract-keeper; ledger-money if D1 = A.

## Open decisions (plan gate)
- **D1** `POST /wallet/topups` is keyed, but top-ups are phase 2 (parked). **A:** it takes the helper with every other
  keyed route (020's item 2 wording on its 503; a repeat never continues the order while the first runs, so only one
  answer can carry a `telebirrPayload`). **B:** it keeps today's answer (the repeat waits on `lock_key`, up to the
  2 s `lock_timeout`, then replays or continues the order), and its contract line is re-tagged to its phase-2 task.
  Recommendation: A (the helper reaches it anyway, and 020's case — a payload handed out twice — is closed by
  answering 503). **The owner's call** (payments are parked; standing approval doesn't cover it).
- **D2** Auth's keyed routes (OTP verify, sign-up): an in-progress repeat answers 503 like the others, or keeps
  B16's own behaviour? Recommendation: the helper (503 at once); B16's "a replay mints a new session" applies only
  after the first finished.
