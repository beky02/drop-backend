# B16g — A 30-second retry for a lost refresh answer

**Status:** proposed 3 Dec 2026 by /pm, from drop-frontend's ask after F63 ("stay signed in": one `POST /auth/refresh`
per launch). The owner's answer reached /pm through drop-frontend's PM ("Yes, allow it", 3 Dec 2026). It loosens
a protection (reuse detection), so the task starts only after the owner confirms it directly in /pm's session.
The owner confirmed it directly in /pm's session (3 Dec 2026: "Start both", answering "Shall I start both B16g
(the 30-second refresh retry) and B12d part A, or only B12d?"). Started alongside B12d part A (no shared file).
Done: merged into main `7f66344` (3 Dec 2026). A used refresh token sent again within `REFRESH_RETRY_WINDOW_S` (30 s,
0..60, 0 = the strict rule) of its rotation, while the token that rotation issued is unused, the session live and
under its maximum age and the user ACTIVE, replaces that token and answers a fresh pair from the same session, once
per rotation (plan Q1); a logout with it inside the window is a plain `LOGOUT` (Q2); a replaced token sent later is
reuse (Q3); `auth.refresh_retried` (the spec's `refresh.retried`, plan §8 item 2) is audited after the commit, ids
only. Contract 0.13.37 (patch, descriptions only); no migration, golden, `ErrorCode`, flag, WS event or perf path.
`make gate` owed (BACKLOG §3).
**Depends on:** none (B16, the phone login and its sessions; the rotation in `app/modules/auth/service.py`).
**Blocks:** drop-frontend's F63 follow-up (retry once on a lost answer instead of signing out).
**Read first:** CLAUDE.md (rules 2, 3, 5, 11), TDD §2.1 and §8.2 (rotation with reuse detection),
`app/modules/auth/service.py` (`refresh`, `logout`, `_audit_reuse`), `app/modules/auth/repo.py` (sessions and
refresh tokens: `used_at`, the lock order session → token), `contracts/openapi.yaml` (`POST /auth/refresh`, its 401
text, `Session`), ADR-018 (the phone login), the B16 and B16d reports (revoke, logout).

## Why
On a weak 3G connection the server can rotate the refresh token and the answer is lost. Today the client then holds
the old token, which is already used, and a second use revokes the whole session (reuse detection). The client must
sign the player out, and the player needs a new SMS code (cost and friction).

## The rule (the owner's answer, as /pm proposed it)
- **Within 30 seconds of a token's rotation, while its successor is unused:** presenting the previous token is a
  lost-answer retry. The server revokes the unused successor and issues a fresh pair (access + refresh) from the
  **same session**. The session's sliding expiry and its maximum age (`SESSION_MAX_AGE_S`) are unchanged.
- **Outside the window, or once the successor has been used** (refreshed with, or used to log out): reuse, as
  today. The whole session is revoked, the audit row is written, the transaction commits, then 401.
- The successor can't be handed back: only token hashes are stored (rule 5: no secret in the key tables). A retry
  always gets a **new** pair; the client keeps whichever answer arrives last.
- A retry of a retry: the second successor's rotation time starts its own 30 s. Only the newest unused successor may
  be replaced, and only by its own previous token. Decide in the plan whether a chain of retries is capped, with a
  recommendation.
- `logout` with the previous token inside the window: decide in the plan (recommendation: it ends the session, as
  a logout does, since the client means to leave).
- Every lost-answer retry writes an audit row (`refresh.retried`, ids only, rule 11), so a pattern of retries is
  visible.

## Scope
1. Contract: `POST /auth/refresh`'s description and its 401 text state the 30 s rule (the window length named once,
   a server setting `REFRESH_RETRY_WINDOW_S`, default 30, bounded 0..60, 0 = today's strict rule), and the client
   rule: on a lost answer, retry once with the same old token within the window; on 401, sign out. A patch, not
   breaking (an answer that was 401 becomes 200 only inside the window).
2. The rotation: under the existing locks (session, then token), the clock is `clock_timestamp()` (rule 2); the
   window is measured from the token's `used_at`; the unused successor found by the session's newest token; its
   revocation and the new token in the same transaction.
3. Tests: inside the window with an unused successor → 200, the successor no longer works (401 without revoking
   the session? decide: it is now a replaced token; recommendation: a replaced successor presented later counts as
   reuse); outside the window → reuse and revocation as today; a used successor → reuse; the audit rows; the
   setting at 0 keeps today's behaviour; concurrency: the legitimate retry and a successor's use racing (the lock
   order decides; one wins, the other is reuse).

## Not in scope
Telebirr login (phase 2), access-token lifetime, the session's maximum age, sign-up.

## Gates
`make check` and the task's own tests (the auth slow files by file). `make gate` owed at the owner's word
(BACKLOG §3). No perf path expected (auth isn't one; say so if the plan finds otherwise). Reviews: security-privacy
(required: a loosened protection), concurrency-clock (the window's clock and the race with a successor's use).
Contract: the next free patch (0.13.37 unless another task takes it first).
