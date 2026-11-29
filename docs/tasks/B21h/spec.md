# B21h — The in-progress rule on the last keyed routes: the leave, the top-up, the sign-in and sign-up (020 in full)

**Status:** split from B21e at its plan gate (29 Nov 2026, the owner's standing approval); part 2 of 2 (B21e: the
helper `idempotency.lock_key_nowait`, the users, limits, support, claims and admin routes, contract 0.13.22). Not
approved yet: **D1 is the owner's** (payments).
Done: part A merged into main `cda591f` (29 Nov 2026); part B is B21j.
**Depends on:** B21e (merged). For the leave: B21f's perf on `main` first (both touch the bid path's perf tests).
**Blocks:** drop-frontend's request 020 moving to in-contract; F04e's top-up resend (A4b/G4) only if D1 = A.
**Read first:** B21e's plan and report (`docs/tasks/B21e/`); `app/shared/idempotency.py` (`lock_key`,
`lock_key_nowait`, `claim`); `contracts/openapi.yaml` conventions ("A repeat while the first request with its key is
still running"), `components/responses/KeyBusy`, the root `x-pending` (B21h); drop-frontend's request 020
(`drop-frontend/docs/contract-requests/020-repeat-while-in-progress.md`) and joint plan Appendix A6 / Appendix B's
020 row; BACKLOG §4 `### B21h` (B21e's re-tagged row).

## Goal
The routes B21e left answer a same-key repeat while the first runs as the rest do (503 `INTERNAL` + `Retry-After` at
once, nothing changed or stored by it), or say in the contract why they differ; no `x-pending` names B21h; request
020 is answered in full.

## Scope
1. **The leave** (`DELETE /drops/{dropId}/registrations`, `registrations/service.py` `leave`: `lock_key` today, a
   repeat waits up to the 2 s `lock_timeout`): `lock_key_nowait`, and the operation gains a `KeyBusy` 503 (none is
   documented today: additive). A perf path (`app/modules/registrations`): `make
   perf AB=main` on the join's perf tests. Consider the join's own `lock_key` (one key on two drops: "one after the
   other", 0.12.1): keep it (a different request, not a repeat; the join gate already answers a same-drop repeat at
   once), unless the plan finds a reason; say which.
2. **Auth's keyed routes (D2):** `POST /auth/otp/verify` and `POST /auth/signup`. Their docs and contract text say the
   number's row (verify) and the token's row (sign-up) are taken `FOR UPDATE NOWAIT` first and a parallel one answers
   503 at once (B21e's contract-keeper read the code the same way), so 0.13.22's conventions already call them
   unchanged and the B21h mark no longer names them: here it is a code check and a test for a same-key repeat, keeping
   B16's rule (a replay after the first finished mints a new session or sign-up token, never the stored one; the
   replay state hashed with the code or token), and their 503s' wording. **If a lock is added there, never build its
   text from the MSISDN or the raw key** (on these routes the key is half a credential): use the server-secret
   hashes those routes already keep (B21e security-privacy NIT 6).
3. **The top-up create (D1):** `POST /wallet/topups` spans two transactions with a telebirr call between them, so
   the key's advisory lock is released during the call: "in progress" there is the `idempotency_claims` row (B09 X11)
   without a stored response, not a held lock. D1 decides what a repeat then gets. Consider moving its new-orders
   slot (`lock_key(user, "topups")`, a predictable text in the keys' lock space) to a lock space of its own (B21e
   security-privacy NIT 4: a crafted colliding key could tell "a top-up is being created now"; not reachable while
   user ids stay private).
4. **Contract:** the root `x-pending` (B21h: "… on the leave and the top-up too") removed; the conventions name only the
   routes that differ (bids; the join's own rule; the sign-in routes' own text; the top-up per D1);
   `tests/contract/test_b17_v2_contract.py` `OWN_IN_PROGRESS_RULE` loses the leave (and the top-up if D1 = A); each of these routes' 503 says "or a request with this Idempotency-Key is still in
   progress" (020's item 2 wording for the top-up if D1 = A). CHANGELOG under Frontend (mini-app); request 020
   answered in full (its status can move to in-contract).

## Criteria
1. The leave, verify and sign-up: a same-key repeat while the first holds its key answers 503 + `Retry-After` at once,
   nothing stored by it, the first completes; after the first committed it gets the stored response (verify and
   sign-up: B16's fresh session or token), after it failed a fresh evaluation. A test each (B21e's
   `tests/concurrency/test_key_in_progress.py` holder pattern).
2. The top-up per D1, with a test (A: 503 at once while the first's order is being made, and only one answer ever
   carries a `telebirrPayload`; B: today's wait, documented).
3. The join's and the bid's in-progress answers unchanged (their existing tests green).
4. No `x-pending` names B21h (a mark test); 020 can move to in-contract.

## Out of scope
Top-up phase-2 work (B09f, B09i, B09k, B09m) beyond D1's one answer.

## Gates
`make gate`; `make perf AB=main` (the leave is on the bid path's perf tests). Reviews: concurrency-clock,
security-privacy (auth's keyed routes: the key is half a credential there, never logged), contract-keeper;
ledger-money if D1 = A.

## Open decisions (plan gate)
- **D1** (the owner's: payments are parked) `POST /wallet/topups`. **A:** a repeat while the first's order is being
  made (its claim row without a response) answers 503 at once (020's item 2 wording; only one answer can carry a
  payload). **B:** today's answer (the repeat waits on `lock_key` in each transaction, up to the 2 s
  `lock_timeout`, then replays or continues the order), its contract line re-tagged to its phase-2 task.
  Recommendation: A.
- **D2** auth: the in-progress 503 as the others (recommended; B16's "a replay mints a new session" applies only after
  the first finished), or B16's text as it stands if the code already does it.
