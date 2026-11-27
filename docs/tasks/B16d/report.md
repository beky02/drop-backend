# B16d report — support's session revoke

**Status:** done; **`make gate` owed at the owner's word** ("We will make any make runs, let move to other
processes", relayed by /pm, 27 Nov 2026: no long make runs). Ran instead, with the owner's yes in this session: the
four new slow test files (32 passed) and `make check` (green). Three reviews, no BLOCKER; the one MAJOR (an
unlisted timed test) and every MINOR fixed. Branch `task/B16d` in the main checkout, from `main` `12a1bd2`,
beside B19a in its worktree (parallel mode; B16d merges first). Not pushed.

## What changed
The owner answered the plan gate in this session (27 Nov 2026), each the recommended option: **split** (support's
revoke here, the rename as **B16e** after B19's merge), **keep the perf paths** (B13b MAJOR 3: no perf for B16d),
**D1 before launch** (reserved names with the look-alike check), **D2 counts** (a case-only rename starts the 30
days; for B16e).

- **Contract 0.13.6** (patch, contract-keeper confirmed): `POST /admin/users/{userId}/sessions/revoke` served
  (its marks off, `"503": Busy`, the description adds the audited count, the replay and "a sign-in that completes
  while the revoke finishes, or after it, may keep its new session"; the 422 text names the 500 limit and an
  inexact body); the conventions' Users line untagged; the rename's marks retagged **B16e** (`PATCH /me/handle`,
  `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`, `Problem.nextChangeAt`, `Config.handle`'s text). CHANGELOG
  0.13.6: the admin-console note, and for drop-frontend's sync the generated marks table's retag (its
  `sync-contracts.test.mjs` checks `"PATCH /me/handle": "B16d"`). No schema, `ErrorCode` or WS change; no golden.
- **The route** (`app/modules/admin/users_router.py`, `SessionsRevokeIn` in `schemas.py`): SUPPORT and OPS
  (`SupportDesk`), `{reason}` (5–500, `audited_reason`) + an admin-scope Idempotency-Key. One transaction: the key
  → `users.lock_account` (**`FOR NO KEY UPDATE`**) → `auth.revoke_user_sessions` → the stored 204 → the audit row
  `user.sessions_revoked` (`{reason, sessions}`) last; then a log line with ids and the count. 404 for no such
  user (nothing stored).
- **`app/modules/auth`** (`sessions.py`, `repo.py`, `interface.py`): `revoke_user_sessions(conn, user_id)`: the
  user's sessions not revoked yet `FOR NO KEY UPDATE` in id order → `now` (`db_now_ms`) after those locks → the
  UPDATE (`revoked_at = now`, `ADMIN`) as a statement of its own, whose fresh snapshot also takes a session
  committed while the lock waited → the count. `ADMIN` beside the other reasons.
- **`app/modules/users`:** `lock_account(conn, user_id) -> AuthState | None` (repo, service, interface).
- **Docs:** ADR-018 (header, Consequences, "As built" for B16d), the auth, admin and users READMEs, TDD §2.1 item
  4; "B16d's rename" → B16e in `app/core/handles.py`'s and `auth/signup.py`'s docstrings and the users README.
- **No migration** (head 0014), no `app/entrypoints/api.py`, no `app/shared`, no `tests/_api.py`, nothing under
  bids, registrations, lifecycle, live or drops.

**B13b MAJOR 3 (the owner kept the perf paths): what changed in `app/modules/users`** — new code only, no
statement the bid transaction runs changed (`bid_identity`, the only `users` call on the bid path, is untouched;
concurrency-clock confirmed):
```python
# repo.py
_LOCK_ACCOUNT_SQL: Final = text("SELECT status, consent_version FROM users WHERE id = :id FOR NO KEY UPDATE")
async def lock_account(conn, user_id) -> Row[Any] | None  # the row or None
# service.py
async def lock_account(conn, user_id) -> AuthState | None  # AuthState(status, consent_version) or None
# interface.py: lock_account exported
```

## Criteria ↔ evidence
| # | Criterion (B16d's share) | Evidence |
|---|---|---|
| 1 | Contract 0.13.6: the revoke served, its marks off, the rename's retagged B16e, no B16d mark left; C9 here, C7 / C11's codes / `nextChangeAt` B16e; the route's xfail gone; the bodies against the schema; drift OK | `tests/contract/test_b17_v2_contract.py` (incl. `test_no_b16d_mark_left`, `test_changelog_lists_every_mark`), `tests/contract/test_routes_match_contract.py`, `tests/unit/test_contract_drift_cli.py`: in `make check`, green. `test_b16d_bodies_match_contract`: passed (204 ×3, 401, 403, 404, 422 ×2, 503 + `Retry-After`, problem+json on every error; the 503 stores and audits nothing and its key then answers 204). `tools.contract_drift`: OK |
| 3 | The revoke against a refresh of the same family, and against the user's bid (forced) | `tests/concurrency/test_session_revoke_races.py`, 4 passed: a refresh first (its new token 401 after the revoke; `revoked_at` ≥ its rotation), the revoke first (the refresh waits, then 401), a bid accepted while a revoke holds the user's row, and (added for security m1) a phone sign-in committed while the revoke waits is revoked too |
| 4 | Roles, 404, 422s, audit, every token fails, the socket 4401, 204 with nothing, the key replay | `tests/integration/test_admin_sessions_revoke.py`, 26 passed: SUPPORT and OPS 204 with 3 sessions ended and audited `{reason, sessions: 3}`, another user untouched; ADMIN, FINANCE, COMPLIANCE 403, a user token and none 401; 404 (nothing stored); 3 non-UUIDs and 6 bad bodies 422; `/me`, `/auth/refresh`, `/live/ticket` 401 for all three sessions; a rotated token dies with its session; `live_sessions` empty after; a suspended user's too; 204 with nothing (count 0); a login after keeps its session; the replay (stored 204, a later login untouched, one audit row), another reason / user 422, the key per admin, no key 422; the gateway: `recheck_sessions()` closes the user's socket 4401, another user's stays, a ticket minted before the revoke is refused at connect |
| 5 | No number, token, key or reason in a log line | `test_phone_login_logs_contain_no_pii` passed with the revoke, its replay and a 422 holding the number in its flow; the key, the reason and the admin token in the secrets list |
| 6 | READMEs, ADR-018, TDD as built | security-privacy and contract-keeper reviews; their wording findings fixed (`f323b04`) |

## Gates
| Run | Result |
|---|---|
| `make check` on `c3654b1` | green: ruff, mypy (changed files), import-linter (6 kept), golden, **3,146 passed**, 1 skipped, 8 xfailed, 54 s |
| The four new slow files (the owner's yes; B19a's go; on battery, load 5.4) | **32 passed**, 0 failed, 31.9 s, with `DROP_MEASURE_DEADLINES=1` (`f323b04`'s tests; `c3654b1` only lists one of them) |
| `tests/meta/test_b13_gate.py` after the listing | passed (B13a: the socket test listed, 10,000 / 14.7 ms = 680×) |
| **`make gate`** | **not run: owed at the owner's word** (above). `make gate DRY=1` on `4ccbce1` picked 1,732 of 2,163 slow tests (111 of 139 files; the routes rule: every test that logs in names an `auth` or `users` route), ~30 min, **no perf path**. BACKLOG §3 row: `make gate DIFF=12a1bd2..<merge>` on main |
| `make perf` | not needed: no perf-path file changed, and the owner kept the perf paths (MAJOR 3) |
| `make verify` | not run (the owner's word only) |

The race tests' waits are bounded only by the server's 2 s `lock_timeout` (B13a D2 = A), as B16c's: under heavy
load a waiter could answer 503 and fail a test (never pass it vacuously; concurrency-clock NIT 1).

## Reviews (before any test run; none alongside a gate)
| Reviewer | BLOCKER | MAJOR | MINOR | NIT | Fixed |
|---|---|---|---|---|---|
| security-privacy (`4ccbce1`) | 0 | 1 | 1 | 10 | M1: the socket test listed (`c3654b1`); m1: a session committed during the wait is revoked (a fresh UPDATE after the session locks) and the docs say "while the revoke finishes, or after it"; NITs 1–7 and 9's docstring fixed; 8 (no per-admin limit) and 10 (`SupportDesk` shared; no log on 404) to BACKLOG |
| concurrency-clock (`4ccbce1`) | 0 | 0 | 3 | 8 | MINOR 1: `now` after the session locks (`revoked_at` ≥ a rotation, tested); 2: = security m1 (fixed for a sign-in committed during the wait; one committing after the UPDATE's snapshot is documented, not fixed: locking `users` in the verify would change B16's login path); 3: = M1. NITs 2–7 fixed; 1 (the 2 s bound) noted above; 8 (0014's `LOCK TABLE auth_sessions, users` comment vs this order, true since the telebirr login) to BACKLOG |
| contract-keeper (`4ccbce1`) | 0 | 0 | 1 | 6 | MINOR 1 (drop-frontend's sync test) in the CHANGELOG; NITs 1, 2, 3, 4, 5, 6 fixed. **B16c's `3178226` re-read: it holds; closes BACKLOG §1's B16c row** (with `619ced9`, re-read in B16a) |

Not re-read by a reviewer: `f323b04` (the fixes) and `c3654b1` (the listing); the new tests ran green on them.

## Deviations
- The split (the owner, 27 Nov 2026): the spec's rename half (criterion 2, four of criterion 3's races, the
  rename's halves of 1, 5 and 6) is B16e's. The spec isn't edited.
- `revoke_user_sessions` takes the user's sessions `FOR NO KEY UPDATE` and reads `now` itself (the plan's first
  design read `now` after `users` and ran one UPDATE): the reviews' MINOR 1 and m1.
- `make gate` not run (the owner's word); the four new slow files ran instead.

## Follow-ups
- `make gate` for B16d on main (owed, the owner's word; ~30 min, AC power, alone on the machine).
- B16e's spec: the rename (`PATCH /me/handle`), D2 = counts, after B19a's merge (it reads drops); the users
  README's "For B16e's rename" note and this report's lock order (a rename's `users FOR UPDATE` and the revoke's
  `FOR NO KEY UPDATE` take turns; neither takes a lock the other takes after `users`).
- A per-admin rate limit on the revoke, as the search has (security NIT 8) — the owner's call, before any hosted
  admin console.
- A sign-in that commits after the revoke's UPDATE keeps its session (documented in the contract): locking
  `users` in a plain verify (`otp._right`, `otp_numbers` → `users`, no cycle) would close it for that path
  (concurrency MINOR 2's stronger fix) — the owner's call; not for the replays (they hold a session first).
- `SupportDesk` is shared by the support cases and the revoke (widening one widens the other; `test_roles` would
  catch it); a 404 on the revoke logs nothing (security NIT 10) — with the admin console's audit review.
- 0014's comment `LOCK TABLE auth_sessions, users` is the reverse of the revoke's (and the telebirr login's) order:
  a future migration copying it could deadlock with a revoke in flight (concurrency NIT 8) — the next migration on
  those tables.
- drop-frontend: sync 0.13.6 (the admin console's revoke; its generated marks table's retag).
