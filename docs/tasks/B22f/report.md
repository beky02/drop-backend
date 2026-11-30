# B22f report: the inbox's CLAIM_UPDATE and DEMO_CREDIT rows

This ran in chain mode (/pm) and was auto-approved under **the owner's standing approval (27 Nov 2026)**: every plan
answer is the recommended one (plan §2 D1–D8, the project-lead's scope brief of 30 Nov 2026). The one item the
owner keeps (backfill) is answered "no backfill" (D7), which changes nothing for existing players. Spec:
`docs/tasks/B22f/spec.md`. Plan: `docs/tasks/B22f/plan.md`. Contract **0.13.27** (patch). No migration (head stays
0020), no golden change, no new `ErrorCode`, no WS change, no flag, no perf path.

## 1. What changed

- **Contract 0.13.27** (`contracts/openapi.yaml`, `CHANGELOG.md`):
  - `Notification.type`'s `x-unimplemented-values` keeps only `DROP_POSTPONED: B25`.
  - The type's description gains a CLAIM_UPDATE sentence (it had none): the new `Claim.status`, never UNCLAIMED,
    one per change whoever made it, none for a change that keeps the status, and the same status can come again.
    DEMO_CREDIT's sentence now says `params.amountSantim`, sign-up or support, `dropId` null, dev/test/staging only.
  - `Notification.dropId`: "Null only for DEMO_CREDIT" (0019's CHECK).
  - CHANGELOG: the frontend notes (both types, no backfill, dev behaviour), Retires, deploy order, marks removed.
- **`app/modules/notifications/inbox.py`** (exported through `interface.py`):
  - `claim_update_row(conn, user_id, drop_id, status)`: CLAIM_UPDATE `{"status": status}` with a fresh uuid7
    reference. The status must be one of `core.claims.ROW_STATUSES` (any claim row status, never UNCLAIMED), else
    `ValueError`: only a status literal can reach `params`.
  - `demo_credit_row(conn, user_id, amount_santim=, ref_id=)`: DEMO_CREDIT `{"amountSantim": n}`, `drop_id` NULL.
  - The module docstring says which types the worker writes and which come from their own transaction.
- **`app/modules/claims/service.py`** `_follow`: when the new status differs from the one read under the locks
  (`locked.status`), the winner's CLAIM_UPDATE. Every claim write passes there (`_write`, the first confirm, the
  forfeit of an unclaimed award), so the winner's confirm and callback, the call desk's attempts, the admin's four
  targets and the 14-day job all write one, and a write that keeps the status writes none (plan D1's table).
- **`app/modules/auth/signup.py`** `_create`: after the demo credit, when it wasn't a replay, DEMO_CREDIT with the
  booked amount and the credit's ref (the user), before the two audit rows. The docstring's step 7 and lock order.
- **`app/modules/admin/users_router.py`** `credit_demo_money`: after the key store, DEMO_CREDIT with the booked
  amount and the credit's ref (the fresh uuid7), before the audit row. The docstring's lock order.
- **Docs:** `claims/README.md` (the lock line, an inbox bullet), `notifications/README.md` (the two types, the
  `{all, upTo}` window), `docs/tdd.md` §2.4 (a *B22f* note; B22a's "written only by the worker" now says "until
  B22f").
- **`GET /me/notifications`' description** (review fix, contract-keeper MAJOR 1): most notices come a few seconds
  later from the worker; CLAIM_UPDATE and DEMO_CREDIT are in the inbox once their request has answered. The read's
  description notes the rare mark (below, §6). `dropCode` and `productName` are null only for DEMO_CREDIT too.
- **Guards** (review fixes): `claim_update_row` takes only a claim row's status; `demo_credit_row` only an integer
  amount above 0 (`core.money.require_int`), both refused before any statement.
- **Tests:** `tests/integration/test_inbox_claim_credit.py` (15 tests, new), `tests/concurrency/test_inbox_races.py`
  (one new test), `tests/unit/test_inbox_schemas.py` (the two guards, 9 cases), `tests/contract/test_b17_v2_contract.py`
  (C39 and `test_no_b22f_mark_left`).

## 2. Criteria ↔ evidence (plan §4)

| Criterion | Evidence |
|---|---|
| A claim's status change writes one row, in its transaction | `test_claim_updates_follow_the_delivery_path` (7 rows over the delivery path, the loser none, `createdAt` in order), `test_a_failed_change_takes_its_row_with_it` (an error at the audit row rolls the row back with the change) |
| The winner's own changes; none without a status change | `test_the_winners_own_changes_write_rows` (a new number only, a callback while a call is due, a second callback: none) |
| UNREACHABLE (WRONG_NUMBER, the 2 h rule) and a new number | `test_unreachable_and_a_new_number` |
| The admin's forfeit, an unclaimed prize included | `test_an_admin_forfeit_writes_a_row` |
| A retried job writes no second row | `test_the_forfeit_job_writes_one_row` (2 forfeited, a second run 0; a claim waiting for our call untouched) |
| A replayed request writes no second row | `test_a_replay_writes_no_second_claim_row`: the attempt, callback, claim and PATCH replays each come after a later change a re-run would undo with a row; the stored answer comes back, no row |
| A refused change writes none | `test_a_refused_change_writes_no_row` (409 INVALID_STATE, the deadline) |
| No personal field in a claim row | `test_claim_rows_hold_no_personal_field`: a typed name, two numbers, a slot, a proof, an attempt's note, a forfeit's reason; every row read whole, none of the name, either number, the account's number, the place, the photo URL, the admin id, the note or the reason in it; `params` only `{status}`; `test_a_claim_update_takes_only_a_claim_rows_status` (unit) |
| A demo credit writes one row, idempotent | `test_an_admin_credit_writes_one_row` (a replayed key none; the ref is the ledger entry's), `test_an_admin_credit_refused_writes_no_row` (the row written then an error at the audit row: both gone; `demo_money` off, the database's refusal, the cap), `test_signup_credit_writes_one_row` (a replayed sign-up none; ref the user), `test_a_failed_signup_takes_its_row_with_it` (the row written then an error at the audit row: no account, credit or row; a second try one row), `test_no_signup_credit_no_row` (credit 0, a telebirr login), `test_a_demo_credit_takes_only_an_amount_above_0` (unit) |
| The rows match `Notification` | `test_the_inbox_serves_both_types_as_the_contract_says` (`check` against the contract; `dropId`/`dropCode`/`productName` null for DEMO_CREDIT) |
| No inbox write waits on the bid path | `test_claim_and_credit_rows_never_wait_on_the_bid_path` (a running drop, its registrations and players' wallets held `FOR UPDATE` and an uncommitted OUTBID of the same player: the claim and the credit both 200) |
| One contract patch; the marks go | `test_no_b22f_mark_left` (also the inbox's new sentence and the three null descriptions), C39; `make openapi`: drift OK (marks: B22e 5, B23b 2, B23c 4, B25 16, B26b 6, B21h 1; no B22f) |

## 3. Runs (at the owner's word, 27 Nov 2026: no `make gate`, `make perf` or `make verify`)

Every run used `-o faulthandler_timeout=600` with output to a file. No other pytest was running when each slow run
started (`ps`). The Mac was on battery; nothing here is timed.
- **`make check`** on `e243818`'s tree: ruff, ruff format, mypy (strict, changed files), import-linter (6 contracts
  kept). **4,081 passed**, 1 skipped, 2 xfailed (76 s). The first try stopped at ruff on one docstring line in the
  contract test (wrapped; then green). **After the review fixes (`984aae1`): 4,090 passed**, 1 skipped, 2 xfailed
  (68 s).
- **The new and changed slow files:** `test_inbox_claim_credit.py` **14 passed** on the first run;
  `test_inbox_races.py` **5 passed**; `tests/contract` (all of it) passed. **After the security and ledger fixes:**
  the two files again, **20 passed** (15 + 5). The contract-keeper fixes after that were descriptions and the fast
  contract test only: `tests/contract -m "not slow"` passed, drift OK.
- **The suites the change reaches:** started on 12 files (267 tests: claims, admin claims, claim jobs, B23d, claim
  concurrency, admin users, demo money, demo credit, sign-up, sign-up races, inbox notices, inbox API) while the
  reviewers worked; **stopped at about 30 % (all passing, none failed)** because, with the reviewers and a peer
  session's pytest (worktree `happy-shamir-c432af`) loading the machine, it was heading past the owner's ~15-minute
  line. ledger-money's review ran `test_admin_credit_races.py`, `test_inbox_races.py`, `test_demo_credit.py`,
  `test_demo_money_api.py` and `test_admin_users_api.py`: **57 passed** (on `e243818`). The rest is `make gate`'s.
- `bandit -c pyproject.toml` on notifications, claims, `auth/signup.py`, `admin/users_router.py`: no issue.
- `python -m tools.timing_scan`: no entry for the new tests (no clock read or deadline; the faked times are
  `attempts_back` / `deadline_passed`, already listed helpers).
- **`make gate DRY=1`** (prints only), on `984aae1`: slow tests **136 of 172 files, 2,217 of 2,803 tests** (wide:
  `auth/signup.py` and `admin/users_router.py` reach every rig that calls the API). **perf: no perf path changed.**
- No timing was judged anywhere (B13).

## 4. Reviews

The reviews ran on `e243818`, the plan's panel (§6). concurrency-clock wasn't on it (no new lock or clock read; the
insert takes a fresh key and the inbox has no foreign key). **One MAJOR (contract-keeper), fixed; no BLOCKER.** All
fixes are in `984aae1`; no reviewer re-read them.

| Reviewer | B / M / m / n | Fixed | Left |
|---|---|---|---|
| contract-keeper | 0 / 1 / 3 / 4 | MAJOR 1: `GET /me/notifications` said no notice is written in the request that caused it (now: the two are written with their change; a CHANGELOG line; the test asserts it). MINOR 2: the "none when the status stays the same" list (a new number while UNREACHABLE and a new slot while OUT_FOR_DELIVERY do change it). MINOR 3: Retires and Sync (no renderer change; the mock rows stay). MINOR 4: the dev note (a fresh sign-up is at the cap; the telebirr mock and the seed tools write none). NITs 5–8: "an admin", the callback wording, "before the key store and the audit row", `dropCode`/`productName` null only for DEMO_CREDIT, the read's rare mark | none |
| ledger-money | 0 / 0 / 1 / 3 | MINOR: the rollback tests now spy that the row was written before the error, and sign-up has its twin (`test_a_failed_signup_takes_its_row_with_it`). NIT 1: `demo_credit_row` takes only an integer above 0 (`require_int`, unit test). NIT 2: the seed tools write no row (docstring, README, CHANGELOG). NIT 3: the insert guard's clock note (README) | none |
| security-privacy | 0 / 0 / 0 / 4 | NIT-1: the privacy test covers an attempt's note and a forfeit's reason. NIT-2: "every change of `Claim.status`" passes `_follow` (the purge writes the row without changing it). NIT-3: the mark window in the CHANGELOG. NIT-4: "an admin", not "support" | NIT-2's optional structural test (that `repo.insert`/`repo.update` are called only before `_follow`): not added, the reviewer's "optionally" |

What the reviews confirmed:
- `params` is a fixed literal from server values; nothing reads the claim row's name, phone, slot, proof or admin
  id; the rows go only to the winner (read under the locks) or the credited user; no log, key-store or audit change.
- The row commits or rolls back with the change or the credit; every replay path returns before it; the lock order
  keeps the audit's advisory lock last (admin: key → wallet → ledger → keys → inbox → audit; sign-up: … → wallet →
  ledger → inbox → audit; claims: drop → award → claim → inbox → G7 → keys → audit).
- The code matches plan D1's table row by row (`core.claims` `confirm`, `callback`, `after_attempt`, `admin_set`,
  `forfeits_at_deadline`); `locked.status` is the status read before the change.
- The patch bump is right (contracts/README.md); `NotificationOut` keeps the null drop fields for DEMO_CREDIT.

## 5. Gates not run, owed

- **`make gate`** (the owner's word, 27 Nov 2026): 136 of 172 slow files. `make gate DIFF=<merge>^1..<merge>`.
- **No `make perf`**: no perf path (`make gate DRY=1`).
- `make verify`: at the owner's word, as always.

## 6. Deviations and follow-ups

- **From the plan:** none in behaviour. Added in review: the two guards (status, amount), the inbox description, the
  null descriptions of `dropCode` and `productName`. Plan §3.1's accepted window is now said in the contract's read
  description and the CHANGELOG: a CLAIM_UPDATE or DEMO_CREDIT committing at the very moment of an `{all, upTo}`
  mark, dated just before it, can be marked with it (the bell counts one fewer; the row stays).
- **Doc conflicts** (plan §3), resolved as recommended under the standing approval: the row comes before the audit
  row, not last; TDD §2.4's "written only by the worker" now says "until B22f"; "the unreachable job" doesn't exist.
- **Partial reached-suite run** (§3): stopped at about 30 %, all passing; `make gate` covers it.
- **Follow-ups:** none new. Not built, by D1 and the spec: a row for a new slot that keeps DELIVERY_AGREED (a
  product ask if the app wants one; it would need a param the contract doesn't have). B25 takes the last
  `x-unimplemented-values` (DROP_POSTPONED), and its spec can choose either way of writing it (the worker on
  `drop.postponed`, or the admin postpone's transaction before its audit row).
- **Hand-over** for B22e, B25 and drop-frontend: `side-session-notes/…/B22f-handover.md`.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B22f` (read-only, 30 Nov 2026). `<merge>` is the merge commit. It assumes B27c's
close is on main: it is (`d7d10a8`). `task/B22f` merges cleanly onto `d7d10a8` (`git merge-tree`: no shared file).
The close's one wording catch (the admin credit's row comes after its key store) is fixed on the branch.

**Merge message:**
`Merge task/B22f: the inbox's CLAIM_UPDATE and DEMO_CREDIT rows (CLAIM_UPDATE {status}: one per change of Claim.status, whoever made it (the winner's confirm and callback, the call desk, the admin's four targets, the 14-day job), to the winner, in the change's own transaction through claims.service._follow, none for a write that keeps the status, never UNCLAIMED; DEMO_CREDIT {amountSantim}: one per demo credit, sign-up's and an admin's, dropId null, in the credit's transaction before its audit row; a replay or a re-run job writes none; params only a claim row's status or an integer above 0, no personal field; no backfill); contract 0.13.27 (patch, not breaking: only DROP_POSTPONED stays unimplemented; GET /me/notifications says the two come with their change), no migration (head 0020), no golden, no perf path; review fixes (contract-keeper MAJOR 1, MINOR 2-4, NITs 5-8; ledger-money MINOR, NITs 1-3; security-privacy NITs 1-4) (make gate owed at the owner's word)`

**BACKLOG.md**

- **§1, a new B22f row** (at the end of §1, after B27c's):
  ```
  - [ ] **B22f** — reviews on `e243818`: contract-keeper 0 BLOCKER, 1 MAJOR, 3 MINOR, 4 NIT; ledger-money 0, 0, 1,
    3; security-privacy 0, 0, 0, 4; concurrency-clock not on the panel (plan §6: no new lock or clock read; the
    insert takes a fresh key, the inbox has no foreign key).
    - **Fix:** `984aae1`: contract MAJOR 1 (`GET /me/notifications` said no notice is written in the request that
      caused it; now the two are written with their change, a CHANGELOG line, the test asserts it), MINOR 2–4 (the
      "status stays the same" list, Retires and Sync, the dev note), NITs 5–8; ledger MINOR (the rollback tests
      spy the row before the error; sign-up's twin), NITs 1–3 (`demo_credit_row` takes only an integer above 0,
      the seed tools write no row, the clock note); security NITs 1–4. Also the test-only `d992df2` (the status
      guard's unit test, after the reviews' commit), and the close's wording catch (the admin credit's row after
      its key store). No reviewer re-read the fixes.
    - **Runs:** see B22f's report §3 (`make check` 4,081 passed on `e243818`, 4,090 on `984aae1`, 1 skipped, 2
      xfailed; the new and changed slow files 14 + 5 on `e243818`, 20 after the security and ledger fixes;
      `tests/contract` passed, then its fast part after the contract fixes, drift OK; ledger-money's five files 57
      passed on `e243818`; the reached suites (12 files, 267 tests) stopped at ~30 %, all passing; bandit clean;
      `timing_scan`: no new clock read; `make gate DRY=1` on `984aae1`: 136 of 172 slow files, "perf: no perf path
      changed"). On battery; no timing judged.
    - Merged `<merge>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
    - **Left:** security NIT-2's optional structural test (§4 B23c)
  ```
- **§2, a new row** (after the 0.13.26 row):
  ```
  - [ ] drop-frontend syncs contract 0.13.27 (B22f, merged `<merge>`, after B22d's 0.13.26). Not breaking: no field,
    operation or `ErrorCode` changes, no WS, golden or migration. **Mini-app:** the inbox now sends two types it
    always declared. **CLAIM_UPDATE** `{status}`: one per change of your claim's `Claim.status`, whoever made it
    (you, the call desk, an admin, the 14-day job), never UNCLAIMED, none when the status stays the same; the same
    status can come again: show each row and read the claim from `GET /awards/{dropId}`; no name, number, slot or
    address; your own action makes an unread row too (the bell +1). **DEMO_CREDIT** `{amountSantim}`: one at
    sign-up, one per admin credit; `dropId`, `dropCode`, `productName` null (only for this type); dev, test and
    staging only. **Both are in the inbox once their request has answered** (drop notices still come ~5 s later
    from the worker). **In dev:** a fresh sign-up holds one DEMO_CREDIT and sits at the ETB 1,000 cap, so `make
    test-credit` is 409 `BALANCE_CAP` (no row) until it spends; telebirr mock logins and `make seed` /
    `seed-drop` balances get no row. **No backfill.** **Marks:** an `{all, upTo}` sent while one commits can mark
    it read unseen (the bell counts one fewer; the row stays). Marks table: the two B22f rows go; only
    DROP_POSTPONED (B25) stays. No renderer change. **Retires:** nothing live; the mock's rows stay. Admin: none.
    Requests answered: none. Deploy: any order. Told by /pm, ⟨date told⟩ — B22f report §1, CHANGELOG 0.13.27 —
    before the bell reads claims and demo credits from the server (assumed)
  ```
- **§2 pointer fixes:** in the 0.13.26 row, after "the inbox's CLAIM_UPDATE and DEMO_CREDIT (B22f): keep the mock's
  fields", add "(served in 0.13.27, the row below)". Optional: in the 0.13.19 row, after "CLAIM_UPDATE and
  DEMO_CREDIT B22b", add "(B22f since, served in 0.13.27)".
- **§3, a new row** (after B27c's row):
  ```
  - [ ] **B22f** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026).
    - **Selection:** `make gate DRY=1` on `984aae1`'s tree: 136 of 172 slow files, 2,217 of 2,803 slow tests. Wide
      because `app/modules/auth/signup.py` and `app/modules/admin/users_router.py` reach every rig that calls the
      API. "perf: no perf path changed"; no migration.
    - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>`
      (which also covers the rows from B21d's to B22d's and B27c's).
    - **No perf row:** no perf path (notifications, claims, auth's sign-up, the admin users router, contracts; no
      `api.py`, bids, registrations, lifecycle or live code). The insert waits on no bid-path lock
      (`test_claim_and_credit_rows_never_wait_on_the_bid_path`); its cost on a claim or a credit isn't measured.
    - **Ran instead:** see B22f's §1 row (the reached suites stopped at ~30 %, all passing).
    - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22f report §3, §5 — before
      the demo (assumed, as B22d's)
  ```
- **§4:** no `### B22f` heading and no row naming B22f: nothing to remove or tick.
  - **`### B23c`, a new row** at the end:
    ```
    - [ ] Optional: a structural test that `claims/service.py` reaches `repo.insert` / `repo.update` only on the way
      to `_follow`, so a future claim write can't change `Claim.status` without its CLAIM_UPDATE row (all pass it
      today; the purge writes without a status change) — B22f security-privacy NIT-2 (left, the reviewer's
      "optionally"), report §4 — B23c (it changes `app/modules/claims` for `publicPhotoUrl`, assumed), or the next
      task that adds a claim write
    ```
  - **`### B25`, pointer in the DROP_POSTPONED row:** after "`x-unimplemented-values` mark goes", add "(the last one
    since 0.13.27)". Before " — B22a plan §2", add: "B22f wrote its two types in the change's own transaction
    before the audit row; B25's plan may do the same in the admin postpone's transaction (it holds the drop row:
    weigh the fan-out's size) instead of on the event (B22f report §6)".

**README.md "## Next up"** (the whole section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 30 Nov 2026, main `<merge>` (contract 0.13.27, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26b (V14). M3: B22e, B25 (V14); B23b, B23c. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B26b](B26b/spec.md) part 1 — phase kinds stored and served (`Phase.kind`: `DropDetail`, the snapshot,
  the lobby) (M, ~2 h + gates, assumed; the whole is L). The owner's order (30 Nov 2026); admin create waits on V14.
- **Then (the owner's order, 30 Nov 2026, relayed by drop-frontend's PM: features and integration first, perf
  later):** [B22e](B22e/spec.md) — 0021's `registrations` index, Me's stats and onboarding (perf owed, not waited
  for); [B23b](B23b/spec.md); [B23c](B23c/spec.md) (022 asked at its plan); [B25](B25/spec.md). One at a time:
  each bumps the contract. [B21j](B21j/spec.md) later, with the perf work.
- **Alongside, own session:** none. Every ready feature bumps the contract; B16b waits on the sender ID; B12a–c are
  hardening (later, the owner's order).
- **Your asks:** one quiet slot, deferred (30 Nov 2026): `make gate DIFF=c6e974d..<merge>`, then `make perf
  AB=788b43c`; B26b's split at its scope; B22e's D1; B21j's D1 or its top-up held; verify's wrong-try recount;
  rule 2, PRD; `endedAt`; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: gates B21d…B22f and B27c, perf B20b…B20d, full verify, rule 2/11, PRD, B27b's
  `make dev`, B27c's wss room; staging: deploys, 0017, 0020, break count; paid production: B20e, KYC; pilot: B18
  A/B, B21a knee; launch: B12, the `registrations` index (B22e).
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.27 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.26 told 29 Nov 2026; 0.13.27 ⟨date told⟩); F12e → `DEV_TLS=1 make dev` (/pm), then drop-frontend;
  V5 → B21's deploy; V14 → B26b's admin create, B25; sender ID → B16b; 022 → B23c.
```
Optional, the owner's edit: the Parked B22 line, "B22d (merged 1cfb168), B22e and B22f" → "B22d (merged 1cfb168),
B22f (merged `<merge>`) and B22e". Optional: `docs/tasks/B22d/spec.md` line 10, "the rest is B22e and B22f" → "B22f
merged `<merge>`; the rest is B22e".

**The lead's close:** BACKLOG +4 rows (§1 B22f; §2 the 0.13.27 sync; §3 B22f's `make gate`; §4 B23c NIT-2's
optional test); 0 ticked, 0 removed. New tasks: none (no MAJOR or money, lock, clock or security bug left).
**Next:** B26b part 1 (the owner's order; `app/modules/live` is a perf path: perf owed, not waited for). **Then:**
B22e, B23b, B23c, B25. **Asks for the owner:** the quiet slot (now `c6e974d..<merge>`); B26b's split at its scope;
B22e's D1; the carried-over asks. **Drift noticed:** `.claude/worktrees/magical-yalow-bd54ca` is on
`claude/b21a-2944b9`, already merged into main (/pm can remove the worktree).

## Next up

**B26b part 1** (phase kinds stored and served), the owner's order of 30 Nov 2026; then B22e, B23b, B23c, B25.
