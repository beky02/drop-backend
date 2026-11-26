# B16d — Phone login, part 3: changing the account (the rename, support's revoke)

**Status:** listed from B16c's plan gate (the split, B16c plan §1: the owner, 26 Nov 2026) and B16c's report
(Follow-ups). Not approved yet: approved at its plan gate.
**Depends on:** B16c (the O13 rule `core.handles.handle_reason`, `users_handle_lower_uq` in use, 0.13.4's B16d marks)
**Blocks:** support's revoke before any hosted phone login (ADR-018 Consequences: it bounds a lost number's or a
web view's refresh token); the M1 order is B16 → B16c → B16a → **B16d** → B16b
([V2 joint plan](../../v2-joint-plan.md) §5)
**Read first:** CLAUDE.md (rules 2, 3, 4, 5, 11), `docs/tasks/B16c/plan.md` (§4 the design, §9 conflict 3),
`docs/tasks/B16c/report.md` (Reviews, Follow-ups), `docs/decisions/ADR-018-phone-login.md` (Consequences, "As
built"), `contracts/openapi.yaml` 0.13.4 (every `x-task: B16d` mark: `PATCH /me/handle`,
`POST /admin/users/{userId}/sessions/revoke`, `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`, `Problem.nextChangeAt`;
the admin roles under the conventions), `app/modules/users/README.md` ("For B16d's rename"),
`app/modules/auth/README.md` (the lock order and its "B16d" line), `app/modules/users/{router,service,repo}.py`,
`app/modules/auth/{repo,deps}.py` (`revoke_session`, `session_is_live`), `app/modules/admin/support_router.py`
(`SupportDesk`), `app/modules/registrations/interface.py` (`registered_among`), `app/modules/registrations/repo.py`
(the join's lock order: `try_lock_join` → `lock_key` → the drop), `app/modules/live/hub.py` (`recheck_sessions`),
`tests/concurrency/test_signup_races.py` (the forced-race style: a holder connection and `pg_locks`)

## Goal
A user can change their handle under O13's rule, at most once per 30 days and never while their drop is live, and
the public log never changes. Support can end every session of a user at once.

## Scope
**The rename**
- `PATCH /me/handle {handle}` + Idempotency-Key (the contract's `IdempotencyKey`, user scope, the stored-response
  replay; the same key with another body → 422 `VALIDATION`), consent-gated, in the `/me/*` writes bucket
  (`rate_limit_me_writes_*`, so `app/shared/ratelimit.py` doesn't change) → 200 `{handle, handleChangeableAt}`.
- **The rule** is B16c's `core.handles.handle_reason` (3–16 characters, one script, at most 5 digits in all, the
  blocked list empty: B16c D1) → 422 `HANDLE_INVALID` + `reason`. Taken ignoring case (`users_handle_lower_uq` or
  0001's `users_handle_key`) → 409 `HANDLE_TAKEN`; exactly the caller's current handle → 409 `HANDLE_TAKEN` (as
  `/handles/check` answers `TAKEN`); a case-only change of it is free to take (D2 says whether it counts as the
  rename).
- **Once per 30 days on the database clock:** `users.handle_changed_at` NULL (sign-up: B16c D2, the first rename
  at once) or at least 30 days before `now` (`clock_timestamp()`, read after the locks) → allowed; else 409
  `HANDLE_CHANGE_TOO_SOON` with `Problem.nextChangeAt` = `handle_changed_at` + 30 days. A rename sets
  `handle_changed_at = now`; `handleChangeableAt` = `now` + 30 days.
- **Never while registered (ACTIVE) in a LIVE or PAUSED drop** → 409 `HANDLE_LOCKED_LIVE`. SCHEDULED and POSTPONED
  drops don't lock it; ended ones don't either.
- **The race** (B16c plan §4, the plan confirms or changes it): an UPDATE of `handle` is a key update (0001's plain
  `UNIQUE`), so it takes the `users` row `FOR UPDATE` and holds that user's join, bid and session inserts (their
  foreign-key KEY SHARE) until the commit. Order: `lock_key` → `replay` → an unlocked read of the user's ACTIVE
  registrations in drops not ended (through `registrations.interface.registered_among` and a read in
  `drops.interface`) → LIVE or PAUSED → 409 → the SCHEDULED/POSTPONED drops `FOR SHARE` in id order (drop first,
  rule 3: a go-LIVE waits for the rename) → their status re-checked → `users FOR UPDATE` → `now` → the 30-day
  rule → the registrations re-read (a join that committed meanwhile, on a drop not locked above → 503
  `Retry-After`, nothing changed) → the UPDATE → the stored 200 → the audit row `user.handle_changed` last.
- **Past bids keep their handle:** `bids.handle` and the public log's hashes never change (append-only, rule 4).
- No file under `app/modules/registrations`, `lifecycle`, `bids` or `live` changes (plan §4 reads through the
  interfaces). If the plan needs one, the bid path's perf tests join the gate (below).

**Support's revoke**
- `POST /admin/users/{userId}/sessions/revoke {reason}` + Idempotency-Key (admin scope, the stored-response replay):
  `SupportDesk` (SUPPORT, OPS; the other roles 403), one admin, the reason 5–500 characters with the admin routes'
  personal-data check (→ 422). Unknown user → 404 `NOT_FOUND`; a non-UUID `userId` → 422.
- One transaction: `lock_key` → `replay` → `users` **`FOR NO KEY UPDATE`, never `FOR UPDATE`** (that would block
  the user's bid, join and session inserts: B16 concurrency review M2, the auth README) → `now` → every live
  session of the user revoked `ADMIN` (0002's CHECK) with `revoke_reason`, its refresh tokens dead with it → the
  stored 204 → the audit row `user.sessions_revoked` with the reason and the count, last. 204 for a user without
  sessions too.
- Access tokens fail at once (`deps.current_user` reads `session_is_live` per request); live sockets close with
  4401 at the gateway's next `recheck_sessions` (`GATEWAY_SESSION_RECHECK_S`, 60 s): no gateway change. A login
  committed after the revoke's statement keeps its new session (support revokes again; documented, not fixed).

**The rest**
- **Contract 0.13.5 (a patch assumed: serving what 0.13.0 described; contract-keeper confirms):** every
  `x-task: B16d` mark removed (2 operations, `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`,
  `Problem.nextChangeAt`); the conventions' "Users (B16d, B16a)" line reads as built; CHANGELOG with a frontend
  note (the rename's codes, `nextChangeAt`) and an admin-console note (the revoke).
- **Docs:** the users README (the rename, the key update it uses), the auth README (the revoke and its lock order),
  ADR-018 "As built" for B16d (Consequences: support's revoke exists), PRD and TDD where they describe the rename
  or the revoke.
- **Schema:** no migration expected (head `0014`: `handle_changed_at`, `users_handle_lower_uq`, 0002's `ADMIN`).
  A new need is a new migration (0015), never 0014.

## Criteria
1. Contract: both operations as 0.13.4 describes them (with this task's patch), no B16d mark left
   (`test_no_b16d_mark_left`, as B16c's), the B17 rows C7, C9 and the two C11 codes → `here`, the route xfails
   pass, the bodies checked against the schema (as `test_b16c_responses_match_contract.py`), `tools.contract_drift`
   OK.
2. The rename (integration): each reason → 422; taken in any case → 409; your exact handle → 409; the first
   rename right after sign-up → 200; a second within 30 days → 409 with `nextChangeAt`, after 30 days → 200
   (windows moved into the past on the rows, never slept; B13a); LIVE and PAUSED → 409 `HANDLE_LOCKED_LIVE`,
   SCHEDULED, POSTPONED and ended → 200; the key replay returns the stored 200, another body 422; the consent
   gate 403; the `/me/*` bucket 429; past bids, `bids.handle` and the public log read the same before and after;
   the audit row.
3. Concurrency (forced: a holder connection, `pg_locks`, barriers; B16c's style): the rename against a drop going
   LIVE (go-LIVE first → 409 `HANDLE_LOCKED_LIVE`; the rename first → the go-LIVE waits and the drop goes LIVE
   with the new handle on its registrations); against a join committed between the read and the locks → 503,
   nothing changed; two renames to one handle in any case → one 200, one 409; two renames of one user → one 200,
   the other 409 `HANDLE_CHANGE_TOO_SOON`. The revoke against a refresh of the same family (no live token after
   the revoke's commit) and against the user's bid (`pg_locks`: the bid's KEY SHARE isn't blocked).
4. The revoke (integration): SUPPORT and OPS 204, ADMIN, FINANCE and COMPLIANCE 403, a user token 401; 404, the
   422s; audited with the reason and the count; every session `ADMIN`, every refresh and access token of the user
   fails afterwards; `recheck_sessions` closes the user's sockets 4401; 204 when there is nothing to revoke; the
   key replay.
5. No number, token, Idempotency-Key or reason text in any log line: `test_phone_login_logs_contain_no_pii`
   covers the rename and the revoke.
6. The READMEs, ADR-018 and the PRD/TDD text read as built.

## Gates
`make gate`. **`make perf AB=main`: required** for the 6 HTTP perf tests, since 0.13.5 changes
`app/entrypoints/api.py`'s version string (B16c's concurrency review MINOR 5), unless the plan gate folds in the
BACKLOG §4 row "the contract version out of `api.py`" (that changes `api.py` once too); the bid path's perf tests
too if a file under `app/modules/{bids,registrations,lifecycle,live}` changes. `users` is bid-transaction code
outside the perf paths (BACKLOG §3, B13b MAJOR 3, the owner's call): the report says so. Reviews:
**security-privacy** (an admin route that ends sessions, its roles and audited reason, handle impersonation by
rename, PII), **concurrency-clock** (the rename's lock order against go-LIVE and join, the key update, the revoke's
`FOR NO KEY UPDATE` against bid and refresh, the 30-day window on the database clock), **contract-keeper** (the
marks, the patch kind). No money moves: no ledger-money.

## Size
M (~1.5–2 h + gates): 2 contract operations, 2 `ErrorCode` values and one `Problem` field, no migration, the
rename's lock design with four forced races, the revoke with two; files in `users`, `auth`, `admin` and a read in
`drops`.

## Risks
- The rename's `FOR SHARE` on SCHEDULED drops makes the engine's go-LIVE (and an admin cancel) wait for it: bounded
  by a short transaction with no network call; `lock_timeout` applies. The plan says how long a go-LIVE can wait.
- A join that commits between the unlocked read and the locks: the re-read must see it (503), or the new handle
  would reach a drop the rename didn't lock.
- `users FOR UPDATE` blocks the user's own session inserts: a refresh or login of that user waits for the rename.
- The revoke must never take `users FOR UPDATE`: a support action would stall that user's live bids.
- A rename is another way to impersonate (`DROP_Support`, look-alikes): BACKLOG §3's owner row (B16c security NIT 1).

## Open decisions (the owner's, at the plan gate)
- **D1:** reserved names (`DROP_Support`, `Telebirr`, `Admin`, `Official`, …) refused at sign-up and rename now
  (`NOT_ALLOWED`, a data file in `app/core` beside B16c's empty blocked list), or before launch with the look-alike
  check (BACKLOG §3).
- **D2:** a case-only change of your own handle (`selam_42` → `Selam_42`): counts as the rename (the 30 days start),
  or free.
