# B16d plan — support's session revoke (the rename split off as B16e)

**auto-approved** (`/task B16d auto`, chain mode from /pm, 27 Nov 2026). The owner's plan-gate answers, given in
this session on 27 Nov 2026 (each the recommended option):

| Ask | The owner's answer |
|---|---|
| The split (the scope sized the whole spec at L, ~2.5–3.5 h; /pm: over 2 h → split, revoke first) | **Split, revoke first**: B16d = `POST /admin/users/{userId}/sessions/revoke`; the rename (`PATCH /me/handle`) becomes **B16e**, after B19's merge (it adds a read under `app/modules/drops`, which B19 changes) |
| B13b MAJOR 3 (BACKLOG §3: widen the perf paths to the bid transaction's code, or keep them) | **Keep, no perf** for B16d: the report quotes the `users` diff to show the bid transaction runs nothing new |
| D1 (reserved names `DROP_Support`, `Telebirr`, `Admin`, `Official`) | **Before launch**, with the look-alike check (BACKLOG §3 row stays); B16e doesn't take it |
| D2 (a case-only change of your own handle) | **Counts as the rename** (the 30 days start); for B16e's spec |

## 1. Scope after the split

**B16d (this task):** support's revoke (spec "Support's revoke"), criterion 1's C9 and the retags, criterion 3's two
revoke races, criterion 4, the revoke's half of criterion 5, and criterion 6 for the auth and admin READMEs,
ADR-018 and the TDD.

**B16e (the project lead writes its spec at close):** the rename: C7, the two C11 codes, `Problem.nextChangeAt`,
criterion 2, the four rename races, the rename's half of 5, the users README, the 503 on `PATCH /me/handle`, D2's
answer (counts). Its lock design stays the spec's (B16c plan §4). This plan's §8 hands over what B16d learnt.

## 2. Acceptance criteria → tests

| # | Criterion (B16d's share) | Test(s) |
|---|---|---|
| 1 | Contract 0.13.6: the revoke served (its marks off, `503` listed, the conventions' Users line untagged); the rename's marks retagged **B16e**; no B16d mark left; C9 → `here`, C7 / C11's two codes / `nextChangeAt` → B16e; the route xfail gone; the bodies against the schema; drift OK | `tests/contract/test_b17_v2_contract.py` (C7, C9, C11 rows; `test_no_b16d_mark_left`), `tests/contract/test_routes_match_contract.py` (the revoke's xfail now passes), `tests/unit/test_contract_drift_cli.py` (the "declared, not served" example moves to `PATCH /me/handle`), `tests/contract/test_b16d_responses_match_contract.py::test_b16d_bodies_match_contract` (204, 401, 403, 404, 422), `make openapi` / `tools.contract_drift` |
| 3 | Concurrency, forced (a holder connection, `pg_locks`): the revoke against a refresh of the same family (the refresh holds the session first; the revoke waits; the refresh's new token is dead after the revoke's commit) and against the user's bid (`users FOR NO KEY UPDATE` held by a revoke in flight; the bid's KEY SHARE isn't blocked: it answers 201 while the revoke still waits) | `tests/concurrency/test_session_revoke_races.py::test_revoke_waits_for_a_refresh_and_ends_its_new_token`, `::test_a_refresh_waits_for_a_revoke_in_flight_then_is_401`, `::test_a_revoke_in_flight_never_blocks_the_users_bid`, `::test_a_sign_in_while_the_revoke_waits_is_ended_too` (added for security review m1) |
| 4 | SUPPORT and OPS 204; ADMIN, FINANCE, COMPLIANCE 403; a user token 401, none 401; unknown user 404; non-UUID 422; reason too short, too long, with personal data, extra field 422; audited (`user.sessions_revoked`, the admin, the reason, the count); every session `ADMIN` with `revoked_at`; every refresh and access token of the user fails afterwards (`/auth/refresh` 401, `/me` 401, `/live/ticket` 401); `recheck_sessions` closes the user's socket 4401; 204 with nothing to revoke (count 0); the key replay (stored 204, no second audit row, a login made after the first call is untouched), the key with another body or another user 422; other users' sessions untouched | `tests/integration/test_admin_sessions_revoke.py` (one test per line; the socket one runs the real gateway and calls `hub.recheck_sessions()` itself) |
| 5 | No number, token, Idempotency-Key or reason text in any log line | `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` (the revoke added to its flow; its key and reason in the secrets list) |
| 6 | The READMEs, ADR-018 and the TDD read as built | review (contract-keeper, security-privacy) |

## 3. Design

### 3.1 Contract 0.13.6 (contract first — done in the plan commit's tree)
- `POST /admin/users/{userId}/sessions/revoke`: `x-implemented` / `x-task` off; the description adds the audited
  count, "a sign-in after the revoke keeps its new session (revoke again)" and the key replay; `"503": Busy`
  (the 2 s `lock_timeout` → 503 on every route, `app/shared/errors.py`; B16a's test credit lists it too).
- The conventions' "Users: revoking a user's sessions (B16d)" loses its tag.
- The rename's marks retagged B16e: `PATCH /me/handle`, `x-unimplemented-values` HANDLE_CHANGE_TOO_SOON and
  HANDLE_LOCKED_LIVE, `Problem.nextChangeAt`, and `Config.handle`'s "(the rename too, B16e)".
- A **patch** (serves what 0.13.0 described; contract-keeper confirms). CHANGELOG: an admin-console (V14) note;
  nothing changes for the mini-app; "Marks retagged: B16d → B16e"; requests answered: none.

### 3.2 The route (`app/modules/admin/users_router.py`, beside B16a's)
`POST /v1/admin/users/{userId}/sessions/revoke`, `SupportDesk` (SUPPORT, OPS; imported from `support_router.py`),
body `SessionsRevokeIn {reason}` (5–500, `audited_reason`: the admin routes' personal-data check → 422; in
`admin/schemas.py` after `DemoCreditIn`), admin-scope `Idempotency-Key`. One transaction (READ COMMITTED, the
default 2 s `lock_timeout`):
1. `lock_key(admin, key, scope="admin")` → `replay` (a stored 204 → 204, nothing else runs);
2. `users.interface.lock_account(conn, user_id)`: **`FOR NO KEY UPDATE`**, never `FOR UPDATE` (a bid's, join's or
   session insert's foreign-key KEY SHARE on the row passes; B16 concurrency review M2) → None → 404 `NOT_FOUND`
   (nothing stored: a retry is evaluated afresh);
3. `now = db_now_ms(conn)` after the lock (rule 2: `revoked_at` is a timestamp, not a deadline);
4. `auth.interface.revoke_user_sessions(conn, user_id, now)`: `UPDATE auth_sessions SET revoked_at = :now,
   revoke_reason = 'ADMIN' WHERE user_id = :u AND revoked_at IS NULL` (`auth_sessions_user_idx`) → the row count.
   **Changed after the reviews** (concurrency-clock MINOR 1, security-privacy m1): `revoke_user_sessions(conn,
   user_id)` first locks the user's sessions `FOR NO KEY UPDATE` in id order, reads `now` after those locks,
   then runs the UPDATE as a statement of its own (a fresh snapshot: a session committed while the lock waited
   is revoked too).
   Every session not already revoked, an expired one included (it is dead anyway; the count is "sessions
   ended"). A refresh or logout holding a session row (`FOR NO KEY UPDATE`) finishes first; the UPDATE then
   re-reads the row (READ COMMITTED) and revokes it, so the refresh's new token dies with its session;
5. `store(…, 204, None, scope="admin")`;
6. audit `user.sessions_revoked` (actor ADMIN, entity user, `{reason, sessions}`) **last** (the global audit lock).
Then one log line `admin.sessions_revoked` (admin id, user id, count; never the reason or the key).

**Lock order:** admin key (advisory) → `users` (`FOR NO KEY UPDATE`) → `auth_sessions` rows → `admin_idempotency_keys`
→ `audit_log`. Against the others that touch these: a refresh / logout takes session → token (never `users`); a
verify or sign-up replay takes `otp_numbers` / `signup_tokens` → the first session → `users` KEY SHARE (no
conflict with `FOR NO KEY UPDATE`); a telebirr login's `users FOR NO KEY UPDATE` waits for the revoke
(or the revoke for it), then inserts its session after: no cycle. No drop, wallet or registration lock, no
network call.

**After the commit:** access tokens fail at the next request (`deps.current_user` reads `session_is_live`);
refresh answers 401 (`revoked_at` set); a socket ticket can't be minted (`/live/ticket` needs a live session) and a
ticket minted before the revoke is refused at connect (the gateway checks `live_sessions` there, B08); open
sockets close 4401 at the next `recheck_sessions` (`GATEWAY_SESSION_RECHECK_S`, 60 s). No gateway change. A login
committed after the UPDATE keeps its new session (documented; support revokes again, it is idempotent).

### 3.3 Module edits
- `app/modules/users/{repo,service,interface}.py`: `lock_account(conn, user_id) -> AuthState | None`
  (`SELECT status, consent_version FROM users WHERE id = :id FOR NO KEY UPDATE`). New code only; no statement
  the bid transaction runs changes (MAJOR 3: quoted in the report).
- `app/modules/auth/{repo,interface}.py`: `revoke_user_sessions(conn, user_id, now) -> int`, `ADMIN` beside the
  other reason constants.
- `app/modules/admin/{users_router,schemas}.py`: the route and `SessionsRevokeIn`.
- No migration (head 0014: 0002's `ADMIN` reason and `auth_sessions_user_idx` exist). No file under bids,
  registrations, lifecycle, live, drops; no `app/entrypoints/api.py` (the users router is already mounted), no
  `app/shared/*`, no `tests/_api.py`.

### 3.4 Docs
The auth README (the revoke, its lock order; drop "Not here yet: … (B16d)"), the admin README (the route), ADR-018
"As built" for B16d and its Consequences (support's revoke exists), TDD §2.1 item 4 (one sentence: support can end
every session of a user). The users README gets one line (`lock_account`); the rename's README text is B16e's.
The PRD describes neither (the scope's conflict 5): no PRD change.

## 4. Backlog rows taken
- §4 "### B16d": the spec drift against B16a (0.13.6 not 0.13.5, Read first 0.13.5, no `api.py` perf reason, the
  revoke beside `users_router.py`) — fixed in this plan (§7).
- §3 B13b MAJOR 3: answered "keep" for B16d (the owner, 27 Nov 2026); the row stays for the next task that changes
  bid-transaction code itself.
- §1 B16c `3178226`: contract-keeper's B16d review re-reads it (the owner's optional ask; the lead recommends it).
- Left: §3 reserved and look-alike names (D1: before launch); §4 `contract_version()`; B16b's rows; the sign-up
  token seal; the sign-up NITs; the `tools/` rows.

## 5. Gates
- `make check` while building; then **`make gate`** once on the final commit, on AC power, alone with B19 (the
  handshake: "starting make gate now" → its reply → "make gate ended"). The auth and admin routes reach ~1,900 slow
  tests (B16a: 1,936 of 2,133): ~30–35 min. `make gate DRY=1` first; if the pick is over ~15 min (it will be) the
  owner is told the run, why and the minutes, and says yes first (the owner, 26 Nov 2026).
- **No `make perf`**: no perf-path file changes (bids, registrations, lifecycle, live, the engine, the gateway, the
  webhook, `api.py`, `logging.py`, `ratelimit.py`, `json_body.py`), and the owner kept the perf paths (MAJOR 3).
  The laptop is on battery now; perf would refuse anyway.
- **B13a:** the races poll `pg_locks` by iterations (the server's 2 s `lock_timeout` is the bound). The socket
  test calls `hub.recheck_sessions()` itself, but it calls the `LiveClient` helpers that measure, so it is listed
  in `tests/meta/timed_in_verify.py` (a guard, measured with `DROP_MEASURE_DEADLINES=1`; corrected after the
  reviews: the first version of this line said no listing was needed).
- **Reviews** (before or after `make gate`, never alongside): security-privacy (an admin route that ends sessions,
  its roles, the audited reason, the ticket window, PII), concurrency-clock (`FOR NO KEY UPDATE` against bid, join,
  session KEY SHARE, refresh, login; the two races), contract-keeper (the marks served and retagged, the 503, the
  patch kind; and B16c's `3178226`). No money moves: no ledger-money.

## 6. Files
| File | Change |
|---|---|
| `contracts/openapi.yaml`, `contracts/CHANGELOG.md` | 0.13.6 (§3.1) |
| `app/modules/users/{repo,service,interface}.py`, `README.md` | `lock_account` |
| `app/modules/auth/{repo,interface}.py`, `README.md` | `revoke_user_sessions`, `ADMIN` |
| `app/modules/admin/{users_router,schemas}.py`, `README.md` | the route, `SessionsRevokeIn` |
| `docs/decisions/ADR-018-phone-login.md`, `docs/tdd.md` | as built |
| `tests/contract/test_b17_v2_contract.py`, `tests/unit/test_contract_drift_cli.py` | the retags, C9 here, `test_no_b16d_mark_left` |
| `tests/contract/test_b16d_responses_match_contract.py` | new |
| `tests/integration/test_admin_sessions_revoke.py` | new |
| `tests/concurrency/test_session_revoke_races.py` | new |
| `tests/integration/test_no_pii_in_logs.py` | the revoke in the phone-login flow |
| `docs/tasks/BACKLOG.md`, `docs/tasks/README.md` | the board (the lead: B16a's §4 rows removed, Next up; at close: B16e) |

Shared with B19 (told 27 Nov 2026): the contract and CHANGELOG (0.13.6 below its 0.13.7), `admin/schemas.py` (a
class after `DemoCreditIn`), the admin README (a paragraph at the end), `docs/tdd.md` §2.1 item 4. Nothing under
`app/modules/drops`, no migration.

## 7. Conflicts between docs (listed, not resolved silently)
1. The spec says "Contract 0.13.5" and its Read first "0.13.4": main is 0.13.5; this task takes **0.13.6**.
2. The spec's Gates require perf for `api.py`'s version string: gone since B16a (`contract_version()` reads the
   contract). No perf here (§5).
3. The spec's revoke lists no 503 in the contract, though `lock_timeout` applies: 0.13.6 adds `"503": Busy`. The
   rename's 503 (its join race) is B16e's.
4. The spec's "the conventions' 'Users (B16d, B16a)' line": B16a rewrote it; only "(B16d)" was left to remove.
5. Criterion 6 names "PRD and TDD where they describe the rename or the revoke": the PRD describes neither; the
   TDD only §2.1's sessions and §8.3's handle row. B16d adds one TDD sentence; the PRD is unchanged.
6. The spec is one task; the owner split it (27 Nov 2026). The spec isn't edited (it is the record of what was
   asked); B16e's spec takes the rename's half.
7. /pm and this session call the worktree task "B19a"; its branch is `task/B19` and no B19a spec exists (the lead's
   drift note). This plan says B19.

## 8. Risks
- **The revoke must never take `users FOR UPDATE`** (a support action would stall that user's live bids): pinned by
  `test_a_revoke_in_flight_never_blocks_the_users_bid` and the statement's text.
- **A login racing the revoke keeps its session**: documented in the contract; support revokes again.
- **The ticket window**: a ticket minted before the revoke is refused at connect (`live_sessions` at connect, B08);
  only an already-open socket lives up to 60 s. security-privacy checks it.
- **A revoke waits on a refresh's session lock** (≤ the 2 s `lock_timeout`, then 503 + `Retry-After`, nothing
  changed, the key unstored): a short wait, listed in the contract.
- **For B16e (handed over):** the rename's `users FOR UPDATE` (a key update) would make a revoke wait for it; the
  revoke's `FOR NO KEY UPDATE` makes a rename wait for the revoke; neither holds a lock the other takes after
  `users`, so no cycle.
