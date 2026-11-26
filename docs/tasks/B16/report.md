# B16 report — phone login, part 1: signing in with an SMS code

**Status:** built and reviewed; **`make gate` and `make perf AB=main` not run** (the owner, 26 Nov 2026: "lets
step testing and move to other process to end it", while the laptop was on battery and perf refuses there).
Branch `task/B16` (worktree `b16-aae529`), from `main` `cdee4fc`, with `main` `823d7aa` (B13d) merged in. Not
merged, not pushed. No BLOCKER or MAJOR open.

## What changed
The owner split B16 at its plan gate (26 Nov 2026): **B16** serves the code; **B16c** serves sign-up, handles,
the rename and the admin session revoke (`docs/tasks/B16c/spec.md`).

- **Contract 0.13.3** (patch: breaking only for a staging build on the telebirr mock, and none runs, the owner):
  - `POST /auth/otp/request`, `POST /auth/otp/verify`, `POST /auth/logout` served; their marks, `OtpVerifyResult`,
    `Problem.triesLeft` / `lockedUntil`, four `ErrorCode` values and `PHONE_INVALID` unmarked; two `x-pending`
    B16 entries gone; every other B16 mark retagged **B16c**.
  - Verify's key is `IdempotencyKeyV4` (random v4 only); 404 on both code routes when the phone login isn't
    served; the request's own 503; logout's 503; the caps, the floor and the verify budgets written as built;
    `POST /auth/telebirr` gains its 404 (the mock outside dev and test) and a 403 line.
- **Migration 0014** (`0014_phone_login`):
  - `users`: `msisdn` unique, `telebirr_open_id` and `display_name` nullable, `locale` default `en`, handles unique
    ignoring case, `handle_changed_at` (B16c).
  - `REPLAYED` revoke reason (CHECK added `NOT VALID`); `auth_sessions` and `users` locked first in the reads'
    order.
  - `otp_numbers`, `otp_sends`, `signup_tokens`: HMACs only, except a live sign-up token's `msisdn` (NULL once
    voided); `drop_app` only.
- **`app/core/otp.py`** (pure, tests first, 100 %): the code; the SMS text (am/en/om, ≤ 70, the WebOTP line); the
  rolling caps per number and network with a per-number ceiling that a network under its hourly floor passes;
  the lock.
- **`app/modules/auth`:** `otp.py` (request, verify, the replay, the audit of a replay, the sweep), `otp_repo.py`,
  `hashing.py` (HMAC-SHA256, a domain per use), the three routes with their per-IP, per-IPv6-site and
  per-(number, network) budgets, `logout`, `start_session` shared with the telebirr login.
- **`app/modules/users`:** `account_for_msisdn`; `upsert_from_telebirr` never matches on the number and refuses
  (403) a number another account holds; `/me` answers `displayName: null` for an account made by phone.
- **`SmsUnavailable.maybe_sent`** (the sink sets it on a timeout or an odd 202): a refused SMS voids its code; a
  maybe-sent one keeps it live and counted.
- **Settings:** `OTP_LOGIN_ENABLED`, `otp_login_served` (outside dev and test only with a real SMS provider),
  `AUTH_HASH_SECRET` (required when deployed), the caps and floor, the budgets, `REFRESH_TOKEN_TTL_S` 30 d,
  `SESSION_MAX_AGE_S` 90 d, `mock_login_served`, `WEB_HOST` ≤ 30.
