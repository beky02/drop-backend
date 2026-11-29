# B21h plan, part A: the sign-in and the sign-up (spec scope 2, D2)

**auto-approved** (chain mode, /pm). The recommended answers below are taken under **the owner's standing approval
(27 Nov 2026)**, "Yeah lets accept there recommendations", D2 included. D1 (the top-up, payments) is the owner's
and part B's: not decided or asked here.

Scope from the project-lead (`scope B21h`, 29 Nov 2026): READY TO PLAN yes, part A only, S–M (~1–1.5 h + gates)
with BACKLOG rows 3 and 4. No migration (head stays 0020), no golden change, no perf path (`app/modules/auth`,
`tests/`, `contracts/` are on neither `PERF_PATHS` nor `HTTP_STACK`). Contract: patch **0.13.25**, wording only.

**Part B stays open** (the spec and BACKLOG §4 `### B21h` row 1 stay): scope 1 (the leave: `lock_key_nowait`, a
`KeyBusy` 503, a perf path, after B21f's perf on main), scope 3 (the top-up create, D1, phase 2; and the top-up half
of row 2, security NIT 4), scope 4 (the root `x-pending` gone: it keeps naming the leave and the top-up), criteria
2 and 4, criterion 1 for the leave.

## 1. The code check (spec scope 2): no app code changes

Read, and pinned by the tests in §2:

- **Verify** (`app/modules/auth/otp.py` `verify_code`): one transaction. Before it, only the Redis rate limits
  (`ratelimit.enforce`: nothing in the database, so nothing of the request is committed). In it: a
  `db_now_ms` read (no lock), then `otp_repo.lock_number(conn, phone_hash, nowait=True)`, the number's
  `otp_numbers` row `FOR UPDATE NOWAIT` by its server-secret HMAC: the transaction's **first lock**. Held by the
  first request with this key (or any other check of this number) → SQLSTATE 55P03 at once → the shared handler
  (`errors._handle_db` → `_shed` → `_busy`): 503 `INTERNAL`, `Retry-After: 1`, detail "busy, retry shortly",
  allowed because nothing of the request committed (`busy_allowed`). Nothing counted or written: the code check
  and every write come after the lock, and the transaction rolls back. Reading `now` before a NOWAIT lock is
  harmless (it never waits).
- **Sign-up** (`signup.py` `signup` → `signup_repo.lock_by_hash`): the token's row `FOR UPDATE NOWAIT` by its HMAC,
  the first statement; the rest as verify. Pinned already (`tests/unit/auth/test_signup_repo.py`).
- **B16's rule holds:** the replay is decided only under that row lock, so a repeat while the first runs never
  reaches it; after the first committed, the same key, number and code (verify, 2 min) or token and body (sign-up,
  15 min) mints a fresh session (revoking the first family, `REPLAYED`) or a fresh sign-up token (voiding the
  first), never the stored one. The replay state is HMACs on `otp_numbers` / `signup_tokens`; the key tables keep
  nothing for these routes.
- **No lock is added**, so no lock text is built from the MSISDN or the raw key (BACKLOG row 2's auth half: holds,
  trivially; security NIT 6).
- **The 503's detail stays the shared "busy, retry shortly"** (lead's option (a), recommended, taken): mapping the
  55P03 to a fixed `KEY_IN_PROGRESS`-like detail would add code on a credential path for text the frontend doesn't
  match on (0.13.22: match on 503 + `INTERNAL`), and on verify the row lock can't tell a same-key repeat from
  another check of the number. "At once" is shown by outcome instead (§2) plus the NOWAIT pins.

## 2. Criteria → tests

