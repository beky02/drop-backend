# B16e — Phone login, part 4: the handle rename

**Status:** split from B16d at its plan gate by the owner (27 Nov 2026, "split, revoke first"): B16d built support's
session revoke; this is the rename half of [B16d's spec](../B16d/spec.md). D1 and D2 answered there (below). Not
approved yet: approved at its plan gate.
**Depends on:** B16d (contract 0.13.6, `users.lock_account`, the revoke whose lock this one takes turns with), B19a (it changes `app/modules/drops`' repo and service, where the rename adds a read; contract 0.13.7, migration 0015)
**Blocks:** no task in this repo. It finishes the V2 joint plan's B16 row (`PATCH /me/handle`, §5) and the M1 order
B16 → B16c → B16a → B16d → **B16e** → B16b (B16d's split).
**Read first:** CLAUDE.md (rules 2, 3, 4, 5, 11), `docs/tasks/B16d/spec.md` (Scope "The rename", criteria 2, 3),
`docs/tasks/B16d/plan.md` (§1, §7 conflict 3, §8's last risk: the hand-over), `docs/tasks/B16d/report.md`
(Follow-ups), `docs/tasks/B16c/plan.md` §4 (the rename's lock design), `docs/tasks/B19a/report.md` (what changed in
`app/modules/drops`), `docs/decisions/ADR-018-phone-login.md` (Consequences, "As built"), `contracts/openapi.yaml`
0.13.7 (every `x-task: B16e` mark: `PATCH /me/handle`, `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`,
`Problem.nextChangeAt`; `Config.handle`'s "(the rename too, B16e)"; `GET /handles/check`'s own-handle text),
`app/modules/users/README.md` ("For B16e's rename", B16d's `lock_account`), `app/modules/users/{router,service,
repo,interface}.py`, `app/core/handles.py` (`handle_reason`), `app/modules/registrations/interface.py`
(`registered_among`), `app/modules/registrations/repo.py` (the join's lock order: `try_lock_join` → `lock_key` →
the drop), `app/modules/drops/{interface,repo}.py`, `app/modules/auth/sessions.py` (`revoke_user_sessions`),
`tests/concurrency/test_signup_races.py` and `tests/concurrency/test_session_revoke_races.py` (the forced-race
style: a holder connection and `pg_locks`)

## Goal
A user can change their handle under O13's rule, at most once per 30 days and never while their drop is live, and
the public log never changes.

## Scope
**The route**
- `PATCH /me/handle {handle}` + Idempotency-Key (the contract's `IdempotencyKey`, user scope, the stored-response
  replay; the same key with another body → 422 `VALIDATION`), consent-gated, in the `/me/*` writes bucket
  (`rate_limit_me_writes_*`, so `app/shared/ratelimit.py` doesn't change) → 200 `{handle, handleChangeableAt}`.
- **The rule** is B16c's `core.handles.handle_reason` (3–16 characters, one script, at most 5 digits in all, the
  blocked list empty: B16c D1) → 422 `HANDLE_INVALID` + `reason`. Taken ignoring case (`users_handle_lower_uq` or
  0001's `users_handle_key`) → 409 `HANDLE_TAKEN`; exactly the caller's current handle → 409 `HANDLE_TAKEN` (as
  `/handles/check` answers `TAKEN`); a case-only change of it (`selam_42` → `Selam_42`) is available and **counts
  as the rename (D2): the 30 days start**.
- **Reserved names are not here** (D1): `DROP_Support`, `Telebirr`, `Admin`, `Official` and the look-alike check
  come before launch together (BACKLOG §3, B16c security NIT 1).
- **Once per 30 days on the database clock:** `users.handle_changed_at` NULL (sign-up: B16c D2, the first rename
  at once) or at least 30 days before `now` (`clock_timestamp()`, read after the locks) → allowed; else 409
  `HANDLE_CHANGE_TOO_SOON` with `Problem.nextChangeAt` = `handle_changed_at` + 30 days. A rename sets
  `handle_changed_at = now`; `handleChangeableAt` = `now` + 30 days. If the rule is a pure function in `app/core`
  (CLAUDE.md: tests first, 100 % coverage), B16e writes its tests: a core test file for it was drafted in B16d
  before the split and dropped.
- **Never while registered (ACTIVE) in a LIVE or PAUSED drop** → 409 `HANDLE_LOCKED_LIVE`. SCHEDULED and POSTPONED
  drops don't lock it; ended ones don't either.

**The race** (B16c plan §4; the plan confirms or changes it)
- An UPDATE of `handle` is a key update (0001's plain `UNIQUE`), so it takes the `users` row `FOR UPDATE` and holds
  that user's join, bid and session inserts (their foreign-key KEY SHARE) until the commit (the users README's
  "For B16e's rename").
- Order: `lock_key` → `replay` → an unlocked read of the user's ACTIVE registrations in drops not ended (through
  `registrations.interface.registered_among` and a new read in `drops.interface`) → LIVE or PAUSED → 409 → the
  SCHEDULED/POSTPONED drops `FOR SHARE` in id order (drop first, rule 3: a go-LIVE waits for the rename) → their
  status re-checked → `users FOR UPDATE` → `now` → the 30-day rule → the registrations re-read (a join that
  committed meanwhile, on a drop not locked above → **503 `Retry-After`**, nothing changed) → the UPDATE (a unique
  violation → 409 `HANDLE_TAKEN`) → the stored 200 → the audit row `user.handle_changed` last.
- **Against B16d's revoke** (its report, the hand-over): the rename's `users FOR UPDATE` makes a revoke wait for it;
  the revoke's `FOR NO KEY UPDATE` makes a rename wait for the revoke; neither holds a lock the other takes after
  `users` (the revoke then locks `auth_sessions` rows, which the rename never touches), so no cycle. The plan says
  whether this gets a forced test too.
- **Past bids keep their handle:** `bids.handle` and the public log's hashes never change (append-only, rule 4).
- No file under `app/modules/registrations`, `lifecycle`, `bids` or `live` changes (the reads go through the
  interfaces). If the plan needs one, the bid path's perf tests join the gate (below).

**Contract** — 0.13.8 assumed (the next patch after B19a's 0.13.7; whichever number is next when B16e starts), a
patch (serving what 0.13.0 described; contract-keeper confirms):
- every `x-task: B16e` mark removed (`PATCH /me/handle`, `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`,
  `Problem.nextChangeAt`); `Config.handle`'s "(the rename too, B16e)" reads as built;
- **`"503": Busy` on `PATCH /me/handle`**, which the contract lacks (B16d plan §7 conflict 3): the join race above,
  and the 2 s `lock_timeout` → 503 on every route (`app/shared/errors.py`);
- the operation's description says a case-only change counts (D2);
- CHANGELOG: a frontend note (the rename's two codes, `nextChangeAt`, the 503, D2), and for drop-frontend's sync
  the generated marks table loses `PATCH /me/handle`'s row (its `scripts/sync-contracts.test.mjs` checks that
  operation's tag: B16d's CHANGELOG 0.13.6). Requests answered: none known (the plan checks
  `../drop-frontend/docs/contract-requests/`).

**Docs:** the users README (the rename as built, the key update it uses, its lock order beside `lock_account`),
ADR-018 "As built" for B16e, the TDD where it describes the handle (§8.3's handle row; B16d plan §7 conflict 5:
the PRD describes no rename).

**Schema:** no migration expected (head `0015` after B19a; 0014's `handle_changed_at` and `users_handle_lower_uq`,
0001's `users_handle_key`). A new need is a new migration (0016), never an applied one.

## Criteria
1. Contract: `PATCH /me/handle` as 0.13.7 describes it, with this task's patch (the 503, D2's line); no B16e mark
   left (`test_no_b16e_mark_left`, as B16d's `test_no_b16d_mark_left`); the B17 rows C7, and C11's two codes and
   `Problem.nextChangeAt` → `here` (`tests/contract/test_b17_v2_contract.py`); the route's xfail passes; the bodies
   checked against the schema (as `tests/contract/test_b16d_responses_match_contract.py`: 200, 401, 403, 409 ×3,
   422 ×2, 429, 503 + `Retry-After`); `tools.contract_drift` OK.
2. The rename (integration): each reason → 422; taken in any case → 409; your exact handle → 409; a case-only
   change of your own → 200, and a second rename then → 409 `HANDLE_CHANGE_TOO_SOON` (D2); the first rename right
   after sign-up → 200; a second within 30 days → 409 with `nextChangeAt`, after 30 days → 200 (windows moved into
   the past on the rows, never slept; B13a); LIVE and PAUSED → 409 `HANDLE_LOCKED_LIVE`, SCHEDULED, POSTPONED and
   ended → 200; the key replay returns the stored 200, another body 422; the consent gate 403; the `/me/*` bucket
   429; past bids, `bids.handle` and the public log read the same before and after; the audit row.
3. Concurrency (forced: a holder connection, `pg_locks`, barriers; B16c's and B16d's style): the rename against a
   drop going LIVE (go-LIVE first → 409 `HANDLE_LOCKED_LIVE`; the rename first → the go-LIVE waits and the drop
   goes LIVE with the new handle on its registrations); against a join committed between the read and the locks →
   503, nothing changed; two renames to one handle in any case → one 200, one 409 `HANDLE_TAKEN`; two renames of
   one user → one 200, the other 409 `HANDLE_CHANGE_TOO_SOON`.
4. No number, token or Idempotency-Key in any log line:
   `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` covers the rename (its key in
   the secrets list).
5. The users README, ADR-018 and the TDD read as built.

## Gates
`make gate` (B13b): the users routes reach most of the slow set (B16d's `make gate DRY=1` picked 1,732 of 2,163
through the routes rule, ~30 min), so the owner says yes to the run first (over ~15 min: the owner, 26 Nov 2026);
on AC power, alone on the machine. **`make perf AB=main` only if a perf-path file changes** (bids, registrations,
lifecycle, live, the engine, the gateway, the webhook, `api.py`, `logging.py`, `ratelimit.py`, `json_body.py`) or
a migration on a bid-transaction table. **`users` is bid-transaction code outside the perf paths** (BACKLOG §3, B13b
MAJOR 3): the owner kept the perf paths for B16d's new `users` code; the rename UPDATEs `users`, so MAJOR 3 is the
owner's again at this gate (keep, with the `users` diff quoted in the report, or widen). B13a: a new clock read or
deadline in a test is marked `perf` or listed in `tests/meta/timed_in_verify.py`. Reviews: **security-privacy**
(handle impersonation by rename, the consent gate, PII), **concurrency-clock** (the lock order against go-LIVE and
join, the key update, the turns with the revoke, the 30-day window on the database clock), **contract-keeper** (the
marks, the 503, the patch kind). No money moves: no ledger-money.

## Size
M (~1.5–2 h + gates): one contract operation (plus its 503), two `ErrorCode` values and one `Problem` field served,
no migration, the rename's lock design with four forced races; files in `users` (router 144, service 466, repo 263,
interface 63 lines today) and a read in `drops` (interface 93, repo 380, before B19a's changes).

## Risks
- The rename's `FOR SHARE` on SCHEDULED drops makes the engine's go-LIVE (and an admin cancel) wait for it: bounded
  by a short transaction with no network call; `lock_timeout` applies. The plan says how long a go-LIVE can wait.
- A join that commits between the unlocked read and the locks: the re-read must see it (503), or the new handle
  would reach a drop the rename didn't lock.
- `users FOR UPDATE` blocks the user's own session inserts: a refresh or login of that user, and B16d's revoke,
  wait for the rename.
- A rename is another way to impersonate (`DROP_Support`, look-alikes): before launch (D1, BACKLOG §3).

## Decisions
- **D1** (answered at B16d's plan gate, the owner, 27 Nov 2026): reserved names before launch, with the look-alike
  check (BACKLOG §3). Not in B16e.
- **D2** (answered there): a case-only change of your own handle counts as the rename (the 30 days start).
- **At this plan gate:** B13b MAJOR 3 for the rename's `users` change (Gates), and any D-decision the plan raises.