- **API process:** `AppResources.sms`. **Worker:** `purge_auth_secrets` every minute.
- **Docs:** ADR-018 "As built", TDD §2.1, CLAUDE.md rule 5 (the owner's wording), the auth, users, core and
  client-config READMEs, `.env.example`.

## Criteria ↔ evidence
| Criterion | Evidence |
|---|---|
| 1. Operations as 0.13.0 describes them, marks removed, no drift | `tools.contract_drift`: OK (contract-keeper ran it); `tests/contract/test_b17_v2_contract.py` (C2–C12, `test_no_b16_mark_left`, the changelog lists) and `test_contract_valid.py` pass in `make check`; `tests/contract/test_b16_responses_match_contract.py` passed in the slow run |
| 2. Tests first; right, wrong, expired, reused, 4th try; lock and limits; replay mints and revokes; a sign-up token once (its issue: B16c consumes it); handles (B16c); telebirr users | `tests/unit/core/test_otp.py` (written first); `tests/integration/test_otp_api.py`, `test_logout_api.py`, `test_otp_sweep.py`, `test_auth_api.py`; `tests/concurrency/test_otp_guesses.py`, `test_otp_races.py` — slow run below |
| 3. No number, code or token in any log line | `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` (request, verify wrong/right/replay/other-code, a failed SMS, the lock, logout; no plain code or key stored) passed |
| 4. ADR-018, TDD §2.1 and §11, READMEs | ADR-018 "As built", TDD §2.1, auth/users READMEs. PRD and TDD §8.3/§11: B16c (the split). "`make verify` green": not run (the owner's word) |

**Runs** (each alone on the machine, by agreement with B13d and /pm):
- `make check` on `6f1b6b8` (after `main` was merged): 2,921 passed, lint, mypy, golden, import-linter green.
- B16's slow set on `c106803` (16:18–16:30, **on battery**, load 5–6): 278 tests (B16's 9 new or changed files
  plus auth, users, consent, preferences, roles, migrations, the B04 contract bodies): **276 passed, 2 failed**.
  Both are fixed in `b9b60c2`: the replay's audit row used the key `newSessionId`, which the PII scrub refuses
  ("session"); one test's caps were invalid. **Neither fix was re-run** in the slow set.
- A first slow run on `411c4ef` found `/me` failing for an account made by phone (fixed) and two test bugs.

## Gates
- **`make gate`: not run** (the owner, 26 Nov 2026). Its selection on `6f1b6b8` (`make gate DRY=1`): about 1,854
  of 1,899 slow tests (0014 touches `users` and `auth_sessions`, bid-transaction tables under B13d's D2) and
  every perf test.
- **`make perf AB=main`: not run**, owed. `app/entrypoints/api.py` and the migration reach all 18 perf tests
  (~15–20 min, AC power).
- `make verify`: not run (the owner's word only).

## Reviews (on `183f0bc`–`5e2e396`; every finding addressed by `d41f5fb`)
- **contract-keeper:** MAJOR 1 — the changelog said "no breaking change" while a staging build on the mock loses
  its sign-in: the changelog says so; the owner kept 0.13.3 (no such build runs). MINOR 4 (the switched-off 404,
  the request's 503, `IdempotencyKeyV4`, a test that no B16 mark is left) and the NITs: fixed.
- **security-privacy:**
  - MAJOR 1 — a stranger could keep the owner out by draining the per-number ceiling or by polling verify: the
    network floor (one code an hour), the per-(number, network) verify budget (6 in 10 min, also per IPv6 /48)
    and the /48 budgets. The owner accepted the residual risk until before real money.
  - MAJOR 2 — a staging sink would hand out login codes: the phone login is served outside dev and test only
    with a real provider (the owner: yes).
  - MINOR 1–4: the /48 budgets; a refused SMS voids its code (`maybe_sent`); the sweep race (`88bdbaf`); the
    voided token's number dropped and the ADR reworded. NITs: `now` after the lock, `updated_at`, the PII test's
    digit boundaries, logout's 503, `.env.example`, the replay audit row.
- **concurrency-clock:**
  - M1 — the migration's lock order could deadlock live reads: tables locked first in their order, CHECK
    `NOT VALID`.
  - M2 — the lock order documented as it is, with B16c's rules. M3 — `now` re-read after the locks and the
    window re-checked.
  - M4 — three forced races (`test_otp_races.py`). NITs N1–N7: fixed or written down (N7 in the contract).

## Deviations from the plan
- Plan §2's `tests/contract/test_b16_contract.py` became `test_b17_v2_contract.py`'s rows and
  `test_no_b16_mark_left`; `tests/unit/auth/test_mock_login_served.py` is `test_mock_login_route.py`.
- After the reviews: the per-number ceiling has a floor, verify has per-number budgets, the phone login needs a
  real SMS provider outside dev and test, a refused SMS voids its code (plan §3.3 changed; the owner's answers in
  the plan's status).
- `tools/selection.py`: `NOT_TIMED` names the three new tables (B13d's check).
- `/me`'s `displayName` became optional (the contract already allowed null).

## Follow-ups
- `make gate` and `make perf AB=main` on `task/B16` (or on `main` after the merge), at the owner's word.
- B16c: sign-up and its replay, the O13 handle rule (the owner's blocked words), `/handles/*`,
  `PATCH /me/handle`, the admin revoke, `otpLogin` true, the PRD/TDD rewrite, `claim_identity`'s NULL name (it
  would write the text "None"), the lock-order rules above; B16a then depends on B16c.
- B16b: a global hourly SMS budget before a paid provider; its spec's "retries through the worker" line reworded
  (ADR-018 "As built" 2); `SmsUnavailable.maybe_sent` for its adapter.
- Before real money: the residual lockout risk (many networks, a shared carrier-NAT address), accepted by the
  owner until then.
- The SMS copy in Amharic and Afaan Oromo (`app/core/otp.py`) for the owner and drop-frontend to check.
- drop-frontend: sync 0.13.3 (UUIDv4 verify keys, 30/90 sessions, `locale` en, the staging-on-mock 404,
  `otpLogin` false until B16c).

## Board changes for the merge
For /pm to apply after merging `task/B16` (B13e's session holds `docs/tasks/README.md` and `BACKLOG.md` now).
From the project-lead's close; B16a's `Depends on` is already edited here (`B16, B16c`), and B16c's spec is new.

**BACKLOG §1, add:**
- [ ] **B16** — reviews on `183f0bc`–`5e2e396`: contract-keeper 0 BLOCKER, 1 MAJOR, 4 MINOR, NITs; security-privacy
  0, 2 MAJOR, 4 MINOR, NITs; concurrency-clock 0, 0 MAJOR, 4 MINOR, 7 NIT. Fixes `c72f768`, `6e9cc48`, `688d393`,
  `a266852`, `5706329`, `93e21c1`, `d41f5fb`, and after the slow run `b9b60c2`; none re-read by a reviewer. No
  BLOCKER or MAJOR open (security MAJOR 1's residual: the owner's, §3)

**§2, add:**
- [ ] drop-frontend syncs contract 0.13.3: verify's Idempotency-Key a random UUIDv4 (422 otherwise), sessions slide
  30 days with a 90-day cap, `locale` defaults to `en`, `/auth/otp/*` answer 404 where the phone login isn't
  served, `POST /auth/telebirr` answers 404 for the mock outside dev and test, `flags.otpLogin` false until B16c —
  B16 report Follow-ups, CHANGELOG 0.13.3 — before its phone sign-in calls the served routes

**§3, add:**
- [ ] B16: `make gate` and `make perf AB=main`, **owed at the owner's word** ("lets step testing and move to other
  process to end it", 26 Nov 2026; on battery, perf refuses there): B16 merged without them. `make gate DRY=1` on
  `6f1b6b8`: ~1,854 of 1,899 slow tests (0014 on `users` and `auth_sessions`, B13d D2) and all 18 perf tests
  (`api.py`, the migration), ~15 min then ~15–20 min on AC power, alone on the machine. B16's slow set ran once on
  `c106803` (276 of 278, on battery); the two fixes in `b9b60c2` (the replay audit row's key, a test's caps) were
  not re-run. Run on `main` with `AB=<main before B16's merge>` — before the demo at the latest
- [ ] B16 security-privacy MAJOR 1's residual, **accepted by the owner until before real money** (26 Nov 2026): a
  stranger with many networks can still lock a number (O10) or hold it at the per-number ceiling; one behind the
  owner's carrier-NAT address shares the owner's counts; the full fixes (tries counted per network, or a verify
  bound to its request) change O10 or ADR-018 D3 — ADR-018 "As built" 3, B16 report Follow-ups — before real money
- [ ] The OTP SMS text in Amharic and Afaan Oromo (`app/core/otp.py`), for the owner and drop-frontend to check —
  B16 report Follow-ups — before a non-English code SMS goes out through B16b

**§3, remove:** "The owner's word on ADR-018's interim readings (B17a plan §5 conflict 14) … — before B16's plan
gate" (all four accepted until phase 2: B16 plan Status, §6a).

**§3, reword:**
- The CLAUDE.md row → `- [ ] CLAUDE.md's wording, the owner's to approve: rule 11's copy "Verified · number hidden"
  (drop-frontend's rule 9) — B17 report, joint plan §7 — before the demo (rule 5's replay exception: approved and
  applied by B16, `5e2e396`)`
- In the B13d D2 cost row, "B16's 0014 (`users`) is the first — B13d report Follow-ups 2 — after B16's gate, before
  B19's …" → "B16's 0014 (`users`) is the first: `make gate DRY=1` selected ~1,854 of 1,899 slow tests and every
  perf test, not run (the B16 row above) — B13d report Follow-ups 2 — before B19's gate"

**§4, remove the whole "### B16" section** (8 rows, all done by B16, plan §5; the sign-up halves of the replay
state and the UUIDv4 key are in B16c's spec), **and add "### B16c"** with one line: "The spec
([B16c](B16c/spec.md)) takes B16's Follow-ups (the account half) and the sign-up halves of B16's rows (the replay
state, the UUIDv4 key)."

**§4 "### B16b": replace the "How a failed code SMS is retried" row with these four:**
- [ ] Reword B16b's spec line "Retries through the notifications worker": settled by B16 (plan §3.3, ADR-018 "As
  built" 2): the plain code goes only from the request to `SmsPort`; a failed code SMS is retried by the user
  (resend), the adapter may retry inside `send_sms`; notices may still use the worker — B17a plan §5 conflict 12 —
  at B16b's scope
- [ ] `SmsUnavailable.maybe_sent` in the AfroMessage adapter: set on a timeout or an unclear 2xx (the code stays live
  and counted), unset on a refusal (the code is voided) — B16 security-privacy MINOR 2 — B16b
- [ ] A global hourly SMS budget (all numbers, all networks) before a paid provider sends — ADR-018 "As built" 3 —
  B16b, before the first paid send
- [ ] Outside dev and test the phone login is served only with a real SMS provider (`otp_login_served`, the owner,
  26 Nov 2026): a staging or hosted phone demo waits for B16b and B16c — B16 security-privacy MAJOR 2 — B16b's
  spec names it under Blocks

**§4 "No task yet", reword:** "Seven specs' Gates still say `make verify` (B16 criterion 4, B16a, …)" → "Six specs'
Gates … (B16a, B16b, B19, B20, B25, B26)"; in the `make board` DRAFT row, "B16's report says" → "said".

**README "## Next up"** (replace; `<sha>` is B16's merge):
- Updated 26 Nov 2026, main `<sha>`. M1 order: B16 → B16c → B16a → B16b (V2 joint plan §5).
- **In flight:** B13e (main checkout).
- **Next:** [B16c](B16c/spec.md) — the account: sign-up and its replay, the O13 handles, the rename, support's
  revoke, `otpLogin` (M, ~2 h + gates); its plan gate takes D1 (blocked words) and D2 (first rename right after
  sign-up?).
- **Then:** B16a (demo money in B16c's sign-up); B16b (AfroMessage: any hosted phone login needs it); M2 B19 → B26
  → B20 → B21.
- **Alongside:** B13e — `tools/selection.py` only (B16 added 4 lines to its `NOT_TIMED`); one gate at a time: B13e's,
  then B16's owed run, then B16c's.
- **Your asks:** B16's owed `make gate` + `make perf AB=main` (~15 + ~20 min, AC power); B16c D1, D2; tell
  drop-frontend 0.13.3; the am/om SMS copy; the rest as before (B18a's perf, D2's cost, MINORs 3/4, rule 11,
  AfroMessage).

**NEXT (the lead):** B16c, `/task B16c` after B16's merge · M (~2 h + gates) · it blocks B16a and the phone demo.