| Criterion (part A) | Test(s) |
|---|---|
| 1. Verify: a same-key repeat while the first holds its row answers 503 + `Retry-After: 1` at once, nothing counted or written by it, the first completes; after it committed, B16's fresh session (first family `REPLAYED`) or fresh sign-up token (the first voided); the replay state hashed, nothing in the key tables | `tests/concurrency/test_key_in_progress.py::test_a_same_key_verify_while_the_first_runs_is_503_at_once[signed-in, profile-required]` (holder: the account's `users` row `FOR UPDATE`, which the new session's foreign-key KEY SHARE waits on; for a new number `signup_tokens` `IN SHARE MODE`, which the new token's insert waits on) |
| 1. Sign-up: the same | `::test_a_same_key_signup_while_the_first_runs_is_503_at_once` (holder: the global audit lock, sign-up's last step) |
| 1. Verify and sign-up: after the first failed, a fresh evaluation (the code or token still usable, no replay) | `::test_an_auth_repeat_after_the_first_failed_is_decided_afresh[verify, signup]` (the first is cancelled while held: rolled back) |
| 1. "At once", durable in `make check` | `tests/unit/auth/test_otp_repo.py::test_the_number_lock_never_waits` (verify's SQL ends `FOR UPDATE NOWAIT`, and `verify_code` asks for it); sign-up's existing pin |
| 3. The join and the bid unchanged | no code touched; their tests unchanged |
| Contract: both 503s say "or a request with this Idempotency-Key is still in progress", with `Retry-After` | `tests/contract/test_b17_v2_contract.py::test_the_sign_in_routes_503_say_a_key_may_be_in_progress` (and `OWN_IN_PROGRESS_RULE`'s verify reason becomes true) |
| BACKLOG row 3: `store()`'s `ON CONFLICT` → 422 net | `tests/integration/test_idempotency.py::test_store_under_a_key_stored_by_another_request_is_422[before, meanwhile]-[user, admin]` (another transaction stored the key, committed before or while this one waits on the unique index: `store` raises 422 `VALIDATION`, this transaction rolls back) |
| BACKLOG row 4: safer play off, a same-key repeat on `PUT /me/limits` / `POST /me/break` while the first holds its key | `test_key_in_progress.py::test_safer_play_off_a_repeat_while_the_first_runs_is_503_at_once[limits, break]` (a rig with `safer_play_enabled=False`; holder: `idempotency_keys` `IN ACCESS EXCLUSIVE MODE`, which the off branch's replay read waits on after its key; the repeat answers `KeyBusy` with `KEY_IN_PROGRESS`, the first 409 `FLAG_OFF`, a third 409, nothing stored) |

No clock read or deadline in the new tests (B13a): "at once" is shown by outcome, as in the file today: the repeat
is answered while the first is still running (`not first.done()`, and still seen waiting in `pg_locks`). The first
started waiting earlier under the same 2 s `lock_timeout`, so a repeat that had waited would have outlived it.
Waits are counted by iterations. Verify's per-number limit (6 checks per network in 10 minutes, every answer
counted) is respected: each case makes at most 4 checks of its number, on a fresh database.

## 3. Files

- `contracts/openapi.yaml`: `info.version` 0.13.25. `POST /auth/otp/verify` 503: from `$ref Busy` to its own text
  (below). `POST /auth/signup` 503: the wording, and its "otherwise 400" corrected (a failed first leaves the token
  usable: a fresh evaluation). Operation descriptions and the conventions unchanged (they already say the repeat
  answers 503 at once and that these two routes say what a repeat gets). The root `x-pending` (B21h) stays.
- `contracts/CHANGELOG.md`: 0.13.25 under Frontend (mini-app): wording only, nothing to change in the app.
- `tests/concurrency/test_key_in_progress.py`: the auth cases (own functions, not `CASES` rows: their detail, their
  replay and their owner differ), the safer-play-off case, `_cancel_waiting` widened to any lock type.
- `tests/unit/auth/test_otp_repo.py` (new): verify's NOWAIT pin.
- `tests/integration/test_idempotency.py`: row 3's test.
- `tests/contract/test_b17_v2_contract.py`: the 503 wording test; verify's `OWN_IN_PROGRESS_RULE` reason.
- `docs/tasks/B21h/plan.md`, `report.md`.

No file under `app/` changes (the doc pointer from `idempotency.py`'s `store` note to its new test was dropped while
implementing: an edit there, even a docstring, pulls every slow test that imports the module into the owed
`make gate`; the test's own docstring names the net).

The new 503 texts:
- verify: "INTERNAL with `Retry-After`: another check of this number's code is still running, or a request with this
  Idempotency-Key is still in progress (answered at once, without waiting for it) | the server is briefly busy.
  Nothing was counted or changed by this request, and it doesn't mean the one in progress failed: retry after
  `Retry-After` with the same key, phone and code. If the one in progress was yours (this key, phone and code) and
  succeeded, you get what a replay gets (a fresh session or sign-up token, as above); otherwise the code is checked
  afresh."
- sign-up: "INTERNAL with `Retry-After`: another sign-up with this token is running, or a request with this
  Idempotency-Key is still in progress (answered at once, without waiting for it) | the server is briefly busy.
  Nothing was changed by this request. Retry after `Retry-After` with the same key and body: if the running one was
  yours (this key and body) and succeeded, a fresh session (the replay); if it failed, a fresh evaluation (the token
  stays usable); if a sign-up with another key used the token, 400."

## 4. Doc conflicts (listed, not picked silently)

1. `components/responses/KeyBusy` promises the retry "the stored response of the request that held the key". On
   verify and sign-up a replay mints a fresh session or token, never the stored one (ADR-018 D5, CLAUDE.md rule 5's
   B16 exception, the operations' text). Resolution, as the spec's scope 4 already says ("the sign-in routes' own
   text"): these two keep their own 503 text and stay in `OWN_IN_PROGRESS_RULE`; `KeyBusy` is unchanged.
2. The spec asks each 503 to say "or a request with this Idempotency-Key is still in progress". On verify the same
   NOWAIT also answers another key's check of the number (B16's parallel-guess rule): the text names both causes.
3. `test_b17_v2_contract.py` says verify's 503 "says so"; it was `$ref Busy`. Fixed by the new text; the test now
   checks it.

## 5. Backlog rows (§4 `### B21h`)

- Row 1 (020, rest): **narrowed**, auth done; the leave, the top-up, the root `x-pending` and 020 in full stay
  (part B).
- Row 2 (two lock-text rules): auth half **done** (no lock added); the top-up's new-orders slot stays (part B, D1).
- Row 3 (`store()`'s net): **done**, a direct test.
- Row 4 (safer play off): **done**, the off case.

## 6. Gates and reviews

- At the owner's word (27 Nov 2026): `make check`, and the new and changed test files with
  `-o faulthandler_timeout=600`, output to a file. `make gate` is owed (report §7). `make openapi` (drift) run on
  its own, it is quick. No perf path: no `make perf`.
- Reviews: **security-privacy** (the key is half a credential here: no lock text from it, never logged, the `db_busy`
  line carries the SQLSTATE only), **concurrency-clock** (the NOWAITs as the in-progress rule, the holder tests),
  **contract-keeper** (the two texts, the patch bump, `OWN_IN_PROGRESS_RULE`, 020's status). No ledger-money: no
  money path.

## 7. Risks

- The holder must let go within the first request's 2 s `lock_timeout`: the existing pattern (waits counted in
  `pg_locks` by iterations, a few statements between seeing the wait and the rollback).
- `idempotency_keys` `IN ACCESS EXCLUSIVE MODE` in the row 4 test blocks every reader of that table on that
  database while held: only the first request reads it then.
- Contract drift: `make openapi` should ignore response descriptions (the auth routes declare no `responses=`);
  checked by running it.
- B22d also bumps the contract: whichever merges second takes the next number.
