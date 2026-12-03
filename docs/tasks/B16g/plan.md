# B16g plan — a 30-second retry for a lost refresh answer

**auto-approved** (`/task B16g auto`, started by /pm). The owner confirmed the rule directly in /pm's session
(3 Dec 2026, "Start both"; the spec's Status). The standing approval (27 Nov 2026) covers the recommended answers
below. Each one keeps the protection as tight as the approved rule allows, so nothing goes back to the owner.
Branch `task/B16g` from main `81e8842` (contract 0.13.36, migration head 0024).

## 1. The rule as built

- **A lost-answer retry.** The client presents a token P that was already rotated. The server answers it like a
  fresh refresh only when all of these hold:
  - P's successor N is unused;
  - N is linked to P (§2);
  - `now < N.issued_at + REFRESH_RETRY_WINDOW_S` (strict, so 0 never matches);
  - the session is live, under `SESSION_MAX_AGE_S`, and the user is ACTIVE.

  The server then marks N **replaced**, issues a fresh pair from the same session, and writes the audit row
  `auth.refresh_retried`. Session expiry and maximum age don't change. P stays as it was.
- **Everything else stays reuse, as today:** outside the window, a used successor, a replaced successor, a second
  retry. The whole session is revoked (`REUSE_DETECTED`), the revocation commits, then the audit row is written,
  then the client gets 401.
- **The setting.** `REFRESH_RETRY_WINDOW_S` (`Settings.refresh_retry_window_s`): default 30, bounded 0..60. At 0,
  today's strict rule applies.
- **Q1. Is a chain of retries capped? Yes: one retry per rotation.** P may replace its successor once. A second
  presentation of P is reuse. The token the retry issued (T) is a new token. Its own rotation later gets its own
  window and its own single retry, and that retry may come only from T. This is how the plan reads the spec's
  "a retry of a retry: the second successor's rotation time starts its own 30 s … only by its own previous
  token". Why:
  - it matches the client rule ("retry once");
  - it bounds the used-token path, which no rate limit covers (B06 security M1), to one pair per rotation, and
    rotations are limited per session;
  - it needs no migration (§2).
- **Q2. Logout with P while a retry would be accepted: the session ends as `LOGOUT`.** No reuse audit, and no
  `auth.refresh_retried` row, since nothing is issued. The session ends either way, and this avoids a false
  REUSE_DETECTED alarm. Otherwise (outside the window, a used or replaced successor, a second retry) the session
  ends as `REUSE_DETECTED`, audited, as today.
- **Q3. A replaced successor presented later counts as reuse,** even inside the window: the session is revoked and
  audited. This keeps theft detectable. Suppose an attacker replays a stolen P in time. When the real user next
  presents the replaced N, the session is revoked for both. A quiet 401 would sign the real user out and leave the
  attacker in, with no alarm.
- **The retry path's checks:**
  - the session's maximum age and the user's status are checked as for any refresh: 401, no revocation, N left
    as it is;
  - P's own expiry is not checked again (P was valid when it rotated; N, which it stands in for, lives 30 days);
  - the new token's `expires_at` is `now + REFRESH_TOKEN_TTL_S`, as in any rotation.

## 2. Design (no migration)

`refresh_tokens` has `issued_at`, `expires_at` and `used_at`. There is no parent link and no "replaced" marker
(migration 0002). A rotation stamps P's `used_at` and N's `issued_at` from **one** `now` (`db_now_ms`, ms-floored),
so the link is an exact equality.

- **Candidates.** After locking the session and P, the server locks the other tokens of the session that are
  unused or have `used_at = P.used_at`:
  - SQL: `WHERE session_id = :s AND id <> :p AND (used_at IS NULL OR used_at = :u) ORDER BY id FOR NO KEY UPDATE`;
  - at most two rows in practice;
  - no new index, since `refresh_tokens_session_idx` serves it.
- **The decision is pure:** `app/core/refresh.py::retry_successor(rotated_at, others, now, window_s)`. It returns
  the one candidate to replace, or None. It returns that candidate only when all of these hold:
  - `window_s > 0`;
  - there is exactly one candidate;
  - it is unused;
  - its `issued_at == rotated_at`;
  - `now < rotated_at + window_s`.
- **Marking a replaced token: `used_at = issued_at`** (its own issue time). Why this choice:
  - the CHECK `expires_at > issued_at` still holds;
  - the other option (`expires_at = now`) breaks that CHECK when a retry lands in the same millisecond as the
    rotation.

  A replaced N then:
  - never links as a predecessor: its successor T was issued at the retry, later than N's own issue;
  - shows up as a second candidate when P is presented again: N's `used_at` = N's `issued_at` = P's `used_at`.
    That second candidate is the cap of one.
- **The same-millisecond guard.** Two rotations in one millisecond (P→N, then N→M at the same `now`) would make P
  look linked to M. N then also has `used_at = P.used_at` and is a second candidate, so the call is reuse. Every
  edge falls back to today's strict rule. One client can't rotate twice in one millisecond.
- **Lock order:** session (`FOR NO KEY UPDATE`) → P → the candidates (id order). Every writer of `refresh_tokens`
  takes the session row first: refresh, logout, and support's revoke (sessions only). So no new deadlock is
  possible. The drop, money and payment orders are untouched.
- **Clock:** one `now = db_now_ms(conn)`, read after all the locks (rule 2; a lock wait can't stretch the window).
  The window is measured from the successor's `issued_at`, which equals P's `used_at` (the spec's "from the
  token's used_at").
- **Audit:** `auth.refresh_retried` is written after the commit, in its own transaction, like
  `_audit_reuse`. A busy global audit lock can therefore never fail a 200 or roll the retry back (B16 concurrency
  review #2):
  - `entity` = `auth_session` and `entity_id` = the session;
  - `data` = `{"replacedTokenId", "issuedTokenId"}`: ids only (rule 11);
  - a failed audit write logs `auth.retry_audit_failed`;
  - the info line `auth.refresh_retried` (ids) is the backstop.
- **Rate limits:** unchanged (`router.py` comment only). A used token is never limited, and the cap bounds what
  it can mint. `app/shared/ratelimit.py` and `app/entrypoints/api.py` are not touched, so this is no perf path.

## 3. Acceptance criteria → tests

| Criterion (spec) | Test(s) |
|---|---|
| Inside the window with an unused successor → 200, a fresh pair from the same session | `tests/integration/test_refresh_retry.py::test_lost_answer_retry_issues_a_fresh_pair` (the new access token works on `/me`, the new refresh token rotates, same session, not revoked) |
| The replaced successor no longer works, and counts as reuse (Q3) | `::test_replaced_successor_counts_as_reuse` (401, session `REUSE_DETECTED`, the retry's token dead, one reuse audit row) |
| Outside the window → reuse and revocation, as today | `::test_retry_outside_the_window_is_reuse` (the rotation shifted 31 s back in one UPDATE) |
| A used successor → reuse | `::test_used_successor_is_reuse` |
| Q1: one retry per rotation; a second retry is reuse | `::test_second_retry_is_reuse` |
| The retry's token rotates normally, with its own window and its own single retry | `::test_retried_token_has_its_own_window` |
| The audit rows (ids only) | `::test_lost_answer_retry_issues_a_fresh_pair` (one `auth.refresh_retried`: `entity_id` = session, `data` = the two token ids, no token or hash); `tests/integration/test_no_pii_in_logs.py::test_auth_flow_logs_contain_no_pii` (the retry added) |
| The setting at 0 keeps today's behaviour | `::test_window_zero_keeps_the_strict_rule`; `tests/concurrency/test_auth_concurrency.py`'s two existing races, pinned at 0 |
| Retry path checks (max age, user status) | `::test_retry_of_an_inactive_account_is_refused_without_revoking`, `::test_retry_past_the_session_max_age_is_refused` |
| The same-millisecond guard | `::test_two_rotations_in_one_millisecond_fall_back_to_reuse` (built with UPDATEs) |
| Q2: logout with P inside the window → `LOGOUT` | `tests/integration/test_logout_api.py::test_logout_with_the_previous_token_inside_the_window_is_a_logout` |
| Logout with P outside the window → reuse, as today | `tests/integration/test_logout_api.py::test_logout_with_used_token_ends_family` (now shifted outside the window) |
| Concurrency: the retry and the successor's use race; the lock order decides; one wins, the other is reuse | `tests/concurrency/test_auth_concurrency.py::test_retry_races_the_successors_use` (both forced onto the session lock: `[200, 401]`, `REUSE_DETECTED`, the winner's token dead) |
| Concurrency: two refreshes of one token at the default window | `tests/concurrency/test_auth_concurrency.py::test_two_concurrent_refreshes_at_the_default_window` (`[200, 200]`; exactly one of the two returned tokens is the session's live one) |
| The pure decision | `tests/unit/core/test_refresh_retry.py`: window 0, the exact edge (`now == rotated_at + W` → None, 1 ms before → the successor), no candidate, two candidates, a used candidate, an unlinked candidate, a successor issued after `now`, bad input (`ValueError` / `TypeError`). app/core stays at 100 % |
| The setting's bounds | `tests/unit/auth/test_phone_login_settings.py::test_refresh_retry_window_bounds` (default 30; 0 and 60 accepted; -1 and 61 refused) |
| The SQL pinned | `tests/unit/auth/test_refresh_retry_sql.py` (the candidates' statement: the session, not P, unused or `used_at = P.used_at`, `FOR NO KEY UPDATE`; the replaced mark `used_at = issued_at`) |
| Contract 0.13.37 | `make openapi` / contract drift (no shape change); `tests/unit/test_contract_version.py`; `tests/contract/test_b04_responses_match_contract.py` (now checks the retry's 200 and a second retry's 401 against the contract) |

**Existing tests whose expectations change.** The rule changed; these are not regressions. Each presents P inside
the window while N is unused, and keeps its intent by using the successor first, by shifting the rotation out of
the window, or by pinning the window at 0:
- `test_auth_api.py::test_refresh_reuse_revokes_family` and `::test_reuse_revocation_survives_a_busy_audit_lock`;
- `test_logout_api.py::test_logout_with_used_token_ends_family`;
- `test_auth_concurrency.py::test_two_concurrent_refreshes_same_token` and
  `::test_refresh_race_forced_on_the_session_lock` (at 0);
- `test_gateway_sessions.py` (the reuse that closes sockets 4401);
- `test_no_pii_in_logs.py`, two reuse steps;
- `test_rate_limits.py::test_reuse_still_revokes_when_the_session_bucket_is_full` (shifted out of the window,
  since a stolen copy inside it would be a retry now);
- `contract/test_b04_responses_match_contract.py`.

## 4. Files

- `contracts/openapi.yaml` (0.13.37) and `contracts/CHANGELOG.md`: first (§5).
- `app/core/refresh.py` (new, pure): `Candidate` and `retry_successor`. Plus `app/core/README.md` (a row).
- `app/shared/config.py`: `refresh_retry_window_s: int = Field(default=30, ge=0, le=60)`.
- `app/modules/auth/repo.py`:
  - `TokenRow` gains `issued_at`;
  - `lock_retry_candidates`;
  - `mark_token_replaced`.
- `app/modules/auth/service.py`:
  - `refresh` and `logout` take the retry branch;
  - `_audit_retry` sits beside `_audit_reuse`;
  - a `RETRIED` outcome is added.
- `app/modules/auth/router.py`: the rate-limit comment ("a used token is never limited: reuse detection, or the
  one retry").
- `app/modules/auth/README.md`: the refresh row, the "Reuse is strict" line, a B16g section.
- `docs/tdd.md` §2.1 item 4: one sentence.
- `docs/decisions/ADR-018-phone-login.md`: an "As built · B16g" note next to the web-view mitigation.
- Tests: those in §3, and `tests/meta/timed_in_verify.py` for whatever `tools/timing_scan.py` finds (§7).

## 5. Contract (patch 0.13.37, first)

There are no schema, operation, WS event or `ErrorCode` changes. A 401 becomes a 200 only inside the window,
which is not breaking. Text changes:
- **Info description, Sessions** (lines 96–104). The strict "never retry a refresh with the same token … if a
  refresh response is lost … log in again" becomes the new rule:
  - **single-flight is still required;**
  - on a lost answer (a timeout, a gateway error without a problem body), retry **once, at once**, with the same
    token, and keep the retry's answer: the first answer's token, if it arrives late, was replaced and revokes the
    session;
  - the window is `REFRESH_RETRY_WINDOW_S`, 30 s by default (0 = no retry), counted from the server's rotation,
    so the refresh request's timeout must be well under it (about 10–15 s);
  - a second lost answer in a row, or any 401, means log in again;
  - the 429/503 "not used" rule is unchanged.
- **The rate-limit line** (line 149): "a used token is never limited (reuse detection, or the one retry)".
- **`POST /auth/refresh`:** a description (the rule, the window named once) and the 401 text (a used token
  outside the rule revokes the session).
- **`POST /auth/logout`:** an old copy inside the window ends the session as a logout. Otherwise it ends the family
  as reuse detection does.
- **CHANGELOG 0.13.37:** what changed, "Mini-app (F63 follow-up): retry once instead of signing out", sync 0.13.37.

## 6. Migration

None. Head stays 0024, and 0025 stays with B12e. project-lead also considered a parent-link column (`parent_id`)
and rejected it: it would allow chains, but chains are capped at one here, and it would collide with B12e's 0025.

## 7. Backlog, gates, review panel

- **Backlog rows taken:** none. project-lead found none on these files. The `live_sessions` pair row (B21g N1)
  stays, since `sessions.py` is not touched.
- **Gates now** (the owner's word, 27 Nov 2026: no `make gate` / `perf` / `verify` for now):
  - `make check`;
  - contract drift (`make openapi`);
  - the task's own slow files, one file at a time: `tests/integration/test_refresh_retry.py`,
    `test_auth_api.py`, `test_logout_api.py`, `test_admin_sessions_revoke.py`, `test_no_pii_in_logs.py`,
    `test_gateway_sessions.py`, `test_rate_limits.py`, `tests/concurrency/test_auth_concurrency.py`,
    `test_session_revoke_races.py`, `tests/contract/test_b04_responses_match_contract.py`.

  Before each slow batch, tell the `b12d-bid-chain` session, and wait if it is running one.
- **`python -m tools.timing_scan`:** run it on the new tests and list each find in `tests/meta/timed_in_verify.py`.
  *Amended after the concurrency-clock review (MINOR 2):* the inside-window tests' 30 s bound is server-side
  (B13a D2 = A, left to B13b), so the scanner can't see it and an entry for it would be "stale". Instead, the tests
  whose proof needs the window open (the replaced successor inside it, the same-millisecond guard) check it with
  `_window_open` (listed, kind `server`). `age_refresh_tokens`' f-string interval isn't seen either: nothing to list.
- **Owed** (BACKLOG §3): `make gate` on the merge, quoting `make gate DRY=1`'s selection. `app/shared/config.py`
  reaches most slow tests.
- **No perf path.** None of `service.py`, `repo.py`, `router.py`, `config.py` or `app/core/refresh.py` is in
  `tools/selection.py`'s perf paths or HTTP stack, and there is no migration. So `make perf AB=main` is not
  required, and no load or chaos run either.
- **Reviews:**
  - `security-privacy` (required: a loosened protection; the unlimited used-token path now mints a pair;
    ADR-018's web-view mitigation; ids only in the audit and logs);
  - `concurrency-clock` (the window's clock, the lock order session → P → candidates, the race between a retry
    and the successor's use, the same-millisecond edge);
  - `contract-keeper` (the client rules in the info description, 0.13.37);
  - no `ledger-money`: no money path.

## 8. Doc conflicts (listed, not resolved silently)

1. **The old strict rule is written in several places:**
   - the contract (info description lines 96–104, lines 149, 357–359 and 669–670);
   - TDD §2.1 item 4 ("single-use");
   - ADR-018 line 74 (reuse detection as the web-view mitigation);
   - the auth README ("Reuse is strict, with no grace window").

   The owner's direct 3 Dec answer is newer, so all of these follow it: the contract text (§5), a TDD sentence,
   an ADR-018 "As built · B16g" note, and the README.
2. **The audit action's name.** The spec writes `refresh.retried`. The module's actions are
   `auth.refresh_reuse_detected` and `auth.otp_replay_revoked`. The plan names the row
   **`auth.refresh_retried`** (the same row, in the module's prefix).
3. **The spec contradicts itself.** "The client keeps whichever answer arrives last" conflicts with "a replaced
   successor presented later counts as reuse" (Q3, recommended). If a late first answer were kept, the next
   refresh would revoke the session. The contract tells the client to **keep the retry's answer** and to ignore
   the abandoned request.
4. **"Every retry writes an audit row"** versus the audit after the commit. The row is written in its own
   transaction (as the reuse row is), so a stuck audit lock can lose a row but never a retry. That loss is logged
   (`auth.retry_audit_failed`), and the info line `auth.refresh_retried` carries the same ids. This is named
   here, and the report repeats it.
5. **The spec's chain sentence** is read as Q1 above: each rotation has its own window and a single retry.

## 9. Risks

- **A stolen old token** used within 30 s of its rotation, while its successor is unused, takes the next pair.
  Detection usually still works: the real holder's next refresh presents the replaced token, which counts as
  reuse, and everyone is signed out. The window to exploit is 30 s and one retry per rotation; the takeover lasts
  until the real holder's next refresh (about 15 minutes for an active holder, up to the 90-day maximum for one
  who never refreshes again). The taker can avoid the alarm by logging out first, and the mirror case (the
  holder's refresh of a current token stolen and rotated first, taken as the retry) leaves the taker's access
  token alive for up to 15 minutes. ADR-018 "As built · B16g" gives the whole statement (security review MINOR
  1). The owner accepted this rule; the report brings the statement to them.
- **The unlimited used-token path:** with the cap of one, it mints at most one pair per rotation (above).
- **Clock:**
  - the link is an equality of two values stamped from one `now`;
  - two rotations in one millisecond fall back to reuse;
  - a DB clock stepped back behind the rotation is reuse (`rotated_at <= now`, added after the concurrency and
    security reviews' NITs), so a step never lengthens the window; a forward step makes a late retry reuse.
- **The frontend's timeout:** a refresh timeout of 30 s or more makes every retry late, and a late retry is
  reuse. The contract says so.
- **The wide owed gate:** `config.py` reaches most slow tests.

## 10. D-decisions for the owner

None open. The rule is the owner's (3 Dec 2026). Q1 (one retry), Q2 (logout = LOGOUT) and Q3 (replaced = reuse)
are the spec's or the lead's recommendations, and each is as strict as the rule allows.
