# Backlog

Kept by the `project-lead` agent (mode `close`), started 25 Nov 2026. One row per item: `- [ ] what — source
(task, finding or commit) — what it unblocks`. A row is ticked `- [x] … **<ID>**` by the task that did it, and
removed once that task is merged. `make board` counts the open rows per section.

Follow-ups written before 25 Nov 2026 stay where they are: each report's `## Follow-ups`, and the follow-up
specs (B09h–B09m, B12a–B12c, B13a). Mode `scope` greps those reports for the files a task touches.

## 1. Review fixes no reviewer saw again

A fix made after a review, proven by a test that failed without it, that no reviewer re-read. One row per
merge: the task, the commit the review ran on, the verdicts then, the fix commits.

- [ ] **B18** — reviews on `67e11da`: security-privacy 0 BLOCKER, 0 MAJOR, 7 MINOR; concurrency-clock 0, 0, 9;
  contract-keeper 0, 4 MAJOR, 9 MINOR. Fixes `81d1539` and `650f71f`, each re-read by its reviewer (all closed). Not
  re-read: `c41e52f` (the re-reads' seven nits)
- [ ] **B13b** — review on `a56f898`: concurrency-clock 1 BLOCKER, 4 MAJOR, 4 MINOR, 2 NIT, 1 question (Q3). Fix
  `ffdcb28`, re-read on `ffdcb28`: BLOCKER 1, MAJOR 2 and MAJOR 4 closed; the re-read added 2 MINOR, 1 NIT. Not
  re-read: `013b334` (the re-read's minors: `logging.py`'s perf reach, a perf path with no perf id is red),
  `dd23943` (CLAUDE.md names `ratelimit.py` and `json_body.py`). MAJOR 3 and MAJOR 5's `uv.lock` half open, the
  owner's (§3); MAJOR 5's migration half done by B13d (D2)
- [ ] **B18a** — reviews on `4957436` (assumed: the report names no commit; the last one before the fixes), per the
  report's table: ledger-money 0 BLOCKER, 0 MAJOR, 4 MINOR; contract-keeper 0, 0, 2; concurrency-clock 0, 0, 1; NITs.
  Fix `3c2ef7b`, not re-read (its static steps, fast tests and 203 slow tests ran green). MINORs 3 and 4 left (§3)
- [ ] **B16** — reviews on `183f0bc`–`5e2e396`: contract-keeper 0 BLOCKER, 1 MAJOR, 4 MINOR, NITs; security-privacy
  0, 2 MAJOR, 4 MINOR, NITs; concurrency-clock 0, 0 MAJOR, 4 MINOR, 7 NIT. Fixes `c72f768`, `6e9cc48`, `688d393`,
  `a266852`, `5706329`, `93e21c1`, `d41f5fb`, and after the slow run `b9b60c2`; none re-read by a reviewer. No
  BLOCKER or MAJOR open (security MAJOR 1's residual: the owner's, §3)
- [ ] **B13e** — review on `88d42d9`: concurrency-clock 0 BLOCKER, 1 MAJOR, 3 MINOR, 9 NIT. Fix `787971f`, re-read by
  the same reviewer (all closed); the re-read added n1 MINOR, n2 NIT. Not re-read: `ef76fc2` (n1: a decorator
  registers on its object whatever the method; n2: only a registration's order is code); `make gate` green on
  `ef76fc2`. The same re-read closed B13d's `07df797` (n1, n2), so B13d's row is gone; its two NITs left: §4
  `tools/selection.py`
- [ ] **B13f** — review on `4cb5e16`: concurrency-clock 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT; fixed in
  `d1571d1` (m1: only `admin_truncate`'s TRUNCATE names no table; n3, n4 fixed; n1, n2 stated), not re-read;
  `make gate` green on `de7e5e7` (234 s). No BLOCKER or MAJOR open
- [ ] **B16a** — reviews before the fixes, on `2ed0a7f` (assumed: the report names no commit; the last one before
  them), concurrency-clock's after `640204d` (its races were forced by then): ledger-money 0 BLOCKER, 0 MAJOR, 2
  MINOR, NITs; security-privacy 0, 0, 0, NITs; contract-keeper 0, 0, 1 MINOR, NITs; concurrency-clock 0, 0, 0, NITs.
  Fixes `243f65e`, `640204d`, `c620aee`, `0217883`, none re-read by a reviewer; `make gate` green on `0217883`
  (2,149 s, perf included, loaded). No BLOCKER or MAJOR open; concurrency-clock's three left NITs in §4
- [ ] **B16d** — reviews on `4ccbce1`: security-privacy 0 BLOCKER, 1 MAJOR, 1 MINOR, 10 NIT; concurrency-clock 0, 0,
  3 MINOR, 8 NIT; contract-keeper 0, 0, 1 MINOR, 6 NIT. Fixes `f323b04` (the sessions locked before the clock, a
  sign-in committed during the wait revoked too, the wording) and `c3654b1` (M1: the socket test listed in
  `tests/meta/timed_in_verify.py`), not re-read by a reviewer; the four new slow files ran green on `f323b04`'s
  tests (32 passed) and `make check` on `c3654b1`; `make gate` owed (§3). No BLOCKER or MAJOR open; security NITs 8
  and 10, concurrency MINOR 2's stronger fix and NIT 8 left as rows (§4)
- [ ] **B19a** — reviews on `6c5ba1e`–`771382f`: security-privacy 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT; contract-keeper
  0, 0, 2 MINOR, NITs; concurrency-clock 0, 0, 3 MINOR, 3 NIT. Fixes `2697622` (security), `09b872e` (contract),
  `030c3bb` (concurrency) and, after the migration's slow run, `0492025` (the seed's codes, a test's `min(uuid)`);
  none re-read by a reviewer. `test_b19_migration.py` 46 passed and the API's three files 114 passed on `0492025`;
  `make check` green on main `d337806`; `make gate` and perf owed (§3). No BLOCKER or MAJOR open; contract NITs 5
  and 6 and security MINOR 1's span half left as rows (§4); concurrency NIT 5 left (a same-key retry works)
- [ ] **B16e** — reviews on `74679a5` (assumed: the report names no commit; the last one before the fixes):
  contract-keeper 0 BLOCKER, 0 MAJOR, 3 MINOR, NITs; security-privacy 0, 0, 4 MINOR, 4 NIT; concurrency-clock 0, 0,
  4 MINOR, 5 NIT. Fixes `c1896b6` (contract), `a2b92a4` (security M1, N3), `610ad62` (concurrency: no rename in the
  minute before a joined drop starts, 503 on a swap deadlock), none re-read by a reviewer; the new slow files 49
  passed on the final code and `make check` 3,245; `make gate` owed (§3). No BLOCKER or MAJOR open; security M2, M3
  and N2 in §3, N1's bids comment, N4, concurrency NIT 7 and contract's two NITs in §4
- [ ] **B19b** — reviews on `79201ba`: ledger-money 0 BLOCKER, 0 MAJOR, 2 MINOR, 3 NIT; security-privacy 0, 0, 2
  MINOR, 3 NIT; contract-keeper 0, 1 MAJOR, 2 MINOR, 3 NIT; concurrency-clock not run (no lock, no clock). Fixes
  `8fb3afc` (money MINORs 1–2 and NIT 1; security MINOR 1 and NITs 1–3) and `153569d` (contract MAJOR 1, MINORs 2–3,
  NITs 4–6). No reviewer re-read them; `make check` and the four slow files (60) were green on `153569d`. Left:
  money NIT 2 and security MINOR 1's cap and MINOR 2 (§4). No BLOCKER or MAJOR open
- [ ] **B23a** — reviews on `6c1aebb`: ledger-money 0 BLOCKER, 0 MAJOR, 1 MINOR, 5 NIT; security-privacy 0, 0, 3
  MINOR, 3 NIT; contract-keeper 0, 2 MAJOR, 2 MINOR, 4 NIT; concurrency-clock not run (no lock; one statement time
  limit on a read). Fixes `7ed86e7` (money MINOR 1's route half, NITs 2–6; security MINORs 1–2, MINOR 3 in part,
  NITs 1–3; contract MAJORs 1–2, MINORs 1–2, NITs 1–4) and `7f3ab96` (two test faults: the contract test's cap, the
  ingress zone). No reviewer re-read them; `make check` 3,375 passed on `7ed86e7`, the 166 slow tests green on the
  final code; `make gate` owed (§3). No BLOCKER or MAJOR open. Left: security MINOR 2's index (B12c), MINOR 3's
  span and Sentry half (B12a), NIT 3's `_AWARD` half (done in B23c, `fce2cd9`); money MINOR 1's repo-wide half (§4, no task yet)
- [ ] **B26a** — reviews on `abc2b3d`: contract-keeper 0 BLOCKER, 1 MAJOR, 3 MINOR, 8 NIT; concurrency-clock 0, 0
  MAJOR in B26a's diff (1 MAJOR on B20's design, answered by B20a's D1), 6 MINOR, 3 NIT; ledger-money and
  security-privacy not run (no money, auth or personal data path changed). Fixes: contract-keeper's MAJOR, MINORs and NITs in `c73eab4` (the
  CHANGELOG's sync / `b35ab73` rule, `contracts/README.md`'s hash-case phases, row counts, the B26b `x-pending` for
  the caps); concurrency-clock MINORs 1, 2, 4 in `29a567b`, MINORs 3, 5 and NIT 1 in `486945e`. No reviewer re-read
  the fixes. On `486945e`: `make check` 3,394 passed; `make golden` clean; contract drift OK; `tests/contract -m
  "not slow"` and `tests/property` (500) green; `test_b26_migration` + `test_migrations` 18 passed. The other nine
  slow files ran on `c8695f6` (290 passed). Merged `f6b45b0`; `make gate` and perf owed (§3). No BLOCKER or MAJOR
  open in B26a's diff. Left: contract-keeper NIT "422s naming the safety stop" (done in B26c, `26c1eed`);
  concurrency-clock MINOR 6 (§4 B09f), NIT 2 (done in B21b, `d9f4161`), NIT 3 (§4 B12c)
- [ ] **B24** — reviews on `56c8a5d`: ledger-money 0 BLOCKER, 0 MAJOR, 3 MINOR, 4 NIT; contract-keeper 0, 1 MAJOR, 3
  MINOR, 5 NIT; concurrency-clock and security-privacy not run (no lock, no clock; a read of the caller's own rows).
  Fix `c8d5e98` (money MINORs 1–3, NITs 1–2; contract MAJOR 1, MINORs 1–3, NITs). No reviewer re-read it; `make
  check` 3,458 passed on `c8d5e98`, the changed slow files 57 passed on `c8d5e98`; merged `172945e`; `make gate`
  owed (§3). No BLOCKER or MAJOR open. Left: money NIT 3 (look-alikes read only in a whole code; documented), NIT 4
  (`productName` read live: no API renames a product since B29's create-only route; the freeze
  waits for an update route, §4); contract NITs `app/modules/bids/README.md:86` (done in B21c, `e1ad723`)
  and "any 5-character Crockford string reads as a drop code" (kept: `GET /drops/by-code` reads it so)
- [ ] **B20a** — reviews on `8c9dd12`: concurrency-clock 0 BLOCKER, 0 MAJOR, 5 MINOR, 4 NIT; ledger-money 0, 0,
  3 MINOR, 1 NIT; contract-keeper 0, 0, 4 MINOR, 3 NIT; security-privacy not run (no auth or personal-data change;
  the new log line carries a drop id and ms). Fixed in `9f9cacf` (concurrency MINORs 1–3, NITs 6–9; money MINORs
  1–2, NIT 1; all of contract-keeper's); no reviewer re-read it. `make check` and the changed slow files green on
  `9f9cacf`, `make check` 3,481 passed on the merged tree; merged `87f2b41`; `make gate` and perf owed (§3). No
  BLOCKER or MAJOR open. Left: concurrency MINORs 4–5 (§3), money MINOR 3 (§4 B09f)
- [ ] **B23e** — reviews: contract-keeper on `719add2` (read to `e8f8f7a`) 0 BLOCKER, 2 MAJOR, 5 MINOR, 8 NIT;
  security-privacy on `e8f8f7a` 0, 0, 2 MINOR, 7 NIT; ledger-money and concurrency-clock not run (no money, lock or
  clock). Fixes `e8f8f7a` (contract MAJORs 1–2, MINORs 1–5, NITs 1–5 and 7) and `b7604d9` (security MINORs 1–2, NITs
  1–3 and 5); no reviewer re-read them. On `b7604d9`: `make check` 3,556 passed; `test_share_page.py`,
  `test_b23e_responses_match_contract.py` and `tests/ingress` 165 passed, the ingress PII scan clean; merged
  `2a0e1bf`, `make check` 3,556 passed there; `make gate` owed (§3). No BLOCKER or MAJOR open. Left: contract NIT 6
  (§4, no task yet); security NIT 6 (§4 B12b), NIT 7 (§3, the share previews row), NIT 4 (kept: nothing fetches the
  page cross-origin, and the CORS middleware adds `Vary: Origin` where it answers an allowed origin)
- [ ] **B21a** — reviews on `4389920`–`d691223` (the code unchanged across them): contract-keeper 1 BLOCKER, 2 MAJOR,
  4 MINOR, 6 NIT; concurrency-clock 0, 1 MAJOR, 5 MINOR, 9 NIT; security-privacy 0, 1 MAJOR, 4 MINOR, 6 NIT;
  ledger-money not run (no money path). Fixes `7fc2901` (every BLOCKER and MAJOR, every MINOR but concurrency m5 and
  security MINOR 3, the NITs); no reviewer re-read it (the reviewers' 14 probes pass after it). On `7fc2901`: `make
  check` 3,670 passed; the gateway's slow files 84 passed; `tests/ingress` 141 passed; merged `4bf5bab`; `make gate`
  and perf owed (§3). No BLOCKER or MAJOR open. Left: concurrency m5 and security NIT 8 (§4 No task yet, the recount),
  security MINOR 3 (§4 No task yet, the connect cost); a runtime guard in `admit` (dead code under mypy)
- [ ] **B23d** — reviews on `29bf307` (read with `c7ddfe8`'s test edits, then uncommitted): security-privacy 0
  BLOCKER, 0 MAJOR, 2 MINOR, 7 NIT; contract-keeper 0, 0, 5 MINOR, 11 NIT; ledger-money and concurrency-clock not
  run (no money path, no new lock: the claim keeps drop → award → claim; `confirmed_at` is `_claim_now`'s value,
  guarded in the database). Fixes `8dcba4d` (contract MINORs 1–5 and most NITs; security NITs 2, 3, 4 and 7); no
  reviewer re-read them. On `8dcba4d`: `make check` 3,658 passed, `make openapi` drift OK, `timing_scan` exit 0;
  the 10 slow files 182 passed (the first try hung over an hour, its dump lost: §4 No task yet); `main` merged in
  at `c4389a7`: `make check` 3,743 passed; merged `4a08492`, `make check` 3,743 passed there; `make gate` owed
  (§3). No BLOCKER or MAJOR open. Left: security MINOR 1 (§4 B12b, the request hash), MINOR 2 (§4 B12a, the
  owner's call), NIT 1 (§4 B12b; B23c left it), NIT 5 (§4 B12b), NIT 6 (§4 B12a); contract-keeper's "four fields" in README's
  Next up (gone with B23d's close)
- [ ] **B21b** — reviews on `9403197`: concurrency-clock 0 BLOCKER, 0 MAJOR, 2 MINOR, 5 NIT in B21b's diff (outside it,
  pre-existing, 1 MAJOR and 1 NIT: the MAJOR done in B21d, `788b43c`; the NIT done in B21f, `8dfaf28`);
  security-privacy 0, 0, 2 MINOR, 4 NIT; contract-keeper 0, 0, 3 MINOR, 7
  NIT; ledger-money not run (no money path). Fixes `f565b4c` (all of them; concurrency NIT 5 is the report's).
  Concurrency MINOR 2 changed behaviour: a resume read while the database clock is behind its pause answers 503
  `INTERNAL` + `Retry-After` and the approval stays PENDING, no longer a floored 0 ms pause. No reviewer re-read the
  fixes. On `f565b4c`: `make check` 3,829 passed; the changed slow files 74 passed (146 + 80 + 274 before, on
  `1b299c9` / `9403197`); fast tests with coverage 100 %; bandit, `make golden`, format, full mypy clean; merged
  `d9f4161`; `make gate` and perf owed (§3). No BLOCKER or MAJOR open in B21b's diff. Left: the
  `registered` recount (§4 No task yet)
- [ ] **B13g** — concurrency-clock on `d69870a`: 0 BLOCKER, 1 MAJOR (Ctrl-C lost pytest's last output and orphaned
  it), 3 MINOR (a failed write stopped the run; a held pipe could hang `tee`; a re-run wiped the log), 2 NIT; all
  fixed in `242a1ae` (`tools/runlog.py`, tests); no reviewer re-read it. `make check` 3,758 passed on `242a1ae`;
  `main` (B21b) merged in at `60ed500`, `make check` 3,844 passed there; merged `54deaa8`; `make gate` owed (§3).
  Left: the meta test's literal `"pytest"` match (§4 No task yet)
- [ ] **B21d** — review on `c4f8d9c`: concurrency-clock 0 BLOCKER, 0 MAJOR, 2 MINOR, 6 NIT; ledger-money,
  security-privacy and contract-keeper not run (no money path, no new output, no contract: plan §4). Fix `eb8be47`
  (MINOR 1 and 2, NIT 1, 2, 5 and 6); no reviewer re-read it. Also fixes
  `test_b23a_winners_api.py::test_winners_are_capped`, broken on main since `d9f4161` (B21b's players-only log),
  found by the owner's `make verify` on `d1e74db`, and `insert_user`'s numbers past the seed's (`test_invariants.py`
  alone failed on main). On `f8e4aaa`: `make check` 3,862 passed; `test_b15_clock_step.py` + `test_invariants.py` +
  `test_b23a_winners_api.py` 85 passed; the criterion 1 test fails on main's `service.py` (`['bid_hash_chain']`);
  merged `788b43c`; `make gate` owed (§3). No BLOCKER or MAJOR open. Left: NIT 3 (pre-B21b data and a step back:
  plan §1.5, no code), NIT 4 (§4 B12c), the time-placement limit (done in B21i, `d0ecb7e`)
- [ ] **B20b** — reviews on `0bef157` (concurrency-clock read with `cd16ff5`): ledger-money 0 BLOCKER, 0 MAJOR, 1
  MINOR, 4 NIT; contract-keeper 0, 2 MAJOR, 2 MINOR, 6 NIT; concurrency-clock 0, 0, 2 MINOR, 7 NIT;
  security-privacy not run (one boolean, never logged: plan §7). Fixes `cd16ff5` (ledger-money's, concurrency
  MINOR 2), `63c3327` (contract-keeper's, concurrency NIT 1), `b5a7aec` (concurrency-clock's): every finding fixed,
  concurrency NIT 6 being the NIT 8 row closed below. Ledger-money's MINOR changed behaviour: an un-ticked join
  without the body is answered before the drop lock, never queued behind a held drop. No reviewer re-read the
  fixes. The tests then found `Literal[True]` taking `1` and `1.0` (`a3323c8`: a strict boolean that must be
  true), the NOWAIT test's `lock_timeout` unlisted (`9c1a542`, B13a) and `test_migrations.py`'s column list
  (`a3d021d`). On `1aa1c80` (main `788b43c` merged in): `make check` 3,864 passed; the five new and changed slow
  files 93 passed; 13 more slow files 199 of 201, both failures `test_migrations.py`'s list (9 passed on
  `a3d021d`); `make openapi` drift OK, `timing_scan` clean; merged `a0a77ab`; `make gate` and perf owed (§3).
  No BLOCKER or MAJOR open. Left: a key reused on `/me/consent` or `/me/preferences` during a live join
  (pre-existing, done in B21e, `d6a4d4b`); `isAdult`'s `Literal[True]` (pre-existing, done in B22g, `0e04f1b`)
- [ ] **B21g** — reviews on `8ada418` (launched before main `a0a77ab` was merged in as `60570b2` during them; that
  merge touches no file they reviewed): concurrency-clock 0 BLOCKER, 0 MAJOR, 1 MINOR, 5 NIT; security-privacy 0, 0,
  2 MINOR, 4 NIT; ledger-money and contract-keeper not on the panel (plan: no money path, no contract). Fixes
  `a1544d2`: concurrency MINOR 1 (= security M1), NITs 1–4; security M2 (`READ_TIMEOUT_S` 20 s), N2–N4. No
  reviewer re-read the fixes. On `a1544d2`: `make check` 3,882 passed, the four slow files 57 passed, `timing_scan`
  exit 0; merged `9fd3bc7`; `make gate` and perf owed (§3). No BLOCKER or MAJOR open. Left: concurrency NIT 5 (the
  §3 A/B), security N1 (§4 No task yet, the recheck by session id)
- [ ] **B22a** — reviews on `8b0d060` (contract-keeper read `c88ec75`, with main `9fd3bc7` merged in):
  security-privacy 0 BLOCKER, 0 MAJOR, 1 MINOR, 10 NIT; concurrency-clock 0, 0, 3 MINOR, 6 NIT; contract-keeper
  0, 0, 2 MINOR, 8 NIT; ledger-money not on the panel (plan §9: no money moves; the cancel notice reads B10's
  refund sum). Fixes: `313706b` (security M1, NITs 1, 4, 8 fixed, NIT 3 written up) and `ac053ad` (concurrency
  MINOR 1–3 and NITs 1, 2, 3, 6 fixed, NITs 4, 5 written up; contract MINOR 1–2 and NITs 1, 2, 5–8 fixed, NITs 3, 4
  written up). What the fixes changed in behaviour: the result and cancel rows go in in chunks of 500 and last in
  B10's event transaction (MINOR-1, -2); a pass that races the close writes no OUTBID (NIT-2); the same `ids` in
  another order count as one request on replay (contract NIT 6); a mark made after a clock step back skips rows
  dated after the clock instead of answering 500 (contract NIT 7); `drop_readonly` has no grant on the inbox
  (security NIT 1). No reviewer re-read the fixes. On `ac053ad`: `make check` 3,947 passed; 241 slow tests passed
  (the inbox's files, the new `tests/concurrency/test_inbox_races.py` and six reached files), run on battery, so no
  timing was judged; `make openapi` drift OK; merged `6cd6c49`; `make gate` owed (§3), no perf path. No
  BLOCKER or MAJOR open. Left: security NIT 2 (§4 B12a), NIT 5 (accepted: one UUID in two letter cases is one id),
  NIT 7 (§4 B12b), NITs 9 and 10 (done by B22c, `7aca598`)
- [ ] **B21c** — reviews: concurrency-clock on `7dbc791`, contract-keeper on the staged merge of `7bbe802`:
  concurrency-clock 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT; contract-keeper 0, 1 MAJOR, 2 MINOR, 5 NIT; ledger-money (in
  the spec's panel) not run (/pm's brief; criterion 1's tests compare every row a bid writes and check the books).
  Fix `42d7fbc` (concurrency MINOR 1–3, NITs 1, 3, 5; contract MAJOR 1, MINOR 1–2, NITs 1–5). What it changed in
  behaviour: the ceiling starts in the route's first dependency, before the session check (its pool wait counts); a
  rejection is checked against the ceiling again after its checkout and before COMMIT (rolled back past it); a bid
  that gets the drop row past its ceiling lets it go at once; no try or pause with under 10 ms left (`MIN_TRY_MS`);
  a 57014 with no ceiling is labelled `CANCELED`; the top-up's 503 names B21e (D1). No reviewer re-read the fix. On
  `42d7fbc`: slow batch 3 (the six bid files, `test_b09d_flood.py`, `test_bid_vs_closer.py`) 97 passed; on `2ecf4c8`
  `make check` 3,950 passed. Merged `e1ad723`; `make gate` and perf owed (§3). No BLOCKER or MAJOR open. Left:
  concurrency NIT 2 (§4 No task yet), NIT 4 (§3, the owed full `make verify`)
- [ ] **B22c** — reviews on `fd86e99`: contract-keeper 0 BLOCKER, 1 MAJOR, 3 MINOR, 3 NIT; security-privacy 0, 0,
  2 MINOR, 6 NIT; concurrency-clock 0, 0, 1 MINOR, 4 NIT; ledger-money not on the panel (plan §5: no money path).
  Fix `4d7a04b`: contract MAJOR 1 (a late joiner gets no SMS and no DROP_STARTING, now in the contract and
  CHANGELOG), MINORs 2–4, NITs 5–7; security MINOR 1 (inbox nudges to ACTIVE accounts only), MINOR 2's premise
  (plan D5 corrected), NITs 3, 4, 5, 7; concurrency MINOR 1 (each drop's fan-out isolated), NIT 2 (the window
  checked on the in-transaction row). In behaviour: a suspended or closed account gets no DROP_STARTING or OUTBID.
  No reviewer re-read the fix. `make check` 3,950 and the four changed slow files 75 passed on `0fddf20`; merged
  `7aca598`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open. Left: security MINOR 2 and concurrency
  NIT 3 = security NIT 6 (decided at B20c's gate, D2: the read-once fix in §4 No task yet, P5), concurrency NIT 4
  (§3), NIT 5 (done in B20c, `36af30a`)
- [ ] **B21f** — review on `dd19302`: concurrency-clock 0 BLOCKER, 0 MAJOR, 2 MINOR, 9 NIT.
  - **Not run:** ledger-money, security-privacy and contract-keeper. The refunds are unchanged, the audit data holds
    only times and a seq, and there is no contract change (plan §4).
  - **Fixes:** `0b98cd2` (MINOR 1–2, NIT 1–5, 7 and 8) and `18ead49` (NIT 6); NIT 9 is informational. MINOR 1 (mixed
    versions) is closed by a rule, not by code: migrate, deploy and roll back only between drops (§3 deploy row). No
    reviewer re-read the fixes.
  - **Runs:**
    - `make check`: 3,950 passed on `eedcba8` and on `0b98cd2`;
    - slow batch on `18ead49`: 19 files, 350 passed;
    - the changed six slow files on `0b98cd2`: 95 passed;
    - the four step-back tests fail on main's `app/`.
  - Merged `8dfaf28`; `make gate` and perf owed (§3). No BLOCKER or MAJOR open.
  - **Left:** placement by seq (done in B21i, `d0ecb7e`), `endedAt` for a cancel (§4 No task yet), CLAUDE.md rule 2
    (§3).
- [ ] **B21e** — reviews on `611d28f`: concurrency-clock 0 BLOCKER, 1 MAJOR, 1 MINOR, 9 NIT (re-checked on
  `82871be`); security-privacy 0, 0, 1 MINOR, 5 NIT; contract-keeper 0, 0, 4 MINOR, 9 NIT; ledger-money not on the
  panel (plan §5: the test credit still books once). Fixes `82871be` (contract-keeper MINOR 1–4, NITs 5–13;
  security MINOR 1, NITs 2, 3, 5, the optional D5 test) and `0bac28a` (concurrency MAJOR 1, MINOR 1, NITs 1–5, 7's
  comment). No reviewer re-read the fixes. Nothing served changed in behaviour; in the contract: `KeyBusy` on the two
  keyed operations not built yet (B25's postpone, B23c's photo consent), the join's wait behind a key another
  request holds written down (about 2 s, before the drop, then 422 or 503), the B21h mark narrowed to the leave and
  the top-up; the rest tests (the stale admin create race rewritten for the 503, a completeness test, the D5 test)
  and docs. Runs: `make check` 3,970 on `611d28f`; slow batch 1 (23 files) on `82871be` 477 passed, 2 failed (the
  stale test, fixed in `0bac28a`; the resume flake, §3); slow batch 2 (5 files) 83 passed and `make check` 3,956 on
  `0bac28a`; after main's merge (`d10b602`) `make check` 3,956 and two slow files 61 passed; on the report commit
  `make check` 3,956 (`lock_key`'s body back to main's); batch 2 and later ran on battery (no timing judged). Merged
  `d6a4d4b` (`make check` 3,956 on main after it, /pm); `make gate` owed (§3), no perf path. No BLOCKER or MAJOR
  open. Left: concurrency NIT 6 (§4 B12a), the `store()` net (done in B21h, `3e6b488`), NIT 9 with security NIT 4
  and security NIT 6 (NIT 6's auth half done in B21h, no lock added; the rest §4 B21j), NIT 8 no change (that
  bullet lists the mini-app's 2 s routes)
- [ ] **B21i** — review on `250d631`: concurrency-clock 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT.
  - **Not run:** ledger-money, security-privacy and contract-keeper. There is no money path, the check reads times
    and a seq the role already reads, its violations hold ids only, and there is no contract change (plan §4).
  - **Fixes:** `1a2a818` (MINOR 2 and 3, NIT 2–5). MINOR 1 is older than B21i (`deadline_after` isn't hashed)
    and goes to §4 B12c. NIT 1 needs no change. No reviewer re-read the fixes.
  - **Runs:**
    - `make check`: 3,973 passed on `250d631`, 3,979 on `1a2a818`;
    - unit and property: 41 passed on `1a2a818` (two properties, 500 examples each, both row shapes);
    - `test_b15_clock_step.py` + `test_invariants.py`: 73 passed, on `250d631` and on `1a2a818`;
    - criterion 1's database test fails on main's `service.py` (`assert [] == ['bid_hash_chain']`);
    - three mutants killed; `timing_scan` exit 0.
  - Merged `d0ecb7e`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:**
    - each position/time disagreement flagged on its own, a `resumedAt` warning kind, and `deadline_after`
      outside the hash (review MINOR 1, older than B21i) (§4 B12c);
    - a half-written pair (§3, B21f's deploy row).
- [ ] **B20c** — reviews on `d4f12d6` (the code as at `60f6058`): ledger-money 0 BLOCKER, 0 MAJOR, 3 MINOR, 7 NIT;
  contract-keeper 0, 0, 2 MINOR, 9 NIT (patch confirmed); security-privacy 0, 1 MAJOR, 5 MINOR, 5 NIT;
  concurrency-clock not on the panel (plan §4: no lock or clock change; the off branch of the settings routes takes
  fewer locks).
  - **Fix:** `de5bfc9`: ledger MINOR 1–3, NITs 4–6, 8–10; contract MINOR 1–2, NITs 1–8, NIT 9 in part (the
    reused-key 422); security MAJOR 1 (`test_config_api.py` followed the rig, now on; a new test pins `/config`'s
    phase-1 off over HTTP), MINOR 2–5 (3–5 written into B20d's spec), NIT 3 in part, NIT 4. Re-read on `f3b0580`
    by B20d's ledger-money (ledger MINOR 1–3, NITs 4–6, 8–10 hold) and security-privacy (MAJOR 1, MINOR 2 hold)
    (B20d plan D7). Contract-keeper's half (contract MINOR 1–2, NITs 1–8, NIT 9 in part) was not re-read by its
    reviewer.
  - **Runs:** `make check` 3,963 passed on `60f6058`; slow batch 1 (11 files) 241 passed on `60f6058`; on `de5bfc9`
    `make check` 3,964 passed, slow batch 2 (9 files) 153 passed; `timing_scan`: no new clock read. No timing judged.
  - Merged `36af30a`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** security MINOR 1, the window: closed by B20d for the paid join and the bid, top-ups with B20e (§3, the
    owner's D3); NIT 1, the running breaks (§3; dev: 0); NIT 2, no tool sets `excluded_until` (§4 No task yet);
    NIT 5, perf times the on path (§3's B20c row); contract NIT 9's rest with security NIT 3's, the off path's 503
    (done in B21h, `3e6b488`); ledger NIT 7, `tools/seed.py` and
    `seed_drop.py` keep the default (on), so `make seed-drop` checks limits while the dev API doesn't: intended
    (plan D5), no row
- [ ] **B20d** — reviews on `f3b0580`: ledger-money 0 BLOCKER, 0 MAJOR, 1 MINOR, 3 NIT; security-privacy 0, 1 MAJOR,
  2 MINOR, 2 NIT (each also re-reading B20c's `de5bfc9`, plan D7); concurrency-clock and contract-keeper not on the
  panel (plan §4: no lock, statement, transaction setting or clock change; no contract change).
  - **Fix:** `0dfbc24`: security MAJOR 1 with ledger MINOR 1 (the spend sites refuse; the structural tests per function
    by AST), MINOR 2–3, NIT 2; ledger NITs 2–4. Security-privacy re-read `0dfbc24`: all closed; NITs A–C new,
    left (unreachable or not by forgetting). Ledger-money didn't re-read its NITs' fixes (tests and docs only).
  - **Runs:** see B20d's report §3 (`make check` 4,011 passed on `0dfbc24`; `test_paid_play_guard.py` and the join, bid
    and start-up suites passed; mutants and planted paths caught; `timing_scan`: no new clock read). No timing judged.
  - Merged `de303dc`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** security NIT 1 / B (the guard's log line with the flag off on the locked fee or the spend site:
    unreachable today), NITs A and C (the AST test's blind spots by value; `_accept`'s re-check order); the top-up
    half (B20e, §3); the database backstop (§4 B20e, optional); the admin flag route's refusal (§4 No task yet)
- [ ] **B22b** — reviews on `03f39ff`: contract-keeper 0 BLOCKER, 0 MAJOR, 4 MINOR, 9 NIT; security-privacy 0, 0,
  2, 5; ledger-money 0, 0, 3, 6; concurrency-clock not on the panel (plan §7: no lock, no deadline, no clock read,
  no write; one REPEATABLE READ snapshot).
  - **Fix:** `92277f5`: contract MINOR 1–4, NITs 1–9; security MINOR-1 (the index into B22d's scope, a launch
    blocker; done in B22e's 0021, `ee72fc5`), MINOR-2, NITs 1–5; ledger MINOR 1–3, NITs 1–6 (NIT 4 and NIT 6 in part). No reviewer
    re-read the fixes.
  - **Runs:** see B22b's report §3 (`make check` 4,040 passed on `03f39ff`, 4,041 on `92277f5`, 1 skipped, 2
    xfailed; `test_my_drops_api.py` 19 then 20 passed, with the result and winner suites 99 on `92277f5`; the claims
    suites 118 and the other `/me` suites 79 on `03f39ff`; `tests/meta/test_b13_gate.py` 59; `timing_scan`: no new
    clock read). No timing judged.
  - Merged `6f05447`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:** ledger MINOR 3 written in the lifecycle and registrations READMEs and B12c's spec, not in
    `lifecycle/service.py` / `registrations/repo.py` (perf paths); ledger NIT 4's two inline gross formulas in
    `registrations/service.py` (done in B22g, `0e04f1b`); ledger NIT 6's `DropDetail.maxSpendSantim` minimum (a served shape, no
    row); contract MINOR 2's optional Python `Literal` (no row); security's note that the consent-free opt-out stays
    B22d scope 4 (no row; done in B22d part 1, `1cfb168`); plan D4, `GET /drops/{dropId}/me` answering zeros for
    a refunded registration (intended: `MyDropRow`'s description says why the two differ), no row
- [ ] **B21h** (part A) — reviews on `d478c02`: contract-keeper 0 BLOCKER, 0 MAJOR, 3 MINOR, 3 NIT; security-privacy
  0, 0, 2, 5; concurrency-clock 0, 0, 2, 5; ledger-money not on the panel (no money path: auth's verify and sign-up,
  tests and contract wording only; the top-up is part B, B21j).
  - **Fix:** `3e6b488`: contract MINOR 1–3, NITs 4–6 (NIT 6 in part: the Marks line removed); security MINOR 1–2,
    NITs 1–5; concurrency MINOR 1–2, NITs 1–3, NIT 4 in the 503 text only. No reviewer re-read the fixes.
  - **Runs:** see B21h's report §3 (`make check` 4,045 passed on `d478c02`, 4,046 on `3e6b488`, 1 skipped, 2
    xfailed; slow run 3 on `3e6b488`'s tree: `test_key_in_progress.py`, `test_idempotency.py` and the no-PII flow,
    45 passed; run 2 135 passed, 1 skipped; the auth contract and race files 19 passed; drift OK; `timing_scan`: no
    new clock read). No timing judged.
  - Merged `cda591f`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:** concurrency NIT 4's behaviour (a wrong verify try retried with the same key is counted again: the
    owner's, §4 No task yet); NIT 5, verify's clock read before its row lock (§4 No task yet); part B (§4 B21j)
- [ ] **B22d** (part 1) — reviews on `816f5f4`: contract-keeper 0 BLOCKER, 0 MAJOR, 6 MINOR, 7 NIT;
  security-privacy 0, 0, 1, 4; ledger-money and concurrency-clock not on the panel (plan §7: no money; no lock,
  lock order or deadline change, `/me` stays one REPEATABLE READ snapshot).
  - **Fix:** `02ad991`: contract MINOR 1–6 (Retires and deploy order; `verification`'s words; `pendingClaim`
    waiting-on-you first; the route's own 403; not breaking; the full order) and NITs; security MINOR-1 (the
    opt-out's rate-limit test), NITs 1–3. No reviewer re-read the fixes.
  - **Runs:** see B22d's report §3 (`make check` 4,078 passed on `816f5f4`, 4,080 on `02ad991`, 1 skipped, 2
    xfailed; the new and changed slow files 54 cases on `816f5f4` (53 on the first run, the rename's 10-day fake
    fixed to a `timedelta`), 58 and 7 after the fixes; the reached suites 189 and 202 passed; bandit clean;
    `timing_scan`: no new clock read; `make gate DRY=1`: 140 of 171 slow files, "perf: no perf path changed").
    No timing judged.
  - Merged `1cfb168`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:** security NIT-4 (pre-existing: a suspended account's opted-in mask, §4 No task yet);
    `pendingClaim`'s scan of `awards` by winner (weighed in B22e, not built: §4 No task yet, revisit at about 10,000 awards)
- [ ] **B27c** — review on `ce9bb23`: security-privacy 0 BLOCKER, 1 MAJOR, 2 MINOR, 6 NIT; ledger-money,
  concurrency-clock and contract-keeper not on the panel (no money, lock, clock or contract: `tools/`, unit tests,
  docs).
  - **Fix:** `1f6c738`: MAJOR 1 (the CA's EKU `serverAuth`, `is_our_ca` requires it), MINOR 2 (`urlsplit` inside
    the `try`), MINOR 3 (the no-leak test reaches the read bytes), NITs 5–8. No reviewer re-read the fixes.
  - **Runs:** see B27c's report §3 (`make check` 4,148 passed on `1f6c738`, green on `ce9bb23`, 1 skipped, 2 xfailed;
    the task's five test files 137 passed; bandit clean; `timing_scan`: no new clock read; `make gate DRY=1`: 2 of
    171 slow files, "perf: no perf path changed"). MAJOR 1's test fails with the EKU removed (mutation).
  - Merged `d121b8d`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:** NIT 4 (`*.localhost`) and NIT 9 (pre-existing `UVICORN_HOST`), both §4 No task yet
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
  - Merged `a9e0d75`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:** security NIT-2's optional structural test (§4 No task yet; B23c left it)
- [ ] **B26b** — reviews on `be23bd0`: concurrency-clock 0 BLOCKER, 0 MAJOR, 0 MINOR, 3 NIT; contract-keeper 0, 0,
  5 MINOR, 3 NIT; ledger-money and security-privacy not on the panel (no money, auth or personal data path).
  - **Fix:** `3b533a9` (concurrency NIT 1: `row.phases` parsed once in `_view` / `live_view`; NIT 2: `kind_at`
    refuses a negative index) and `1530203` (contract MINOR 1: deploy the API and the gateways first or together,
    and treat a missing `kind` as null; MINOR 2: admin create's 201 carries `kind`, an old replay doesn't; MINOR 3:
    a null `kind` is a neutral phase, never an index-based name; MINOR 4: `tests/unit/test_admin_create_phases.py`,
    `AdminPhase`'s 422 for `kind`; MINOR 5: B26c's plan question on publishing a DRAFT stored without kinds; NITs
    1–3: B26c's spec and B26b's wording). No reviewer re-read the fixes.
  - **Runs:** see B26b's report §3 (`make check` 4,191 passed on `284d6f1`, 4,193 on `1530203`, 1 skipped, 2
    xfailed; the five new and changed slow files 138 passed on `284d6f1`, not re-run after the fixes; schedule
    unit + property 129 passed at 500 examples, `app/core/schedule.py` 100 %; `tests/unit/core/test_schedule.py`
    and `tests/unit/live` passed after the fixes, the fast contract tests, drift and marks too; contract-keeper's
    slow contract files b05, b07, b08, b09, b19a 27 passed on `be23bd0`; bandit clean; `timing_scan` exit 0;
    `make gate DRY=1` on `9425aa0`: 114 of 172 slow files, 19 perf tests). On battery; no timing judged.
  - Merged `b85a3b8`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** concurrency NIT 3, the duplicate `PhaseKind` in `app/shared/config.py` (done in B26c, `26c1eed`)
- [ ] **B22e** — reviews on `9ed18eb`: security-privacy 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT; contract-keeper 0,
  0, 4, 4; concurrency-clock 0, 0, 2, 5; ledger-money not on the panel (plan P1: no money read or moved;
  `AckTrue` and `gross_spend` split off as B22g, merged `0e04f1b`).
  - **Fix:** `2c7b88a`: security MINOR-1 (sign-up's `smsReminders` text = `Preferences`'; the CHANGELOG's copy
    ask), MINOR-2 (NO_WINNER in the text, the CHANGELOG and the plan), NITs 1, 2, 4; contract MINOR 1–4
    (NO_WINNER and new-drop alerts; "since 0.11.0 (B10)"; sign-up's text; Sync and Deploy order), NITs 5–8;
    concurrency MINOR-1 (how to recover a downgrade that failed after dropping the index), MINOR-2 (the join's
    write cost corrected: a free join 1 entry, a paid join 2, a leave none), NITs 1–4 (a re-run keeps a valid
    index, tested by its oid; the SOON refusal both ways; wording; watching the build). No reviewer re-read the
    fixes.
  - **Runs:** see B22e's report §3 (`make check` 4,203 passed on `4814046` and on `2c7b88a`, 1 skipped, 2
    xfailed; `test_b22e_migration.py` 5, then 6 after the fixes (the SOON case's set-up fixed in the test); the
    new and changed slow files 5 + 95; the suites the new default reaches 92 passed and 3 failed (tests assuming
    SMS off; updated, then 62 passed), 142 more; the kept-rows migration suites 90 after the fixes; mypy 638
    files clean; bandit clean; `make golden` no diff; drift OK; `timing_scan`: no new clock read; the
    launch-size EXPLAIN (`docs/tasks/B22e/explain.md`); `make gate DRY=1` on `9ed18eb`: 169 of 174 slow files,
    19 perf tests). On battery; no timing judged.
  - Merged `ee72fc5`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** security MINOR-3 (an FYI to the owner: `smsReminders`' wider scope, §4 No task yet, before the
    telebirr login), NIT-3 (no heavy-run guard on the EXPLAIN script), NIT-5 (old replays without the field:
    accepted, as in B26b); concurrency NIT-5 (`notification_contacts` fills `home_checklist_hidden` without
    reading it: kept), the optional index invariant (§4 B12c), the paid-join timing (MINOR-2's gap, §4 No task
    yet)

- [ ] **B16b** — review on `968ba13` (addendum on `ce62541`: none new): security-privacy 0 BLOCKER, 1 MAJOR, 4
  MINOR, 8 NIT; ledger-money, concurrency-clock and contract-keeper not on the panel (plan §7: no cost or balance
  read, no lock or deadline, no contract change).
  - **Fix:** `b869d68` (M1 in part: a Sentry alert per spent spell and the residual recorded; m1: only explicit
    refusal words refuse, and the worker FAILs a maybe-sent SMS notice, `MAYBE_SENT`; m2: a surely-unsent send
    given back, `RateLimiter.release`, and the 503's `Retry-After` from the window; m3: the base URL exactly
    `https://api.afromessage.com` when deployed; m4: https but to a local mock; NITs 1, 2, 3, 6, 7). No reviewer
    re-read the fixes. Before the review's result: `2d0de52` (the token one ASCII word), `58e1ce7` (`Settings`
    hides its input in errors: a settings error printed its input dict, database URL passwords and
    `AUTH_HASH_SECRET` included, a pre-existing leak found here; nothing owed), `ce62541` (the owner's
    `AFROMESSAGE_SENDER=AfroMessage` goes as no sender outside production and is refused in production).
  - **Runs:** see B16b's report §3 (`make check` 4,320 passed on `b869d68`, 1 skipped, 2 xfailed; the new and
    changed fast files passed; the changed slow files `test_sms_budget_redis.py`, `test_notifications.py`,
    `test_otp_api.py` 84 passed; `timing_scan`: nothing unlisted; bandit clean; contract drift OK; `make gate
    DRY=1` on `b869d68`: 145 of 173 slow files, 2,313 of 2,813 slow tests, perf `app/shared/ratelimit.py`, 6
    tests). On AC power.
  - Merged `1d7fe15`; `make gate` and `make perf AB=main` owed (§3). M1's per-source share left for the owner (§3).
  - **Left:** M1's share per source network (§3, the owner's); NIT 4, one window for every notice (§4 No task
    yet); NIT 5, the status limit per process (B16f's spec); NIT 8, Sentry's trace headers to third parties (§4 No
    task yet)
- [ ] **B22g** — reviews on `97e854c`: contract-keeper 0 BLOCKER, 0 MAJOR, 2 MINOR, 4 NIT; security-privacy 0, 0,
  0, 8; ledger-money 0, 0, 1, 2; concurrency-clock not on the panel (plan §8: no lock, lock order or clock change).
  - **Fix:** `03eca94`: contract MINOR 1 (CHANGELOG 0.2.0, not 0.1.3), MINOR 2 (the schema test reads
    `contracts/openapi.yaml`), NITs 5, 6; ledger MINOR (`bids/you.py` `bidder_you` uses `gross_spend`, in the bid
    transaction: a deviation from the spec), NITs 1, 2. `e9651f0`: security NITs 1–6 (the guard: any bool or int
    `Literal`, nested, app models only; the field named in the error; consent's and the read body's same key; no
    account after sign-up's 422). No reviewer re-read the fixes.
  - **Runs:** see B22g's report §3 and §3a (`make check` 4,371 passed on `97e854c`, 1 skipped, 2 xfailed; mypy
    on the 12 changed files clean; the slow suites 326 passed on `97e854c`; `test_ack_true.py` 49 + 8; `make
    openapi` drift OK; the reviewers' runs: contract-keeper 38 integration, ledger-money `make invariants` OK and
    44 integration, the bid, join, inbox and sign-up concurrency suites 38 passed, 2 failed (the join timing
    tests, on battery at load 27–35, §3); the final `make check` 4,379 passed and the changed slow tests 216
    passed on `e9651f0`, §3a; `make gate DRY=1`
    on `e9651f0` plus the report, 17 paths: 152 of 175 slow files, 2,539 of 2,844 slow tests, 19 perf tests). On
    battery; no timing judged.
  - Merged `0e04f1b`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** contract NIT 3 = security NIT 8 (`/me/consent`'s 422 text, §4 No task yet); contract NIT 4 (the
    422's `errors[].type` text for `isAdult`: a free string, not breaking, no row); security NIT 7
    (`ProofIn.id_checked`, done in B23c, `fce2cd9`); the info note (sign-up's and consent's schema 422s come before the rate
    limit: pre-existing, they write nothing, no row)
- [ ] **B23c** — reviews on `f89fdc3` (security-privacy, contract-keeper) and `e14e21f` (concurrency-clock):
  security-privacy 0 BLOCKER, 0 MAJOR, 6 MINOR, 4 NIT; contract-keeper 0, 0, 3 MINOR, 5 NIT; concurrency-clock 0, 0,
  1 MINOR, 3 NIT; ledger-money not on the panel (no santim moves).
  - **Fix:** `f89fdc3` (the plain path; `same_photo` compares the object), `7415977` (security M1: never any
    recorded proof, under the locks; M2: the allow-list path, decoded until stable; M4: every replay reads the
    consent now; NITs: the CHANGELOG's guard wording, `drop_readonly` off `delivery` / `proof`; contract MINORs 1,
    2, NITs 4–8; concurrency MINOR 1, the deploy note: outside a closing window, retry on 55P03; NITs 2, 3),
    `516b979` (line length), `02c7c4e` (contract MINOR 3: `ProofIn.id_checked` is `AckTrue`, after main merged in
    at `a360800`). No reviewer re-read the fixes.
  - **Runs:** see B23c's report §3 (on `ab31815`: the new slow files 23 passed; the affected slow set 708 passed,
    1 failed, 1 skipped, 1 xfailed, the failure `test_changelog_lists_every_mark` fixed in `7415977`; on `02c7c4e`:
    `make check` 4,461 passed, 1 skipped, 1 xfailed, and the post-fix slow re-run, see the report §3;
    `tools.contract_drift` OK, bandit and ruff clean; `make gate DRY=1` on `02c7c4e` plus the report, 39 changed
    paths: 158 of 178 slow files, 2,600 of 2,870 slow tests, 19 perf tests). On battery; no timing judged.
  - Merged `fce2cd9`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** security M3 (a SUSPENDED or CLOSED winner can't withdraw), M5 (no takedown), M6 (the source store,
    fetch hardening, a content check) and two NITs (`deliveryStatus` tells a poller the handover time; `show: false`
    shares the `claims` bucket): all in B23f's spec (§4 B23f); concurrency NIT 4, a race test, correct by
    construction (§4 B23f, optional)
- [ ] **B23b** — reviews on `0784a71` (security-privacy, the working tree as it changed), `7e85670` (contract-keeper)
  and `7fcc336` (ledger-money): security-privacy 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT; contract-keeper 0, 0, 1 MINOR,
  5 NIT; ledger-money 0, 0, 2 MINOR, 5 NIT; concurrency-clock not on the panel (no lock, no clock: one read in
  `GET /me`'s read-only snapshot, the bid transaction untouched).
  - **Fix:** `7e85670` (security MINOR 1: `test_my_drop_state`'s exact bodies carry `bids: []`), `99f0e6b`
    (security NITs 1–3; contract NIT 6), `7fcc336` (contract MINOR 1: 017's front matter; NITs 2–5), `06cd26a`
    (money MINOR 1: each receipt tied to its `BID_DEBIT` and `DROP_CANCEL_REFUND`, the entry fee both ways,
    `check_all`; MINOR 2: the CHANGELOG's report-a-problem line, D1's reasoning; NITs 1–5). No reviewer re-read
    the fixes.
  - **Runs:** on `06cd26a`: `make check` 4,467 passed, 1 skipped, 1 xfailed; the three new files 13 passed; `make
    openapi` drift OK, `tools.contract_marks` exit 0. `test_drops_api.py` 56 passed on `7e85670` (its 404 test
    with `/me` on `99f0e6b`); `test_b05_responses_match_contract.py` 4 passed on `0784a71`. `make gate DRY=1` on
    `06cd26a`: 13 changed paths, 78 of 180 slow files, 1,108 of 2,878 slow tests, 19 perf tests. On battery; no
    timing judged.
  - Merged `daffd9f`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** security NIT 4 (no per-user rate limit on `GET /drops/{id}/me`, pre-existing: §4 B12b); money NIT 4's
    later half (how a receipt shows a dispute refund once one is booked: §4 No task yet); D1's B (a cancelled
    drop's receipts: §4 No task yet, if drop-frontend asks)
- [ ] **B25** — reviews on `d65ef26` (ledger-money, security-privacy, contract-keeper) and `97820ad`
  (concurrency-clock): ledger-money 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT; security-privacy 0, 0, 3 MINOR, 4 NIT;
  contract-keeper 0, 1 MAJOR, 5 MINOR, 7 NIT; concurrency-clock 0, 0, 4 MINOR, 5 NIT (three of its findings already
  fixed by `97820ad`).
  - **Fix:** `97820ad` (ledger MINOR 1: invariant `moved_drop_gated`; MINOR 2: a moved drop's start under
    `minRegistrations` (no gate, no refund); NITs 1, 5. security MINOR 1–3: a stale reminder or postpone SMS
    skipped at send, a new-drop alert shows the current start, 0023's functions hardened; NITs 1–3. contract MAJOR 1:
    the deploy order; MINOR 2–6; NITs 7–12), `72d6a18` (concurrency MINOR 1: `fill_reminder_start()`; MINOR 3: the
    30-minute rule at the approval; NITs 1–3, 5), `51ab523` (CHANGELOG: the rollback after the first postpone,
    MINOR 1's note). No reviewer re-read the fixes.
  - **Runs:** `make check` on `72d6a18` 4,488 passed, 1 skipped (ruff, mypy, import-linter clean); the new and
    changed slow files after every fix: 45 in one run on `72d6a18`, `test_invariants.py` 51,
    `test_key_in_progress.py -k postpone` 2; after the first fixes (`97820ad`) 274 passed; the existing slow files
    B25 reaches 445 passed, 1 failed (pre-existing, B26b's); `make openapi` drift OK. The two pre-existing reds
    (B23c's 0022 in `test_db_roles.py`, B26b's `kind` in `test_create_reset_minimum_is_10_s`) are fixed on the
    branch, test only (`2fce433`): the two files 171 passed. `make gate DRY=1`:
    47 changed paths, 174 of 182 slow files, 2,865 of 2,903 slow tests, 19 perf tests. AC power, load 9–11 (other
    work running): no timing judged.
  - Merged `c9de52b`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** ledger MINOR 3 (race test, approval vs the gate: moot, no gate since B25a, its plan D10), NIT 2 (§4 No task yet, the
    `smsReminders` row), NIT 3 (§4 No task yet), NIT 4 (§4 B25c); security NIT 4 (a DB link from
    `drops.start_at` to the approval: plan D10, as the reviewer said; no row); contract NIT 13 (done in B25a);
    concurrency MINOR 2 and 4 (§4 B12c), NIT 4 (§3)
- [ ] **B28** — reviews on `5651442` (security-privacy) and `1ab6d58` (concurrency-clock, the supervisor and
  start-up only): security-privacy 0 BLOCKER, 2 MAJOR, 5 MINOR, 4 NIT; concurrency-clock 0, 1 MAJOR, 4 MINOR,
  3 NIT. Fix `92b1673`, re-read by both: security 0/0/0, 5 NIT; concurrency 1 new MINOR (a broken arq restarts
  forever), 2 NIT; all fixed in `933cb94`, not re-read. Declined: tini, Shell-orphan reaping, pinning
  maxShutdownDelaySeconds (pinned later, in B30), `sync: false` for LIVE_WS_URL and the support numbers. Runs: `make check` 4,583
  passed on `933cb94`; the task's files 437 passed on `92b1673` and 62 again on `933cb94`; the Docker rehearsal
  (report §3). Merged `40fe5cd`; `make gate` owed (§3). No BLOCKER or MAJOR open.
- [ ] **B29** — reviews on `0184022` (security-privacy 0 BLOCKER, 0 MAJOR, 3 MINOR, 6 NIT) and `be0b967`
  (contract-keeper 0, 0, 3 MINOR, 4 NIT). Fixes `be0b967`, `6b05d3f` (every MINOR and the NITs not listed as left
  below), not re-read. Runs: `make check` 4,677 passed on `6b05d3f`; the task's files 141
  passed (unit 78, integration 25, contract 31). Merged `cbdc5a9`; `make gate` owed (§3), no perf path. No
  BLOCKER or MAJOR open. Left: security NITs 4, 7, 9; contract NIT 3 (§4 No task yet)
- [ ] **B25a** — reviews on `af3bdd6`, read-only (the machine was loaded; no reviewer ran tests): ledger-money 0
  BLOCKER, 0 MAJOR, 2 MINOR, 5 NIT; concurrency-clock 0, 0, 1 MINOR, 4 NIT; contract-keeper 0, 0, 2 MINOR, 6 NIT;
  security-privacy not run. Fixes `333c339` (ledger MINOR 1: the `postponed_without_gate` invariant; MINOR 2 and
  concurrency MINOR 1 and contract MINOR 1: the deploy/rollback note in render-staging.md and the CHANGELOG; contract
  MINOR 2; ledger NITs 1–2, concurrency NITs 2–5 except `count_active`, contract NITs 3–6 and 8), not re-read. Runs:
  `make check` 4,675 passed on `333c339`. Slow files, by file: on `af3bdd6`, 211 passed, then 280 passed and 2 failed
  (the 2 `test_daily_root` reds were already on main; fixed, 12 passed); after the review fixes, 113 passed and 1
  failed (already on main; fixed, the file 14 passed); on `333c339`, 188 passed. Merged `444bb93`; `make gate` and
  `make perf AB=main` owed (§3). No BLOCKER or MAJOR open. Left: ledger NIT 3 (kept: its docstring says it is the O6
  regression), NIT 4 (§4 B12c), NIT 5 (§4 B25d); concurrency NIT 3's `count_active` (§4 B21j), NIT 4's real-engine leg
  (§4 B12c); contract NIT 7 (§4 No task yet).
- [ ] **B30** — reviews on `25d512e`, read-only (the machine was running slow tests; neither reviewer ran tests):
  concurrency-clock 0 BLOCKER, 1 MAJOR, 5 MINOR, 3 NIT; security-privacy 0, 0, 1 MINOR, 3 NIT. Fixes `ecc97a1` and
  `e320910`. `ecc97a1`: concurrency MAJOR 1 with security MINOR 1 (asyncpg `command_timeout` 5 s on the gateway's
  engine, the probe on a session permit, the overclaim corrected in ADR-014 and `source.py`); MINOR 3
  (`storm_served`); MINOR 4 (`aclose` waits for abandoned reads); MINOR 5 (the lines rate-limited); MINOR 6 (margins);
  NITs 7–9; security NIT 4 (the runbook's Blueprint sync between drops). `e320910`: the new guards' timing entries,
  B13a. Runs: `make check` 4,701 passed, 1 skipped on `5666ecc`; the gateway's slow files by file, 120 passed on
  `5666ecc`; final on `e320910`: `make check` 4,705 passed, 1 skipped, the slow files by file (13) 128 passed, mypy
  strict on every changed file clean; `test_gateway_stuck.py` 16 runs in a row. Re-read by concurrency-clock on 3 Dec
  2026 (`ecc97a1`, `e320910`, read-only): MAJOR 1 closed on asyncpg 0.32; its MINORs fixed in `05bf43f` (the
  `asyncpg>=0.32` floor; the probe checks the session path by evidence, not with a permit), NITs a, c, d fixed, NIT b
  declined (a client timeout 1 s above the server's would push a full staging pool's drain past Render's restart); on
  `05bf43f`: `make check` 4,706 passed, 1 skipped, the slow files by file (13) 128 passed. Merged `de36489`; `make
  gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open. Left: concurrency MINOR 2, partly fixed (about 8
  s per dead idle connection; draining the pool at the first dead one: §4 No task yet); MINOR 4's residual (dead idle
  connections close one by one, 5 s each, at shutdown, so a stuck gateway's restart may meet Render's 30 s SIGKILL;
  harmless, recorded; the same drain shortens it); security NIT 2 (`/readyz` and `/livez` are public on Render
  staging, nginx denies them in production: no change); NIT 3 (the probe against a storm on 0.1 CPU: not exercised
  on staging by B30a; its load half is §3's K row).
- [ ] **B31** — reviews on `c636456` (`7f655fd` before the rebase), read-only (they ran alongside the slow files; no reviewer ran tests):
  security-privacy 0 BLOCKER, 0 MAJOR, 2 MINOR, 5 NIT (no protection weakened: a body that shows a mask or a photo
  is never shared, so nothing went to the owner); contract-keeper 0, 0, 4 MINOR, 7 NIT; concurrency-clock 0,
  1 MAJOR, 4 MINOR, 7 NIT. Fixes in `425540d` (`9ae22b0` before the rebase); re-read by concurrency-clock on 3 Dec 2026: MAJOR 1 closed; its
  three MINORs (a takeover stampede, a late store evicting a fresher entry, a bound not capped at N) and its NIT
  (the key not normalised) fixed in `d47cabe`, not re-read again. Concurrency MAJOR 1: a stuck leader held every
  anonymous read of its key. Now waiters wait at most `lead_bound_s` (5 s), and the next request takes over a read
  older than that; plan §8 is corrected. Also fixed: concurrency MINORs 1–4, NITs 2, 3, 5, 6 and NIT 1 in part;
  security MINOR 1 (the answer is held until whole, stored and the waiters released before it is sent), MINOR 2
  (a contract test walks the five reads' 200 schemas for personal fields, and the cache never keeps a body that
  shows one), NITs 1–5; contract MINORs 1–4, NITs 1–4, 6, 7. Runs: `make check` 4,824 passed, 1 skipped on
  `c636456`. By hand: mypy (677 files), contract drift and bandit, all clean. Slow files by file on `c636456`:
  `test_b31_shared_reads.py` 4 passed, 10 more files 119 passed. On `425540d` (the review fixes): `make check`
  4,853 passed; 12 slow files 124 passed. Rebased onto main `d460120` (B30): `make check` 4,884 passed, contract
  drift OK, `test_b31_shared_reads.py` + `test_drops_api::test_cache_headers` 5 passed. On `d47cabe` (the re-read
  fixes): `make check` 4,896 passed; 4 slow files 81 passed. Merged `589980a`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open. Left:
  concurrency NIT 1's rest (`_route_path`/`shared_read` computed twice, the `_HEALTH` regex: §4 No task yet, after
  the perf); NIT 4 (HEAD isn't served from the cache, plan D8); contract NIT 5 (FastAPI's GET routes answer HEAD
  with 405, so AC1's "or HEAD" is moot; harmless); concurrency NIT 7 (the cache helps only reads sent without a
  token) told to drop-frontend (§2)
- [ ] **B25d** — reviews on `af0e56c`, read-only (slow tests were running; neither reviewer ran tests): ledger-money
  0 BLOCKER, 1 MAJOR, 2 MINOR, 6 NIT; concurrency-clock 0, 0, 2 MINOR, 6 NIT. Fixes not re-read: `e47c4e7` (ledger
  MAJOR 1: `test_join_api`'s POSTPONED case, red since D3, now through `legacy_gate_postpone`; MINOR 1: the READMEs
  name the two guarded refund types; MINOR 2: the runbook's pre-check of old POSTPONED drops; NITs 1–5) and `0bb1dea`
  (concurrency MINOR 1: the runbook's five 0024 steps, since an old worker can't start an under-minimum drop and a
  failed worker deploy needs B25a's SQL; MINOR 2 is ledger MAJOR 1; NITs 1–4 and 6: the downgrade refuses only while
  a drop runs, tested; `PRE_DEPLOY_CHECK`, tested). Runs: `make check` 4,896 passed, 1 skipped on `c6f21c4` and
  again on `0bb1dea`; by hand on `af0e56c`: mypy (682 files), bandit, contract drift, `make golden`, all clean; slow
  files by file: 253 + 188 + 339 passed on `c6f21c4`, 37 on `af0e56c`, 112 on `e47c4e7` (`test_join_api.py`
  included); on `0bb1dea`: `test_b25d_migration.py` + `test_migrations.py` 39, `test_join_api.py` +
  `test_render_predeploy.py` 40, and the old-gate helper's users with `test_engine_lifecycle`, `test_wallet`,
  `test_flags_in_db` 274, all passed. Merged `7d19822`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or
  MAJOR open. Left: ledger NIT 6 (§4 B12c) and MINOR 1's sibling `DISPUTE_REFUND` (§4 No task yet); concurrency
  NIT 5 (information only) and the optional stall test (§4 B12c)
- [ ] **B26c** — reviews on `ad69327`, read-only: contract-keeper 0 BLOCKER, 0 MAJOR, 3 MINOR and NITs;
  concurrency-clock (light; it ran the core unit and property files, 150 passed) 0, 0, 2 MINOR, 2 NIT; ledger-money
  and security-privacy not on the panel (no money, auth or personal-data path). Fix `e44cb02`, every finding, not
  re-read: concurrency MINOR 1 (the every-drop-ends property draws old resets up to 3 h), MINOR 2 (an old DRAFT with
  a reset over an hour refused at publish, `guardrail.reset_too_long`, tested and documented), NIT 1 (a kinds/phases
  count mismatch is a 422 `guardrail.kinds_length`, not a 500), NIT 2 (`PhaseKind` at the repo); contract MINOR 1
  (publish's order starts with the ladder), MINOR 2 (`guardrail.kind_unknown` named), MINOR 3 (CHANGELOG's "Sync
  0.13.36"), NITs (the command's 422, `phases_length`'s `loc`, `maxDurationS` required in the generated schema,
  replays across the deploy, `contracts/README.md`'s patch exception, stale test texts). Runs: `make check` 4,912
  passed, 1 skipped on `ad69327`, 4,913 on `e44cb02`; `make golden` clean; contract drift OK on both; slow by file on
  `ad69327`: admin drops 80, drops 57, admin postpone 19, my drops 20, bids 56, B05 contract 4, render predeploy 10,
  admin lifecycle 37, admin auth 26, join 30, B31 shared reads 4, share page 23; on `e44cb02`: admin drops 81 (the
  long-reset publish case), drops 57, B05 contract 4; all passed. Merged `26c1eed`; `make gate` owed (§3), no perf
  path. No BLOCKER or MAJOR open; nothing left
- [ ] **B12c** — reviews on `4773fd6`, read-only (no test runs): ledger-money 0 BLOCKER, 0 MAJOR, 1 MINOR, 5 NIT;
  concurrency-clock (light) 0, 2 MAJOR, 0 MINOR, 6 NIT; contract-keeper and security-privacy not on the panel (no
  contract, no personal data). Fix `5994f5a`, not re-read: ledger MINOR 1 (the old gate's refunds bounded by its own
  transaction, `funding_checked_at` to its ENGINE `drop.postponed` audit row + 1 ms, not one minute), NITs 1–5;
  concurrency MAJOR 1 (`test_b15_clock_step.py`'s forged-bid test expects `deadline_not_last_bid` too), MAJOR 2
  (`test_bid_wallet_wait.py`'s `_due_now` moves the last bid's `deadline_after` with the drop's deadline; two perf
  tests, not run: §3), NITs 2–5. Runs: `make check` 4,922 passed, 1 skipped on `4773fd6`; slow by file: invariants 67
  and B11 12 (first pass), 20 integration/meta files on `4773fd6` (616 passed, B15 clock step with MAJOR 1's fix);
  on `5994f5a` 14 files green (invariants 69, B11 12, join 30, admin postpone 19, admin lifecycle 37, B25d 30, and
  8 concurrency files), `test_join_live_races` 2 failed (pre-existing since B20c: §4 No task yet) and `test_bid_soak`
  1 failed (503s under load 12–19, before its `check_all`; §3) (report §3). Merged `dc489ad`; `make gate` owed (§3),
  no perf path. No BLOCKER or MAJOR open. Left: concurrency NIT 1 (done in B12d, `9a8326f`), NIT 6 (pre-B21b rows written during a
  clock step back could be flagged; staging has none: no row); ledger FYI, the dispute's key namespace and limit room
  (§4 No task yet)
- [ ] **B12d** — review on `c4cf77e`, read-only (no test runs: B16g's batch, battery): concurrency-clock 0 BLOCKER,
  0 MAJOR, 1 MINOR, 6 NIT. ledger-money, contract-keeper and security-privacy were not on the panel (no money check
  taken, D6; no contract; violations carry ids only). Fix `fc56ba8`, not re-read:
  MINOR 1 (D1's fallback failed open; now, outside dev and test (`deployment.env` / `_STAND_IN_ENVS`), a drop with
  bids and no ENGINE `drop.started` row is flagged instead of seeded from bid 1);
  NIT 1 (the paused total is the largest placed one, whatever the order); NIT 2 (plan §6's old rows);
  NIT 3 (a second start row, or one whose `startedAt` isn't `drops.started_at`, flags the drop);
  NIT 4 (`TypeError` / `OverflowError` caught); NIT 5 (`Resume.paused_total_ms` required);
  NIT 6 (`_deadlines` uses the tail's `accepted_at`).
  Runs: `make check` 4,957 passed, 1 failed on `20f17a9` (B13a's scan read a `deadline=` keyword; renamed in
  `c4cf77e`). Slow by file on `c4cf77e`: 27 files, 25 green (556 passed); `test_join_live_races` 11 passed,
  2 failed (pre-existing since B20c: §4 No task yet); `test_bid_soak` 1 failed (503s under load 8.6 on battery,
  before its `check_all`; §3). On `fc56ba8`: fast 90 passed, `make invariants` on the dev database OK,
  the 12 slow files the fixes reach green (266 passed), `make check` 4,962 passed, 1 skipped (report §3).
  Merged `9a8326f`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open. Left: nothing from the review;
  the start-row invariant (report §6 item 1) goes to §4 B12i
- [ ] **B16g** — reviews: contract-keeper on `db8c390` (the head when launched; the contract text from `2532e12`)
  0 BLOCKER, 1 MAJOR, 4 MINOR, 7 NIT; security-privacy (required: a loosened protection) on `81e8842..6a774d4`
  0, 0, 2 MINOR, 6 NIT (its model of the rule: 240,000 random sequences, 0 violations); concurrency-clock on
  `6a774d4` with security's fixes uncommitted (its NIT 4) 0, 0, 2 MINOR, 6 NIT; ledger-money not on the panel (no
  money path). Fixes: `6a774d4` (contract MAJOR 1: refresh's 500 note is a lost answer; MINORs 2–5: doc comments in
  the sync line, "usually replaced" and the late-retry case, the window promised at 30 s, the single-flight lock
  held across the retry and a 429/503 on it not a second loss; NITs 6–11), inside security-privacy's range (it
  upheld the contract after it), not re-read by contract-keeper; `e7420e1` (security MINOR 1: the whole cost in
  ADR-018 "As built · B16g" and plan §9; MINOR 2: the SQL pin test; NITs 1, 2, 5), in concurrency-clock's tree, not
  re-read by security-privacy; `4862e8a` (concurrency MINOR 1: the race test forced in both orders and a forced
  two-retries test; MINOR 2: `_window_open` asserted, plan §7 amended; NIT 1 with security NIT 4: a clock stepped
  back behind the rotation is reuse; NITs 2, 3, 6), not re-read. Runs (on battery, load 3.7–9; Testcontainers
  only): `make check` on `292c2be` 4,946 passed, 1 skipped, 1 failed (the B13 meta, fixed by listing the three unit
  tests), on `4862e8a` 4,949 passed, 1 skipped; static steps on `3f2e6af` clean (pip-audit not run: network); slow
  by file: 10 auth files on `292c2be` (150 passed), the 5 the fixes reach on `4862e8a` (72 passed) (report §3).
  Merged `7f66344`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open. Left (§4 No task yet): security
  NITs 3 and 6, concurrency NIT 5's logout and revoke legs and NIT 6's old probe, contract NIT 12
- [ ] **B31a** — reviews, read-only (no runs, by request): contract-keeper on `e2249b8` 0 BLOCKER, 0 MAJOR,
  5 MINOR, 9 NIT; concurrency-clock (required: the race, the subscription, across processes) on `fe35ab6` 0, 0,
  4 MINOR, 9 NIT; security-privacy and ledger-money not on the panel (`{type, dropId}` payloads, no money path).
  Fixes: `fe35ab6` (contract MINORs 1–5: the earlier list no longer names a postponed `startAt`; a prize's end and
  a winner's handle are named among what stays N; "about a second after"; CHANGELOG's frontend line gives the
  outage bound and both staging redeploys. NITs 1–8, including `RELAY_IDLE_MS` capped at 500), not re-read by
  contract-keeper. `a7c510b` (concurrency MINORs 1–4: `_store`'s stale rule documented as defensive and tested
  directly; the pre-start ask asserts `drops`; tests for a stale takeover and a waiter's own stale read; the
  never-joins test can't hang. NITs 1, 2 (the waiters of a stale read re-gather: one read, not one each), 3 (the
  `drops` row before the socket event in all six changes) and 6), not re-read by concurrency-clock. Runs
  (Testcontainers only, AC power): `make check` on `e2249b8` 5,007 passed, 1 skipped; on `a7c510b` 5,014 passed,
  1 skipped; `make openapi` drift OK on both. Slow by file: 10 files on `e2249b8` (259 passed, load 15–16), the
  same plus the 5 that the moved close/cancel rows reach on `a7c510b` (279 passed, load 18).
  `tools/timing_scan.py`: nothing unlisted (report §3). Merged `5810133`; `make gate` and `make perf AB=main`
  owed (§3). No BLOCKER or MAJOR open. Left: contract NIT 9 (request 025's front matter, drop-frontend's: §2's
  0.13.38 row); concurrency NIT 4 (§3's perf row decides), NITs 5, 7, 8 (§4 No task yet), NIT 9 (§4 B12b)
- [ ] **B33** — reviews on `ca44630` (with the uncommitted 0025 regex): security-privacy
  0 BLOCKER, 0 MAJOR, 2 MINOR, 3 NIT; ledger-money 0, 0, 0, 7 NIT; concurrency-clock 0, 0, 1 MINOR, 3 NIT;
  contract-keeper 0, 1 MAJOR, 3 MINOR, 6 NIT. Fixes `d720e01` (contract MAJOR 1, the deploy-order line; every MINOR
  but security MINOR 2; every NIT but contract NIT 5); contract-keeper re-read them on `d720e01`: every finding
  closed, one new NIT (the CHANGELOG headline named no tightening) fixed in the report commit. Runs: `make check`
  5,186 passed on `d720e01`; slow files by file 537 (535 passed; 2 `awarded_drop` TOO_LATE races failed at load
  12–15 on battery and passed alone at load 3.3); `make openapi` drift OK; `make golden` no diff. Merged `74a2903`;
  `make gate` and every perf test owed (§3). No BLOCKER or MAJOR open. Left: security MINOR 2 (§4 B12e); contract
  NIT 5 (README's header line, fixed by this board commit)
- [ ] **B28b** — reviews on `52d99d7` (security-privacy on `52d99d7` + `4d433f8`): contract-keeper 0 BLOCKER, 0 MAJOR,
  2 MINOR, 5 NIT; security-privacy 0, 0, 4 MINOR, 5 NIT. Fixes `4d433f8` and `0ea8f7a`, each re-read by its reviewer
  on `0ea8f7a` (contract-keeper: 1 BLOCKER, the Conventions pointer broke `test_convention_says_it`, and 2 NIT;
  security-privacy: m1 and m3 closed, 3 NIT). Not re-read: `91201e4` (that BLOCKER's fix, proven by
  `test_convention_says_it` green, and the five NITs). `make check` on `91201e4` 5,155 passed, 1 skipped; slow and
  neighbours by file 461 passed. Merged `a8c4471`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR
  open. Left: security-privacy m2 (§4 B12b); m4 decided by the owner (128 KiB admin cap, `45f6fee`, security re-read
  fine)
- [ ] **B34a** — reviews on `3adda31`, read-only and unloaded: contract-keeper 0 BLOCKER, 1 MAJOR, 4 MINOR, 8 NIT;
  security-privacy 0, 1 MAJOR, 3 MINOR, 3 NIT; concurrency-clock 0, 0, 6 MINOR, 6 NIT; ledger-money not on the panel
  (no money moves). Fixes `9c4800b`, each re-read by its reviewer on `9c4800b`: every finding closed; the re-reads
  added security NIT 1, a contract-keeper MINOR and NITs, concurrency NITs. Not re-read:
  `b5407b2` (contract-keeper's MINOR: the label rule says spacing and look-alike forms too, in the contract and the
  CHANGELOG, pinned in `test_b34a_contract.py`; "two" caps named; `timedelta(hours=2160)` in the boundary tests; a
  bind parameter; B34b's statement limit). `9478c44` (security NIT 1: the read's cap follows the cache's normalised
  query) re-read by B34b's security-privacy review on `540b011`: right. Runs: `make check` on `3adda31` 5,334 passed, 1 skipped; on `9c4800b`
  5,337 passed, 1 skipped; on `b5407b2` 5,337 passed, 1 skipped, and the task's slow files re-run on it; slow and
  neighbours by file 322 passed, meta 82, ingress rig 49; contract drift OK; `make golden` no diff. Merged
  `63d452f`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open. Left: concurrency MINOR 2's
  fair locks, security NIT 2, contract NIT 13's rest (§4 No task yet)
- [ ] **B34b** — reviews on `540b011`, read-only (only `make check` and the slow files by file ran alongside):
  contract-keeper 0 BLOCKER, 0 MAJOR, 3 MINOR, 7 NIT; concurrency-clock 0, 0, 1 MINOR, 4 NIT; security-privacy 0, 0,
  1 MINOR, 6 NIT; ledger-money not on the panel (no money moves). Fixes `5927ca5` (security m1: migration 0027, plan
  D12) and `91033fc`, each re-read by its reviewer on `91033fc`: every MINOR closed, and the re-reads added NITs. Not
  re-read: `712c93b` (the re-reads' NITs: the invariants README names 0027, the meta test checks the annotation
  object, a contract line). Runs: `make check` on `540b011` 5,361 passed, 1 skipped; on `91033fc` 5,361 passed,
  1 skipped; on `712c93b` 5,361 passed, 1 skipped; slow and neighbours by file on `91033fc` 417 passed (21 files:
  migrations, db roles, B34a's poll suites, the /me suites, rate limits, no-PII logs); ingress rig 59 on `540b011`
  (template unchanged since); `app/core/polls.py` 100 %; contract drift OK; `make golden` no diff; bandit clean.
  Merged `2c9ed5b`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER, MAJOR or MINOR open. Left: security
  NIT 3 (§4 B12b), security NITs 4 and 5, contract-keeper's `PollIdPath` NIT (§4 No task yet)
- [ ] **B36** — reviews on `f0ab1a1` (`c4d41fa` before the rebase onto main `bb6aafd`): contract-keeper 0 BLOCKER,
  0 MAJOR, 4 MINOR, 9 NIT; security-privacy 0, 0, 1 MINOR, 3 NIT; concurrency-clock 0, 0, 2 MINOR, 3 NIT;
  ledger-money not on the panel (no money moves). Fixes `0a6e1e0` (every MINOR; security N2, N3; concurrency NITs 1,
  3; contract NITs 1–4, 6, 7, 9), **not re-read by a reviewer**. Runs on battery (25 %, load 1.6–4.7: no timing
  claim): the task's related slow tests on `0a6e1e0` 754 passed (every B36 file; the contract response tests of B05,
  B19a, B29, B31, B33; the admin and drops API suites; migrations, db roles, invariants, B31's shared reads, join,
  share page, render predeploy); `make check` on `0a6e1e0` 5,427 passed, 1 skipped; mypy strict clean on the 22
  changed files; contract drift OK. Merged `90177a2`; `make gate`, `make perf AB=main` and the full
  `make verify` owed (§3). No BLOCKER or MAJOR open. Left: security N1, contract NITs 5 and 8 (§4 No task yet),
  concurrency NIT 2 (§3's B36 perf row)
- [ ] **B37** — reviews on `6f69a9a` (assumed: the report names no commit; the last one before the fixes):
  contract-keeper 0 BLOCKER, 1 MAJOR, 2 MINOR, 3 NIT; security-privacy 0, 0, 2 MINOR, 4 NIT; ledger-money 0, 0, 0,
  4 NIT; concurrency-clock not on the panel (no lock, deadline or database clock). Fixes `5d2ec8b` (money NITs 1–3:
  `require_int` on the sums), `b051cc9` (security MINOR 1: the stats count in a savepoint, a timed-out count keeps
  the page and nothing recounts for 10 s; NIT 3) and `953128f` (contract MAJOR 1: a timed-out count gives nulls,
  never an old copy; MINORs 1–2: the CHANGELOG sync note, `oneOf` chips; every NIT; security NITs 1, 2, 4), **not
  re-read by a reviewer**. Runs on battery (load ~5–6: no timing claim): `test_b23a_winners_api.py` 32 passed on
  `953128f`; the related slow and contract files 575 passed, 1 skipped on `ed6f6ef`; all of `tests/contract`, the
  B23a unit tests, `test_shared_reads.py`, `test_reports.py` green on `953128f`; `make check` green on `953128f`
  (pass count not captured); contract drift OK. Merged `0e9f8c8`; `make gate`, `make perf AB=main` and the
  full `make verify` owed (§3). No BLOCKER or MAJOR open. Left: money NIT 4 (an odd-cent mean through SQL in the
  integration test; the rounding is unit-tested; no row) — B37 report §3, §6
- [ ] **B38** — reviews on `6d66902` (assumed: the last commit before the fixes): concurrency-clock 0 BLOCKER,
  0 MAJOR, 1 MINOR, 4 NIT; contract-keeper 0, 0, 3 MINOR, 1 NIT; security-privacy 0, 0, 0, 3 NIT; ledger-money not
  on the panel (no money moves). Fixes `9aa5fd0` (contract MINORs 1–3, NIT 4; security NITs 2, 3), `63d6994`
  (concurrency MINOR 1: the integration cases; NIT 1: a resume row from another writer than ADMIN nulls the drop,
  fail closed, which also settles security NIT 2; NIT 2: plan text and a unit test; NIT 4) and `e0aa103` (format),
  **not re-read by a reviewer**. Runs on battery (33 %, load 20–33: no timing claim): `make check` green on
  `e0aa103` (5,505 passed); the related slow tests 80 passed on `6d66902`; the B38 tests 39 passed after the fixes;
  contract drift OK. On `task/B38`, not merged; `make gate` owed (§3), perf not required. No BLOCKER or MAJOR open.
  Left: concurrency NIT 3, security NIT 1 (§4) — B38 report §3, §5
## 2. Waiting on someone outside this repo

- [ ] The owner's admin UI design (3 Dec 2026, to drop-frontend: "do not worry about the admin for now, i will
  provide you the UI design and you will plan after it"). Then drop-frontend sends V14's screen list and any gap
  requests. Known gaps to weigh then: no admin read of one drop's live state (no `GET /admin/drops/{id}`, and the
  gateway takes only a player's session, so a console can't watch a live drop it may pause; drop-frontend's PM);
  draft edit or delete, product edit, a user detail page or suspend, a player exclusion route, an audit-log view;
  for a hosted console, an admin sign-in (no identity proxy, ADR-010; staging tokens are signed on the laptop) and
  the console's origin on the admin service (`ADMIN_CORS_ORIGINS`, §4 No task yet). The reachable admin address is
  answered for staging: `drop-staging-admin`'s own https URL (B28a, merged `4817d9b`, 4 Dec 2026; the token the
  only check) — /pm's admin status check, 3 Dec 2026 — before V14's plan
- [ ] The owner: the real call-desk number for staging's `SUPPORT_PHONE` and `SUPPORT_CALLS_FROM` (render.yaml's
  OWNER line; `/config` shows the placeholder `+251900000000`, and the claim screen tells winners "Calls come
  from +251900000000"), and `SUPPORT_CHAT_URL` if there is a chat — drop-frontend's staging findings, 3 Dec
  2026 — before anyone outside the team plays on staging
- [ ] Ethio Telecom accepts the proposal and the demo — B16 spec, 25 Nov 2026 — unblocks telebirr phase 2
  (B09f, B09i, B09k, B09m, login with telebirr)
- [ ] telebirr's answers to Q1–Q4 (`docs/telebirr.md`) and the legal check — B09 — unblock the real adapter
  (`app/adapters/telebirr/real.py`)
- [ ] The owner's AfroMessage account (created 30 Nov 2026). The token is in hand: in the main checkout's `.env`
  with `AFROMESSAGE_SENDER=AfroMessage` (the beta default sender, for testing) and `AFROMESSAGE_IDENTIFIER`;
  `SMS_MODE` stays `sink`, the budgets unset (/pm, 30 Nov 2026). Left: the approved sender name (AfroMessage's
  approval, time unverified), before production, which refuses an empty sender or `AfroMessage`; the owner's two
  hourly budgets `SMS_HOURLY_BUDGET_LOGIN` / `_NOTICES` (no default, required with `SMS_MODE=afromessage`) and the token and the budgets as `sync: false` values on the API and the worker (render-staging.md step 4, B28); the questions at the end of `docs/sms-providers.md` (+2517 delivery: the test
  send, §3). B16b built the adapter (merged `1d7fe15`) and waits only on these — plan O11, 25 Nov 2026; B16b plan
  §9, report §5 — the budgets and the staging token unblock a hosted phone demo, the sender name production SMS
- [ ] Ethio Telecom's word on safer play: limits, breaks, self-exclusion and the reality check are off in phase 1
  (the owner, O20: "we will add if Ethio Telecom asked us") — plan O20 — decides P5 (§3) and request 015
- [ ] drop-frontend syncs contract 0.13.3: verify's Idempotency-Key a random UUIDv4 (422 otherwise), sessions slide
  30 days with a 90-day cap, `locale` defaults to `en`, `/auth/otp/*` answer 404 where the phone login isn't
  served, `POST /auth/telebirr` answers 404 for the mock outside dev and test, `flags.otpLogin` false (true from
  0.13.4: the row below) (told by /pm, 26 Nov 2026) — B16 report Follow-ups, CHANGELOG 0.13.3 — before its phone
  sign-in calls the served routes
- [ ] drop-frontend syncs contract 0.13.4: sign-up served (its Idempotency-Key a random UUIDv4, 422 otherwise; the
  15-minute replay; 503 for the same token in flight; 404 where the phone login isn't served), `flags.otpLogin`
  true in dev and test, the handle rule's reasons in order, at most 5 digits and only assigned Ethiopic letters in
  `handle.pattern` (and `claimName`'s letters), `/handles/check` and `/handles/suggest` with a `Signup-Token`
  header or a session (403 for a suspended or closed account), suggestions a Latin word + `_` + 2–4 digits, no demo
  credit at sign-up (balance 0; 0.13.5 adds it, the row below); a staging build on the telebirr mock has no sign-in
  until B16b (built, merged `1d7fe15`, no contract change: a staging API with `SMS_MODE=afromessage`, the
  token and both hourly budgets serves the phone login, `flags.otpLogin` true; told 30 Nov 2026, FYI) (told by /pm,
  27 Nov 2026) — B16c report Follow-ups, CHANGELOG 0.13.4 — before its phone sign-up calls
  the served routes
- [ ] drop-frontend syncs contract 0.13.5: a new account starts at ETB 1,000 (the cap, so `topupRoomSantim` 0) as one
  `TEST_CREDIT` labelled "Demo money" where `money.demo` (0 in production); sign-up's 409 may be `FLAG_OFF`; V14's
  `POST /admin/users/search` and `POST /admin/users/{userId}/test-credit` served (a fresh account is at the cap: 409
  `BALANCE_CAP`). Told by /pm, 27 Nov 2026 — B16a report Follow-ups, CHANGELOG 0.13.5 —
  before its sign-up shows the balance and V14 tops up demo accounts
- [ ] drop-frontend syncs contract 0.13.6: V14's `POST /admin/users/{userId}/sessions/revoke {reason}` served
  (SUPPORT and OPS, an admin Idempotency-Key; 204, 404, 422, 503 + `Retry-After`; a sign-in that completes while
  the revoke finishes, or after it, may keep its session); nothing changes for the mini-app; its generated marks
  table (`implemented.gen.ts`) retags `PATCH /me/handle` B16d → B16e and drops the revoke's row, so
  `scripts/sync-contracts.test.mjs`'s check of `"PATCH /me/handle": "B16d"` changes with the sync. Told by /pm,
  27 Nov 2026 — B16d report Follow-ups, CHANGELOG 0.13.6 (contract-keeper MINOR 1) — before V14 shows the revoke,
  and before its next contract sync (its test fails on the old tag)
- [ ] drop-frontend syncs contract 0.13.7, **paired with this server's deploy** (the CHANGELOG's deploy order: a
  mini-app on 0.13.6 or older opens no `?code=` link, and the server sends no `?id=` one): `DropSummary.code`
  required, `GET /drops/by-code/{code}` (send normalised codes only: paths are logged), share links `/drop?code=`
  (keep reading `?id=`), `Product.category` and `referencePriceSantim` required, `imageSmall` / `imageMedium` left
  out when missing, the anonymous drop reads' errors `no-store`, admin create's 201 with `code` (a replay of a
  create first sent before 0.13.7 has none); the result fields' marks now `B19b`. Told by /pm, 27 Nov 2026 — B19a
  report Follow-ups 2, CHANGELOG 0.13.7 — before B19a's first deploy (staging, §3)
- [ ] drop-frontend syncs contract 0.13.8: `PATCH /me/handle` served (its generated marks table loses the operation's
  row, `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE` and `Problem.nextChangeAt`; the mocks need `503: ["INTERNAL"]`
  for a join meanwhile), a case-only change is the rename (D2), 409 `HANDLE_LOCKED_LIVE` also in the minute before
  a joined drop starts, a past drop's card shows the new handle and its bid list the old one; the rename screen and
  its codes. Told by /pm, 27 Nov 2026 — B16e report §7, CHANGELOG 0.13.8 — before its
  rename screen calls the served route
- [ ] drop-frontend syncs contract 0.13.9. The marks table loses `bids?order` / `?beforeSeq` and the seven
  `DropResult` properties, so `implemented.test.ts`'s marked-query case needs another marked parameter (none is
  left once it syncs 0.13.12: a synthetic fixture, or the case goes; CHANGELOG 0.13.12). Every `DropResult` mock
  carries all seven fields (`winnerPhoneMask: null` included).
  The bids mock serves `order=desc`, `beforeSeq` and the mix 422s. F10b reads a cancelled drop's day from
  `endedAt`. Newest-first reads only against a 0.13.9 server (deploy: server first). Request 017's `endedAt` half
  is in the contract. Told by /pm, 27 Nov 2026 — B19b report §7, CHANGELOG 0.13.9 — before its result screen reads
  the seven fields
- [ ] drop-frontend syncs contract 0.13.10 (B23a; B26a's patch is 0.13.11): the generated marks table loses
  `GET /winners` and `Winner`, gains `Winner.deliveryPhotoUrl` (B23c), retags every other B23 mark to B23b–B23e;
  four tests (`implemented.test.ts`'s and `sync-contracts.test.mjs`'s `"GET /winners": "B23"` case, the winners
  mock's errors gain `503: ["INTERNAL"]`, `e2e/live-backend.smoke.ts` shows "Recent winners" against a server with a
  won drop); the winners mock matches a code exactly (read leniently), trims `q`, serves the 422s, the 503 and
  `deliveryPhotoUrl: null`; F31 treats a 404 as "not yet"; deploy order: the server and the ingress first. Request
  011: the list in contract (the photo consent B23c's, served in 0.13.30; the photo B23f's); 013 → B23e, 017's receipts → B23b (served in 0.13.31, the row below), 022 stays proposed (answered in 0.13.30, the B23c row below). Told
  by /pm, 27 Nov 2026 — B23a report §7.6, CHANGELOG 0.13.10 — before its Winners tab reads the served list. Since
  B26a's merge (`f6b45b0`), a sync that stops at 0.13.10 takes drop-backend at `b35ab73` (CHANGELOG 0.13.11)
- [ ] drop-frontend syncs contract 0.13.11 in V5a's PR (its **F37**): `clock_cases.csv` (11 → 15 rows),
  `phase_cases.csv` (9 → 11; the `10000000` row now phase 4, 10 s), `resume_cases.csv` (8 → 10) regenerated,
  headers without `max_duration_s=`; `core-ts` drops `hardStop()` and the `min(…)`; the hash-chain and daily-root
  cases keep the four phases they were hashed with (`contracts/README.md`); the marks table loses three B26
  `x-pending`s, every other B26 mark becomes B26b; resets down to 10 s, five default phases (don't infer Last call
  from index 4 or a short reset: `kind` is B26b's (served since 0.13.28, the B26b row below)); admin create's 9 s → 422 `guardrail.reset_below_30s`; a sync that
  must stop at 0.13.10 (F23b's) takes `b35ab73`, else it ships with F37; no `minAppBuild` bump. Told by B26a,
  27 Nov 2026 — B26a report §7, CHANGELOG 0.13.11 (contract-keeper MAJOR 1) — before F37 ships
- [ ] drop-frontend syncs contract 0.13.12 (B24, merged `172945e`; B20a's join while live takes 0.13.13). The
  generated marks table loses `GET /wallet/ledger ?group` / `?q` and the five `LedgerEntry` properties. No B24 mark
  is left, and no marked query parameter is left in the contract, so `implemented.test.ts`'s marked-query case needs
  a synthetic fixture, or goes. Every `LedgerEntry` mock carries `group`, `reference`, `dropCode`, `productName` and
  `bidNumber` (null where the CHANGELOG's table says). Mock values match the two new patterns: `reference`'s tails
  are upper-case hex, so the `DEMO-7K2Q9A` fixture in `mocks/areas/wallet/fixtures.ts` fails; `dropCode` follows
  `DropSummary.code`. The wallet mock serves `group`, `q` (a whole drop code read as by-code reads it) and their
  422s. Filter only against a 0.13.12 server (deploy: server first). F34's `q` question is answered as built (its PM
  was told the matching and the mock notes by B24's session, 28 Nov 2026). Told by /pm, 28 Nov 2026 — B24 report
  §7, CHANGELOG 0.13.12 (contract-keeper MAJOR 1) — before V10's Transactions screen reads the fields
- [ ] drop-frontend syncs contract 0.13.13 (B20a, merged `87f2b41`; B23e's share page is 0.13.14, the row below): the marks table
  loses `joinOpen`, the three `maxBids` and four pending marks (B20b's and B20c's stay); mocks: `joinOpen` on every
  `DropSummary`, `maxBids` on `MyDropState`, `snapshot` and `you`; the join mock open while LIVE before
  `deadlineAt`, FLAG_OFF first, ALREADY_JOINED before any 409, the live 503 with `Retry-After`, WS `registered`
  while LIVE; admin: `registeredCount` can grow while LIVE. Told by /pm, 28 Nov 2026 — B20a report §7, CHANGELOG
  0.13.13 — with F14, before it ships (019, V4; 019's rest in 0.13.28)
- [ ] drop-frontend syncs contract 0.13.14 (B23e, merged `2a0e1bf`; B21a's room takes 0.13.15): the generated marks
  table loses B23e's two entries (`GET /drops/{dropId}/share 200`, `Config.links.shareHost`);
  `packages/api/src/mocks/contract.test.ts`' user-facing filter leaves out the `share` tag (or `/share/`), so its
  count stays 41, and `GET /share/{code}` gets no mock handler (its 404 is HTML); the share mock's `url` becomes
  `https://drop.test/d/<code>` (it already matches `^https://`); links are still built as
  `https://<config.links.shareHost>/d/<code>` (F31). Request 013 is in-contract (its front matter says so, 0.13.14).
  Told by /pm, 28 Nov 2026 — B23e report §7.3, CHANGELOG 0.13.14 — at its next contract sync, before V6's share
  sheet relies on the page (assumed: the report names no point)
- [ ] drop-frontend syncs contract 0.13.15 (B21a, merged `4bf5bab`; B23d takes 0.13.16): `POST /live/ticket` needs
  a session (401 without; a ticket minted before the deploy closes 4401); a non-player's `sub` gets `lobby` then
  `lobby.tick` and lifecycle messages while LIVE or PAUSED, lifecycle messages only while SCHEDULED, an ended
  drop's snapshot (`isRegistered` false); `sub` again after joining for the room; `lobbyFields.phase.kind` marked
  B26b and no longer required (`ws-types.ts` `kind?:` breaks `live-clock.tsx` at compile time: the phase by `index`
  until B26b) (served, required and nullable, in 0.13.28); marks table: the lobby rows and the ticket's and snapshot's pendings go, the other B21 rows become
  B21b or B21c, `ws:lobbyFields.phase.kind` is new. Today's spectator "Watch live" fails against backend `main`
  until V5 (the owner chose merge now). Told by /pm, 28 Nov 2026 — B21a report §6, CHANGELOG 0.13.15 — with V5,
  before B21's deploy
- [ ] drop-frontend syncs contract 0.13.16 (B23d, merged `4a08492`, after B21a's 0.13.15; B21b takes 0.13.17):
  `Claim` gains three required fields (`nameEditable`, `detailsEditable`, `confirmedAt`), so every claim in
  `packages/api/src/mocks/areas/awards/fixtures.ts` carries them; the generated marks table (`implemented.gen.ts`)
  loses B23d's six entries and the claim route's pending change. E1's name field for a phone account
  (`recipientName` null, `nameEditable` true): typed on the first `POST /awards/{dropId}/claim`, changeable while
  `nameEditable`, kept when left out; a KYC account sends no `recipientName` (422 `NAME_LOCKED`). The claim mock
  answers in the server's order: 422 `VALIDATION` by `Config.claimName`, then 409 `INVALID_STATE`, then 422
  `NAME_REQUIRED` (a first call without a name) or `NAME_LOCKED` (a KYC account). Deploy: 0017, then the server
  (`confirmed_at`'s default covers the window). No contract request answered. Told by /pm, 28 Nov 2026 — B23d
  report §7.6, CHANGELOG 0.13.16 — at its next contract sync, before E1's claim form for phone accounts ships
  (assumed)
- [ ] drop-frontend syncs contract 0.13.17 (B21b, merged `d9f4161`, after B23d's 0.13.16). `GET
  /drops/{dropId}/bids` while LIVE or PAUSED is for its players: no token → 401 `UNAUTHENTICATED`, a bad header or
  ended session → 401, a suspended or closed account → 403 `FORBIDDEN`, no ACTIVE registration → 403
  `NOT_REGISTERED`; at any other status the header is verified and its answer discarded; send the bearer token with
  every read while the drop runs (the lobby, `apps/miniapp/src/features/fairness/drop-log.tsx`). `GET
  /public/drops/{dropId}/log.csv` is 409 `INVALID_STATE` while SCHEDULED, LIVE or PAUSED, for everyone; offer the CSV
  link only once the drop ended. WS `paused` carries `pausedAt` and `remainingMs` (both required; show `remainingMs`,
  don't derive it from `serverTime`). Every server time has ms, and pinging at `live.minPingIntervalMs` is never 1008.
  Admin: a resume approval can answer 503 `INTERNAL` + `Retry-After` (stays PENDING, approve again). Marks table: the
  B21b rows go (bids 401/403, log.csv 409, `paused.pausedAt` / `remainingMs`, both pendings). Request 005 is
  in-contract (0.13.17; their front matter says so, 28 Nov 2026), then `synced` on their side. Deploy: the API, then
  the gateways; V5 is served only once the gateways run 0.13.17. Told by /pm, 28 Nov 2026 — B21b report §6,
  CHANGELOG 0.13.17 — with V5, before B21's deploy
- [ ] drop-frontend syncs contract 0.13.18 (B20b, merged `a0a77ab`, after B21b's 0.13.17): the generated marks
  table loses the three B20b rows (`POST /drops/{dropId}/registrations body`, `ErrorCode.ENTRY_FEE_ACK_REQUIRED`,
  `Me.entryFeeAcknowledged`), so live mode sends `{acknowledgeNonRefundable: true}` (`sendsAck`). Until then a
  0.13.18 server answers every un-ticked account's join 409 `ENTRY_FEE_ACK_REQUIRED`, free entries too, and the
  tick can't be sent: every account from before it and every new sign-up (only the accounts `make seed` / `make
  seed-drop` registered are ticked), against `make dev` from the merge on. `Me.entryFeeAcknowledged` is required.
  The body is exact (`{}`, `false`, `null`, another field → 422 after the session, before a 404) and not part of
  the Idempotency-Key's request; a busy account row is a 503 + `Retry-After` before the start too. Its mock
  differs twice: its replay fingerprints the body, and it answers 404 before the body's 422 (the server does
  neither). Deploy: 0018, then the API; the synced mini-app may ship first (a 0.13.17 API ignores the body). No
  contract request answered. Told by /pm, 28 Nov 2026 — B20b report §7, CHANGELOG 0.13.18 — before its next
  real-backend smoke against `make dev` (an un-ticked account can't join until then)
- [ ] drop-frontend syncs contract 0.13.19 (B22a, merged `6cd6c49`, after B20b's 0.13.18). The bell can use
  the server (V9):
  - `GET /me/notifications` is served: newest first, pages of 50, `unread=true`, `unreadCount`. The cursor
    carries the filter, so pass it back with the same `unread`, or the answer is 422 `VALIDATION`.
  - `POST /me/notifications/read` is served: exactly `{ids}` (1–100 unique) or `{all: true, upTo}`, with an
    Idempotency-Key, answering 204. `all` must be a strict `true`. An `upTo` that is unknown, someone else's or
    older than 90 days marks nothing and still answers 204.
  - `Me.unreadNotifications` is required, so every `Me` fixture carries it.
  - The server writes four types: OUTBID (one per drop, updated in place and unread again, only while the drop
    runs; `{handle, nextFeeSantim}`, the fee null when no bids are left), PRIZE_WAITING, WINNER_ANNOUNCED (to the
    other players only; `{handle}`) and DROP_CANCELLED (`{amountSantim}`; 0 for a free entry, so leave the amount
    out). Nothing is written for NO_WINNER or for a funding-gate POSTPONED drop (that is B25).
  - Notices land about 5 s after the event: keep the refetch on focus and every 60 s.
  - Marks share the `/me/*` limit (30 a minute): send one `{all, upTo}` per view.
  - Rows are kept 90 days.
  - Marks table: the four inbox rows go; four `Notification.type` value rows come (DROP_STARTING B22c,
    DROP_POSTPONED B25, CLAIM_UPDATE and DEMO_CREDIT B22b (B22f since, served in 0.13.27)); the rest of B22's rows now read B22b.
  - Request 023 is in the contract (0.13.19; their front matter still says `accepted`), then `synced` on their
    side. Request 021 stays `accepted` (B22b; answered in 0.13.24).
  - Deploy: 0019, then the API and the worker. The synced mini-app ships with the API or after it: a 0.13.18 API
    answers 404 on the routes and has no `unreadNotifications`.
  - Told by /pm, 29 Nov 2026 — B22a report §7, CHANGELOG 0.13.19 — before drop-frontend's bell (F32a) uses the
  server (assumed)
- [ ] drop-frontend syncs contract 0.13.20 (B21c, merged `e1ad723`, after B22a's 0.13.19; B22c takes 0.13.21). No
  field, status, `ErrorCode` or golden change:
  - A bid is decided within `bid.decisionCeilingMs` (3000) of the server taking it up, or answers 503 `INTERNAL` +
    `Retry-After` with nothing charged or stored; a resend with the same Idempotency-Key is always safe. Under load
    the answer can come after the ceiling (usually within about 2 s): keep "Still checking your bid…" until it does.
  - A same-key repeat while the first runs waits for the first's decision: 020's bid question answered "no".
    Request 020 stays `accepted` (its other routes are B21e's).
  - Marks table: the bid's B21c pending and `Config.bid`'s go (B20c's pending on the bid stays); the contract's
    B21c row becomes B21e.
  - Deploy: the API alone (no migration).
  - Told by /pm, 29 Nov 2026 — B21c report §6, CHANGELOG 0.13.20 — before V5's "Still checking" ships (M2)
- [ ] drop-frontend syncs contract 0.13.21 (B22c, merged `7aca598`, after B21c's 0.13.20). Additive:
  - DROP_STARTING is written: one per player registered at the T−15 fan-out (about 5 s late; after a worker restart
    up to 10 min before, never later), `params {startAt}`. Write the time from it. It follows no switch. None for a
    later joiner, a player on a break or excluded, or a suspended or closed account.
  - One reminder, the SMS at T−15, only with `smsReminders` on. Show "We'll text you 15 minutes before" only while
    it is on and `startAt` is more than 15 min away. No 1-minute reminder (push and the chips: phase 2).
  - No OUTBID, reminder or DROP_STARTING on a break or an exclusion; back from a break, the next OUTBID only.
  - Marks table: the `Notification.type` DROP_STARTING row (B22c) goes; no B22c mark is left. No request answered.
  - Deploy: any order; a 0.13.20 worker writes no DROP_STARTING.
  - Told by /pm, 29 Nov 2026 — B22c report §6, CHANGELOG 0.13.21 — before the bell shows DROP_STARTING or the join
    screen promises the SMS (assumed)
- [ ] drop-frontend syncs contract 0.13.22 (B21e, merged `d6a4d4b`, after B22c's 0.13.21; B21f changed no contract).
  Additive: no field, `ErrorCode` or golden change. **Mini-app:** a same-key repeat while the first still runs now
  answers 503 `INTERNAL` + `Retry-After: 1` at once (the shared `KeyBusy`), nothing changed or stored by it, the first
  goes on: `POST /me/consent`, `PATCH /me/preferences`, `PATCH /me/handle`, `POST /me/notifications/read`,
  `PUT /me/limits`, `POST /me/break`, `POST /support/cases`, the claim and the callback (B23c's photo consent, served in 0.13.30, the row below). A resend after a lost answer may now get this 503 (the handle sheet's one resend included): keep the key,
  resend after `Retry-After`; match on 503 + `INTERNAL`, never on `detail`. Mocks: consent, preferences,
  notifications read, limits, break and admin create gain a 503. **Admin (V14):** the same on admin create, publish,
  pause / resume / cancel (request and approval), claims attempts and patch, test credit, sessions revoke; a 503
  there doesn't mean the first failed: keep the key (a fresh key books a second test credit); B25's postpone gets
  `KeyBusy` once built. Unchanged: bids (0.13.20), the sign-in and the sign-up; the join (its ~2 s wait behind a key
  another request of yours holds, then 422 or 503, now written down); the leave and the top-up until B21h. Marks
  table: the root row's task B21e → B21h, narrowed to the leave and the top-up; no B21e mark left. Request 020
  answered in part (item 1 on these routes, all but B21h's): stays accepted until B21j (B21h's part B). Deploy:
  any order, no migration. Told by /pm, 29 Nov 2026 — B21e report §1, CHANGELOG 0.13.22 — before the handle sheet
  or V14's desk retries on a 503
- [ ] drop-frontend syncs contract 0.13.23 (B20c, merged `36af30a`, after B21e's 0.13.22; B21i changed no contract).
  Descriptions only: no field, shape, `ErrorCode` or golden change. **Mini-app**, while `flags.saferPlay` is false
  (everywhere today): `PUT /me/limits` and `POST /me/break` answer 409 `FLAG_OFF` and change nothing (a response
  stored with that key while it was on replays); a join and a bid never answer `ON_BREAK` or `LIMIT_REACHED_*` (a
  bid's stored decision still replays); `EXCLUDED` still answers. Spend is still counted: `Me.limits`', `Wallet`'s
  and `you`'s spend fields may be above the limit (don't show them while off; clamp a meter if you do). A break or
  self-exclusion taken while it was on no longer stops a join or a bid, and the bidder's `you` can carry
  `breakUntil`; a new top-up still answers `ON_BREAK` until it ends. Nothing to build (the screens wait behind
  `flags.saferPlay`, V11 with P5). **Mocks:** the two routes answer 409 `FLAG_OFF` while `flags.saferPlay` is
  false. Marks table: the six B20c rows go (two 409s, four pendings); no B20c mark left. Admin: none. No request
  answered. Deploy: the API alone, no migration; no production deploy with paid flags on until B20d (top-ups: B20e)
  (§3). Told by /pm, 29 Nov 2026 — B20c report §1, CHANGELOG 0.13.23 — before its mocks of the two routes are next used (assumed)
- [ ] drop-frontend syncs contract 0.13.24 (B22b part 1, merged `6f05447`, after B20c's 0.13.23; B20d changed no
  contract). Additive: no field or `ErrorCode` goes, no WS or golden change. **Mini-app:** `GET /me/drops?tab=active|finished&cursor`
  is served: pages of 20, `nextCursor` back as `cursor` with the same `tab` (another tab's cursor, a malformed one,
  one over 200 characters, or a missing or unknown `tab` is 422 `VALIDATION`); a session, not the current consent.
  Every drop joined and not left, refunded ones included. Active: SCHEDULED, LIVE, PAUSED, LIVE and PAUSED first,
  then the soonest `startAt`, then `dropId`; a LIVE drop past its `deadlineAt` stays until its result ("result
  coming", no "bid back": its `nextFeeSantim` is still set). Finished: the rest, newest end first, `dropId`
  descending. A drop that starts or ends between two pages may be missed or shown twice: reload from the first page
  on focus. Request 021: `MyDropRow.product.image` (required, the main photo): show `imageSmall` when not null, else
  `image`. A cancelled row keeps `mine.spentSantim` (entry + bid fees, gross, as `DropResult.mine.spentSantim`) and
  shows `outcome.refundedSantim` (the same figure as `DropResult.refundedSantim` and the DROP_CANCELLED notice's
  `amountSantim`), where `GET /drops/{dropId}/me` answers as not registered; `mine.nextFeeSantim` null when
  finished; `mine.isLeader` never on CANCELLED; `leaderHandle` the last bidder, then the winner (null before the
  first bid, on NO_WINNER, CANCELLED, POSTPONED); `outcome` null while Active, `outcome.claimStatus` your claim's
  `Claim.status` (its enum, or null). `postponedFromStartAt` always null until B25. **Mocks:** the route and
  `MyDropRow` with `image` (required, `additionalProperties: false`: a mock row without it fails their type check
  and F30b's ajv check); drop any rows put together from other routes. Marks table: the B22b rows for
  `GET /me/drops` and `MyDropRow` go; every other B22b row now reads B22d; one B25 pending row comes
  (`MyDropRow.postponedFromStartAt`). Admin: none. Request 021 is in the contract (0.13.24): their front matter moves
  `accepted` → `in-contract`, then `synced`. Deploy: the API alone, no migration; a 0.13.23 API answers 404 on the
  route, so the synced mini-app ships with the API or after it. Told by /pm, 29 Nov 2026 — B22b report §1,
  CHANGELOG 0.13.24 — before F26a's "Your drops" strip or F30 My drops uses the server (assumed)
- [ ] drop-frontend syncs contract 0.13.25 (B21h part A, merged `cda591f`, after B22b's 0.13.24). Wording only: no
  behaviour, field, `ErrorCode`, WS, golden or marks change. **Mini-app:** `POST /auth/otp/verify` and
  `POST /auth/signup` already answered a same-key repeat while the first runs with 503 `INTERNAL` + `Retry-After`
  at once; their 503s now say so (verify's has its own text, it was the shared `Busy`). A retry with the key gets
  B16's rule, not a stored response: after a first that succeeded, a fresh session (or sign-up token) that revokes
  (or voids) the one held, so **don't retry once the first answer has arrived** (a double send that got both the
  200/201 and the 503 keeps the 200/201 and drops the retry); otherwise keep the key and retry after
  `Retry-After`. Sign-up: a first that failed with 409 or 422 leaves the token usable; a token another key used is
  400. A 503'd verify counts as one of the number's checks (the 429), never a wrong try; a same-key retry of a
  wrong code is counted again. Match on 503 + `INTERNAL`, never on `detail`. Check the sign-in and sign-up
  screens' retry logic and their mocks' 503 against this. Admin: none. Request 020 answered further in part (these
  two routes): stays `accepted` until B21j. Deploy: any order, no migration. Told by /pm, 29 Nov 2026 — B21h
  report §1, CHANGELOG 0.13.25 — before the sign-in screens' retry on a 503 ships (assumed)
- [ ] drop-frontend syncs contract 0.13.26 (B22d part 1, merged `1cfb168`, after B21h's 0.13.25). Not breaking: no
  field or `ErrorCode` goes, no WS or golden change. **Mini-app:** `Me` gains four required fields:
  `phoneMaskedOwn` (your own number, its first digit and last 3, `+251 9•• ••• 642`, O15, for Settings and Me; only
  `GET /me` sends it, others still see the 2-digit mask, opt-in); `verification` (`SMS` for an account made by
  phone, every production account in phase 1; `TELEBIRR_KYC` for one made by the telebirr login, and in dev/test
  for the mock's and `make seed`'s accounts); `pendingClaim` (one prize whose claim hasn't ended, or null: the
  oldest waiting on you, UNCLAIMED or UNREACHABLE, first, else the oldest waiting on DROP; `status` is
  `Claim.status`, never DELIVERED or FORFEITED: show it by status, as the claim screen does; one claim only, My
  drops' `claimStatus` shows each; an UNCLAIMED or UNREACHABLE one past its `claimDeadline` stays until the
  every-minute job forfeits it; no personal claim field; `code` has `DropSummary.code`'s pattern);
  `handleChangeableAt` (the last rename + 30 days while they run, else this answer's time: not in the future means
  allowed now; the 409 `HANDLE_LOCKED_LIVE` of a LIVE or PAUSED drop isn't shown by it). `PATCH /me/preferences`
  with only `showMaskedPhone`, `smsReminders`, `remindersEnabled` and/or `newDropAlerts`, each `false`, answers 200
  without the current rules version (one already off passes too; the `/me/*` rate limit still applies); any other
  patch is still 403 `CONSENT_REQUIRED`, nothing changed, with its own 403 description. **The order changed:**
  after the session, an invalid body is 422 `VALIDATION` with or without the consent (it was 403 without it),
  then 403, then 429: check Settings' error handling and the mock's order. **Not yet:** `Me.stats`,
  `Me.onboarding`, `homeChecklistHidden`, `smsReminders`' default (B22e) (served in 0.13.29, the row below); the inbox's CLAIM_UPDATE and DEMO_CREDIT
  (B22f): keep the mock's fields (served in 0.13.27, the row below). **Mocks:** the four fields are required, so add them to the mock `Me`. Marks
  table: the B22d rows for the four fields and the two pendings go; the other B22d rows read B22e (`stats`,
  `onboarding`, `homeChecklistHidden` ×2, `Preferences`' pending) or B22f (the two `Notification.type` values).
  **Retires:** tolerating a `Me` without the four fields; any client rule that kept the opt-outs behind the
  consent screen. Admin: none. Requests answered: none. Deploy: the API first, or together (no migration).
  Told by /pm, 29 Nov 2026 — B22d report §1, CHANGELOG 0.13.26 — before the Me tab, Settings' opt-outs or Home's
  prize card read the server (assumed)
- [ ] drop-frontend syncs contract 0.13.27 (B22f, merged `a9e0d75`, after B22d's 0.13.26). Not breaking: no field,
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
  Requests answered: none. Deploy: any order. Told by /pm, 30 Nov 2026 — B22f report §1, CHANGELOG 0.13.27 —
  before the bell reads claims and demo credits from the server (assumed)
- [ ] drop-frontend syncs contract 0.13.28 (B26b part 1, merged `b85a3b8`, after B22f's 0.13.27). Not breaking:
  `kind` was marked and never sent, and only output is added; no operation, `ErrorCode`, golden or migration
  change. **Mini-app:** `kind` is **required and nullable** in three places: `DropDetail.phases[].kind` (openapi
  `Phase`), the WS snapshot's `phases[].kind`, and the lobby's `phase.kind` (`lobby`, `lobby.tick`: the kind at
  `phase.index`). WARMUP, HEATING, HOT, FINAL, LAST, in order, each at most once, the last FINAL or LAST. The phase
  word and the FINAL / LAST red come from `kind`, never from the index or the reset, even for an old drop (the
  server names a drop stored without kinds by its count). **null only for a 6–8-phase drop** (every phase of it;
  admin create allows 8 until B26c): show a neutral phase (its number), never an index-based name, and keep null
  away from `assertPhase` (it throws past five). **During the deploy** a phase can arrive without `kind` (an
  older API or gateway, a read cached a moment before): treat a missing `kind` like null. **Types:** `kind?:` →
  `kind: "WARMUP" | "HEATING" | "HOT" | "FINAL" | "LAST" | null` on openapi `Phase`, WS `phase` and
  `lobbyFields.phase` (`ws-types.ts`). **Mocks, fixtures, samples:** a `kind` on every phase (the five
  `GET /config` `defaultDrop` gives). **Marks table:** `Phase.kind`, `ws:phase.kind`, `ws:lobbyFields.phase.kind`
  go; `AdminPhase.kind` (B26c) is new; every other B26b row becomes B26c. **Admin (V14):** admin create's phases
  are `AdminPhase` (`{fromS, resetS}`; the request is unchanged, only the generated type's name changes); a `kind`
  there is still 422 `VALIDATION` (`loc ["body","phases",i,"kind"]`) until B26c; its 201 now carries `kind` on
  every phase (by the rule); a replay of a create first sent before 0.13.28 returns its stored 201 without it
  (read the drop again). **Retires:** the index-based phase names in live mode (`phases.ts`' "the fifth reads as
  Final"). Requests answered: 019, the rest (the phase kinds a live join relies on; 019 is `synced` on their side
  since 0.13.13). Deploy: the API and the gateways first, or together (no migration). Told by /pm, 30 Nov 2026 —
  B26b report §1, CHANGELOG 0.13.28 — before live mode names phases from the server (assumed)
- [ ] drop-frontend syncs contract 0.13.29 (B22e, merged `ee72fc5`, after B26b's 0.13.28). Not breaking: only
  output and one optional patch field are added; no operation, `ErrorCode`, WS or golden change; migration 0021.
  **Mini-app:** `Me` gains two required objects, your own only: `stats {dropsJoined, wins, monthWins}`
  (`dropsJoined` counts each drop joined, a refunded one included, a left one not; `wins` the prizes won, a
  forfeited one included, as `GET /winners`; `monthWins` those whose drop closed in this Addis calendar month,
  UTC+3, on the server's clock: 0 again at Addis midnight on the 1st) and `onboarding {dropJoined,
  checklistHidden}` (Home's 2-step "Get started": `stats.dropsJoined > 0`; `preferences.homeChecklistHidden`).
  `Preferences.homeChecklistHidden` (required, false for a new account) and `PreferencesPatch.homeChecklistHidden`:
  `PATCH /me/preferences {homeChecklistHidden: true}` closes the checklist, false shows it again; **it needs the
  current consent** (not an opt-out: 403 `CONSENT_REQUIRED` without it, nothing changed). A replay of a patch
  first sent before 0.13.29 returns its stored 200 without the field: treat it as false, or read `GET /me`.
  **`smsReminders`:** sign-up's switch still decides for a phone account; an account made otherwise (the telebirr
  login, phase 2; in dev/test the mock's and `make seed`'s accounts) starts with it on; existing accounts keep
  theirs (no backfill). It covers the T−15 reminder and the result and cancel notices that aren't about money or
  a win (a lost drop, no winner, postponed or cancelled with nothing to refund), as since 0.11.0; money and win
  notices go by SMS whatever it says; new-drop alerts follow `newDropAlerts`. **Copy ask:** the A4 sign-up switch
  and Settings' switch say what it covers ("SMS notices: reminders, results, schedule changes" or similar), not
  "reminders" only (B22e security-privacy MINOR-1). **Types and mocks:** `Me.stats`, `Me.onboarding` required;
  `homeChecklistHidden: boolean` required on `Preferences`, optional on `PreferencesPatch`; every mock, fixture
  and sample `Me` needs `stats` and `onboarding`, every `Preferences` `homeChecklistHidden`. Marks table: the five
  B22e rows go. **Retires** (once the server answers 0.13.29): the mocks for the three fields and a local-only
  "checklist closed" flag. Admin: none. Requests answered: none (O14, O42, declared in 0.13.0). **Deploy:**
  migrate first, between drops, then the API; until every API runs 0.13.29, `/me` can come without the new fields
  and a patch carrying `homeChecklistHidden` sent to an older process is 422 `VALIDATION`: keep the local
  fallback until then. Told by /pm, 30 Nov 2026 — B22e report §1, CHANGELOG 0.13.29 — before the Me tab's
  stats, Home's checklist or Settings read the server (assumed)
- [ ] drop-frontend syncs contract 0.13.30 (B23c, merged `fce2cd9`, after B22e's 0.13.29; B22g changed no contract).
  Not breaking: one declared operation and one optional request field built, only output added; no `ErrorCode`,
  WS or golden change; migration 0022. **Mini-app:** `PUT /awards/{dropId}/photo-consent {show}` + Idempotency-Key
  → 200 `Claim` (V7's toggle): the winner only (403 `FORBIDDEN` for anyone else, an unknown drop id too); `show:
  true` needs the current rules (403 `CONSENT_REQUIRED`), `show: false` never does (don't gate the withdrawal behind
  the consent screen); any time (UNCLAIMED, past `claimDeadline`, forfeited); the same value is a 200 no-op; 429 in
  the claim routes' bucket; 503 `KeyBusy` at once (retry with the same key). The mock's answer order changes (today
  it answers 403 before 422 and never `CONSENT_REQUIRED`): CHANGELOG 0.13.30 lists the server's.
  `Claim.showDeliveryPhoto` required on every `Claim`; a replay reads it now. `Winner.deliveryStatus` required,
  `DELIVERED | null` (the owner's B for 022: the "Delivered" pill only, no "Delivery booked"). `Winner.deliveryPhotoUrl`
  stays null until B23f: keep the card without the photo. **Types and mocks:** every mock `Claim` needs
  `showDeliveryPhoto`, every `Winner` `deliveryStatus`; a test deleting `showDeliveryPhoto` won't type-check. Marks
  table: the consent operation, `Claim.showDeliveryPhoto` and `publicPhotoUrl` go; `Winner.deliveryPhotoUrl`'s
  pending row names B23f. **Admin (V14):** `PATCH /admin/claims/{dropId}` takes `publicPhotoUrl` only with `status:
  DELIVERED`, set once (later 409 `INVALID_STATE`), a plain https path on `MEDIA_HOST`, never an ID-check photo (422
  `VALIDATION`); stored, not published; leave it out outside dev until B23f says where DROP's media lives.
  **Requests:** 022 answered (B): its front matter `proposed` → `in-contract`, then `synced`; 011 stays `accepted`
  (the consent here, the photo B23f's). **Retires** (once the server answers 0.13.30): the consent route's and
  `showDeliveryPhoto`'s mocks, the claim screen's fallback. **Deploy:** set `MEDIA_HOST`, migrate outside a drop's
  closing window, then the API; until every API runs 0.13.30 a `Claim` can come without `showDeliveryPhoto`, a
  `Winner` without `deliveryStatus`, the consent route answers 404 and a PATCH with `publicPhotoUrl` 422: keep the
  fallback until then. Told by /pm, 30 Nov 2026 — B23c report §6, CHANGELOG 0.13.30 — before V7's photo toggle or
  the Winners tab's pill reads the server
- [ ] drop-frontend syncs contract 0.13.31 (B23b, merged `daffd9f`, after B23c's 0.13.30). Not breaking: one
  declared response field built and now always sent; no operation, request, `ErrorCode`, WS, migration or golden
  change. **Mini-app:** `GET /drops/{dropId}/me` → `MyDropState.bids` (required): the caller's own accepted bids
  in that drop, oldest first (by `seq`), at most 10, each `MyBidReceipt {bidId, seq, bidNumber, feeSantim,
  paidWith, acceptedAt}` as its 201 `BidAccepted` gave; one snapshot with the rest (`bidsUsed` items;
  `spentSantim` = `entryPaidSantim` + the BALANCE receipts' `feeSantim`); `[]` when not registered, before the
  first bid and after a cancel's refund (the answer is then "not registered"); kept after the drop ends. The live
  room's `you` has no receipts: add each 201, or read `/me` again when `you.bidsUsed` is ahead. F10d prefills
  `POST /support/cases` `bidIds` from `bids[].bidId`; for a cancelled drop it sends `dropId` alone and quotes the
  wallet history's per-bid `reference` (`DRP-XXXXX-B04`); a `FREE_TOKEN` receipt (test data before 0.13.2) moved
  no money. **Types and mocks:** `MyDropState.bids: MyBidReceipt[]` required; every mock, fixture and sample
  `MyDropState` needs `bids` (`[]` is fine); the marks table's two B23b rows go (`MyDropState.bids`,
  `MyBidReceipt`). **Admin:** nothing. **Requests:** 017 answered in full (the receipts here, `endedAt` since
  0.13.9): its front matter `accepted` → `in-contract`, then `synced` with this sync; if the report flow needs a
  cancelled drop's `bidId`s, a new request (an additive patch, §4 No task yet). **Retires** (once the server
  answers 0.13.31): F10d's fallback for a `MyDropState` without `bids`. **Deploy:** none (no migration); until
  every API runs 0.13.31 a `MyDropState` can come without `bids`: keep the fallback until then. Told by /pm, 30 Nov
  2026 — B23b report §6, CHANGELOG 0.13.31 — before F10d's report flow or the result screen reads the receipts
- [ ] drop-frontend syncs contract 0.13.33 (B29, merged `cbdc5a9`: admin only), 0.13.34 (B25a, merged `444bb93`,
  after B29's 0.13.33) and 0.13.35 (B31, merged `589980a`) in one task (README's F59; if it has started, 0.13.35 in
  the next). Not breaking. WS `postponed.startAt` and `postponedFromStartAt` become required strings: every
  `postponed` is an admin's move (the drop stays SCHEDULED; show the new countdown). Drop the "no `startAt` = the
  gate's stop and refund" branch, and give every fixture and mock that builds a `postponed` both times. POSTPONED
  stays in `DropStatus`, `DropResult.status`, the results list and `/me/drops` for old drops only (staging has
  some: keep rendering them); no copy may promise a postpone or refund for too few players. **Admin (V14):**
  publish, admin create's `startAt` and a postpone's new start need 15 minutes (30 before);
  `guardrail.registration_after_funding_gate` is gone; `minRegistrations` decides nothing (required until B25c).
  Marks table: B25a's five rows go (B21h 1, B23f 1, B25c 2, B26c 4 stay). Their ADR-019 note "the funding gate is
  checked at the start" is history. **0.13.35** (doc comments only and WS `registered`'s description; no type
  change, no mark added or removed; answers their request 024 → front matter `in-contract`, then `synced`). The bell
  reads `unreadCount` on return (they use 30 s away) and after the user's own actions, never on an interval. The
  drop lists, Detail, by-code, `/winners` and a result go without the token: the saving comes only from reads sent
  without one. `/result` keeps the token only where `mine` or `refundedSantim` is needed. Take "joined" from
  `GET /me/drops` (or `GET /drops/{dropId}/me`). A shared answer may be up to N s old (5 / 10 / 30): in the live
  room a LIVE drop's `deadlineAt` counts down from the socket. Never take the clock offset from a shared read's
  anonymous answer. Write no "within N seconds" copy for the mask: an answer that shows it is never shared. They
  get `Vary: Authorization, Origin`, not 024's `Vary: Origin` (nothing to do). WS `registered`: trust
  `GET /drops/{id}` with a token. **Retires:** the gate branch, the bell's 60 s interval. **Deploy:** none on their
  side — CHANGELOG 0.13.34 and 0.13.35, B25a report §6 item 6, B31 report §6 — before V5/V3/V8 read a postponed
  drop
- [ ] drop-frontend syncs contract 0.13.36 (B26c with B25c folded in, merged `26c1eed`, after B31's 0.13.35; a patch
  on the owner's word, breaking for admin-create clients only). **Mini-app:** nothing (`Phase.kind` stays required
  and nullable, null only for a 6–8-phase drop made before 0.13.36; `DropDetail.maxDurationS` always null).
  **Admin (V14, F11):** every phase of `POST /admin/drops` sends a `kind` (the five in order, each at most once, the
  last FINAL or LAST), 1–5 phases; never `maxDurationS` or `minRegistrations` (422); `resetS` ≤ 3600
  (`guardrail.reset_too_long`), `fromS` ≤ 10800 (`guardrail.phase_too_late`); the 10 s minimum is
  `guardrail.reset_too_short`; publish checks again (an old DRAFT of 6–8 phases or with a reset over an hour answers
  422: create it again); `AdminDropRow.minRegistrations` gone; an old create retried after the deploy answers 422
  though the DRAFT exists: check `GET /admin/drops` first. **Types and marks:** CHANGELOG's "Sync 0.13.36" (the
  B25c 2 and B26c 4 rows go; B21h 1, B23f 1 stay). With F59 if it hasn't started, else V14's first admin-create
  task. Told by /pm at the merge, 3 Dec 2026 — B26c report §6 item 4, CHANGELOG 0.13.36 — before V14 / F11 creates
  a drop
- [ ] drop-frontend syncs contract 0.13.37 (B16g, merged `7f66344`, after B26c's 0.13.36; a patch, descriptions only)
  and builds F63's follow-up: on a lost refresh answer (a timeout, a dropped connection, a gateway error without a
  problem body, or the API's 500 `INTERNAL`), retry `POST /auth/refresh` once, at once (once back online), with the
  same token, still holding the single-flight Web Lock, and keep the retry's answer; a 10–15 s timeout on the
  refresh (the 30 s window counts from the server's rotation); abort the abandoned request and ignore a late
  answer (its token was usually replaced; if it reached the server after the retry, the next refresh answers 401:
  log in again); a 429 or 503 with `Retry-After` on the retry is not a second loss (retry after the delay); a second
  loss in a row, or any 401, means log in again. `POST /auth/logout` with an old copy inside the window is a plain
  logout. **Mocks and fixtures** that treat every second use of a refresh token as reuse need the one retry inside
  the window (contract-keeper NIT 8). **Admin:** nothing (ADR-010 tokens). **Types and marks:** CHANGELOG's "Sync
  0.13.37" (doc comments only on `POST /auth/refresh` and `POST /auth/logout`; no mark added or removed: B21h 1,
  B23f 1 stay). **Deploy:** none on their side; until every API runs 0.13.37 (staging: after the next redeploy) a
  retry answers 401, as today. Told 3 Dec 2026 (their PM noted it word for word; built with their 0.13.36 sync
  after the merge) — B16g report §6 item 2, CHANGELOG 0.13.37 — before F63's follow-up ships
- [ ] drop-frontend syncs contract 0.13.39 (B28a, merged `4817d9b`, after B31a's 0.13.38; a patch, descriptions
  only; no request answered). **Mini-app:** nothing (it never calls admin endpoints). **Admin (V14):** on staging
  the admin endpoints have a public https address of their own (no VPN, allowlist or ingress; the admin token is
  the only check, so no allowlist 403 there); the contract names no host (staging's is `drop-staging-admin`'s URL,
  render-staging.md). A hosted console's browser origin needs a backend change first (§4 No task yet,
  `ADMIN_CORS_ORIGINS`); staging tokens are minted by an operator; the free admin service may take a minute to wake,
  and the owner may keep it suspended between sessions (ask before testing against it). **Types and marks:**
  descriptions only (CHANGELOG 0.13.39). /pm told their PM at the merge (4 Dec 2026); they sync it together with
  B25e's 0.13.40 (next row), and tell /pm before anyone tests against `drop-staging-admin` or a host needs
  `ADMIN_CORS_ORIGINS` (no admin console work until the owner's design) — CHANGELOG 0.13.39 — before V14's plan
- [ ] drop-frontend syncs contract 0.13.40 (B25e, merged `01d1d37`, after B28a's 0.13.39; a patch, descriptions
  only; no request answered), with their 0.13.39 sync. **Mini-app:** nothing to build (it never creates, publishes
  or postpones drops; a countdown reads `startAt`, and on staging a drop may now go from published to live in
  minutes). ws-events' top description now says the order on one socket after `sub`: nothing newer than its answer
  comes first; messages that arrive during the read are held and sent after it, without the bids and `you` it
  covers; a lifecycle message or `registered` count it already reflects may still follow (apply it again,
  harmless); per socket, not across a replaced one — answers F71 L6 / F12i N3. The ingress paragraph is production's:
  staging's answers never come from an ingress (no encoded-path 400, 16 KiB 413, per-address 429 or allowlist 403
  there; a host's 502/504 is a lost answer). **Admin (V14):** admin create's `startAt`, publish and a postpone's new
  start need the server's start lead: 15 minutes by default and never less in production, down to 1 minute in a
  test environment (staging's admin service: 1 minute); `guardrail.start_too_soon` (422) and publish's 409 are
  unchanged, their `detail` names the lead in use; no field reads it (§4 No task yet). A drop published less than
  10 minutes ahead reminds nobody (no 15-minute reminder, no DROP_STARTING). **Types and marks:** unchanged (B21h 1,
  B23f 1). **Deploy:** none on their side. /pm tells their PM at the merge — CHANGELOG 0.13.40, B25e report §6 —
  before V14's plan
- [ ] drop-frontend syncs contract 0.13.41 (B33, merged `74a2903`; additive; the shapes their PM confirmed on 5 Dec
  2026 for F77/F78; no contract-request file). **Mini-app, to build:** `Product` / `DropSummary.product` `kind`
  (PRODUCT | KIT) and `items` (`[]`, or 2–12 `{qty, name}`); `GET /drops?kind=product|kit` (the cursor tied to its
  kind: 422 across kinds; old cursors keep paging); `Winner` `kind`, `registeredCount`, `entryFeeSantim` (entry + bid
  fees = `winnerSpentSantim`); `DropSummary.maxSpendSantim` (each drop's own cap, no fixed ETB 168);
  `Config.display` {`launchMode`, `minPlayersToShow`} (false, 50); five new `ProductCategory` values (OTHER's
  picture for an unknown one); a shared read's `X-Server-Time` may give the clock offset, never `GET /config`'s
  (confirmed on staging). **Admin (V14):** `AdminProductCreate` / `AdminProduct` `kind`, `items`; the tightened
  product text rules. **Deploy:** on staging after the owner's redeploy (0025 first). /pm tells their PM at the merge
  (CHANGELOG 0.13.41), before their kits row and launch mode go to staging
- [ ] drop-frontend syncs contract 0.13.42 (B28b, merged `a8c4471`, after B33's 0.13.41; a patch, descriptions only; no
  request answered). **Mini-app:** nothing to build. The API caps request bodies itself wherever it runs (16 KiB;
  128 KiB on admin paths; the webhook keeps its 8 KiB 400): 413 `VALIDATION` before the token, the Idempotency-Key or
  the body is checked, with `detail`, `X-Request-ID`, `X-Server-Time` and CORS (the ingress's 413 has none), then
  the connection closes; a client still sending may see a reset (a lost answer). On staging this replaces 0.13.40's
  "no 16 KiB 413" (row above). **Admin (V14):** 128 KiB on the admin surface, production's admin ingress included
  (was 64 KiB): send product bodies as UTF-8 JSON and any product within `AdminProductCreate`'s limits fits.
  **Types and marks:** unchanged (B21h 1, B23f 1). **Deploy:** none on their side. /pm tells their PM at the merge —
  CHANGELOG 0.13.42, B28b report §1 — before V14's plan
- [ ] drop-frontend syncs contract 0.13.43 (B34a, merged `63d452f`, after B28b's 0.13.42; additive; no contract-request
  file: the shapes went to their PM at B34a's plan gate). **Not types-only** (contract-keeper MAJOR 1):
  `GET /polls/current` is a new user-facing operation (tag `polls`), so their mocks' typecheck fails until an area
  lists it: an alias (e.g. `currentPoll`) with errors `{503: [INTERNAL]}`, a handler (200 `{poll: null}`, and 200
  with a poll), the scenarios `currentPoll:INTERNAL` and `currentPoll:NETWORK` (a read: no LOST); in
  `contract.test.ts` user-facing operations 41 → 42, coded scenarios 230 → 231. **Mini-app:** no screen until
  B34b's 0.13.44 (F81). The read can be wired now: no token, read with the Home's lists (no socket event), nothing
  drawn on `poll: null`; a shared copy may show a poll up to 30 s after its end or a close. **Admin (V14):**
  `POST /admin/polls`, `…/{pollId}/open`, `…/{pollId}/close`, `GET /admin/polls` (ADMIN, OPS); `AdminPollCreate`,
  `AdminPoll`; labels must differ ignoring case, spacing and look-alike forms. **Types and marks:** types gain the
  four admin paths, `Poll`, `PollOption`, `AdminPollCreate`, `AdminPoll`, the `PollId` parameter; marks unchanged.
  **Deploy:** the read answers on staging only after the owner's redeploy with 0026. /pm tells their PM at the
  merge — CHANGELOG 0.13.43, B34a report §1, §4 — before their sync (the owner's yes,
  5 Dec 2026: synced with 0.13.44 at the start of F81)
- [ ] drop-frontend syncs contract 0.13.44 (B34b, merged `2c9ed5b`, after B34a's 0.13.43; additive; no contract-request
  file: the shapes their PM confirmed at B34a's plan gate, unchanged). The owner's yes, 5 Dec 2026 ("Yes, both"):
  0.13.43 and 0.13.44 together at the start of F81. **Not types-only:** `POST /polls/{pollId}/votes` is a new
  user-facing write (tag `polls`, Idempotency-Key): an area with an alias (e.g. `pollVote`), errors `{401:
  [UNAUTHENTICATED], 403: [CONSENT_REQUIRED, FORBIDDEN], 404: [NOT_FOUND], 409: [ALREADY_VOTED], 410: [POLL_CLOSED],
  422: [VALIDATION], 429: [RATE_LIMITED], 503: [INTERNAL]}`, a handler (201 `{poll, choice}`, one vote per user, the
  stored 201 on a replay; the replay print needs the poll id), the 9 coded scenarios, `pollVote:NETWORK` and
  `pollVote:LOST`; in `contract.test.ts` user-facing operations 42 → 43, coded scenarios 231 → 240, LOST 16 → 17, the
  writes-with-a-key list gains the vote, and the "answers outside the contract" test needs a `pollId` in `ids` and a
  `bodyFor` row `{optionId}` (else `/polls//votes`); **the contract's first 410** (check any hand-written status
  list); `ERROR_CODES` gains `ALREADY_VOTED`, `POLL_CLOSED`; every `Me` fixture gains `openPollChoice` (null by
  default). **Mini-app (F81):** the Home's vote section: a guest's tap → sign-in (401); no consent → the rules screen
  (403); 201 → write `poll` over the cached read and `choice` into `Me.openPollChoice`; show a cached choice only
  when its `pollId` is the shown `Poll.id`; 409 → the choice from `Me.openPollChoice` (read `GET /me` if null or for
  another poll); 410 → hide that poll's section at once (final). **Types and marks:** the path, `PollChoice`,
  `Me.openPollChoice`; marks unchanged. **Deploy:** the vote answers on staging only after the owner's redeploy with
  0026, 0027 and this server. /pm tells their PM at the merge — CHANGELOG 0.13.44, B34b report §1, §4 — F81 can build
- [ ] drop-frontend syncs contract 0.13.45 (B36, merged `90177a2`; after B34b's 0.13.44; a patch,
  additive; answers their request 027, the shapes unchanged, the differences in B36 report §4). **Mini-app (F90b):**
  "About the prize", the key facts, highlights (PRODUCT), the kit rows' note, value and picture and "Total value",
  "Start your business" (KIT), "N joined in the last hour" (hidden under launch mode below `minPlayersToShow`),
  `imagesSmall` for the thumbnails, `specs` in the order received; hide each block while empty. **Not types-only:**
  `KitItem` and `AdminProduct` are `additionalProperties: false` and gain members (every kit item mock, the list
  cards' too); `DropDetail.joinedLastHour` and `Product`'s five new members are required (every mock `DropDetail`).
  **Admin (V14):** `AdminProductCreate`'s new members and their 422s. **Deploy:** ship F90b only once staging answers
  0.13.45 (the owner's redeploy with 0028, §3); their 027 → `in-contract` at the merge. /pm tells their PM at the
  merge — CHANGELOG 0.13.45, B36 report §1, §4, §6 — blocks F90b
- [ ] drop-frontend syncs contract 0.13.46 (B37, merged `0e9f8c8`; after B36's 0.13.45; a patch,
  additive; answers their request 028, with the 7 differences in B37 report §4: `category` returns PRODUCTs only, a
  kit only under `kind=kit`; `stats` and `filters` required, null on later pages and on a rare first page whose
  count timed out; half-up average; `filters` `[]` with no winners; a `oneOf` chip entry; the page stays 20).
  **Not types-only:** a 0.13.45 validator refuses 0.13.46 answers, so every mock `GET /winners` 200 gains both
  members; a cursor belongs to its chip (another chip's cursor is 422 `loc: cursor`); `category` + `kind` together is
  422 `loc: [query, kind]`. **Mini-app (F100):** the stats row (hidden while `stats` is null), the chips from
  `filters` (keep showing the URL's chip while `filters` lags), the URL following the chip. **Deploy:** ship F100's
  stats and chips only once staging answers 0.13.46 (the owner's redeploy, §3; no migration); their 028 →
  `in-contract` at the merge. /pm tells their PM at the merge — CHANGELOG 0.13.46, B37 report §1, §4, §7 — blocks
  F100's stats row and chips
- [ ] drop-frontend syncs contract 0.13.47 (B38, on `task/B38` until the owner's merge; after B37's 0.13.46; a patch,
  additive; answers their request 029, with the differences in B38 report §4): `PublicBid` (`GET /drops/{dropId}/bids`)
  gains `resetS` and `clockLeftMs`, both **required and nullable** (029 asked for integers); `resetS` is the clock
  right after the bid, in whole seconds rounded up: the phase's reset, except when the bid didn't move a later
  deadline. Null cases: a drop with a resume from before B21f, bid 1 of a drop the engine didn't start, a broken row.
  **Not types-only:** every mock `PublicBid` gains both members. **Local:** the `make seed` AWARDED drop shows bid 1's
  `clockLeftMs` as null (no engine start). **Deploy:** staging answers 0.13.47 only after the owner's redeploy (§3);
  their 029 → `in-contract` at the merge. /pm tells their PM at the 029 sync — CHANGELOG 0.13.47, B38 report §1, §4,
  §6 — blocks F103's Winner detail clocks
- [ ] drop-frontend's F12e real-backend smoke of the live room over wss: its live client refuses a ticket `url`
  that isn't `wss:` (its security re-review's rule, kept), and `make dev` hands out `ws://localhost:8001/v1/live`;
  it asked for an opt-in localhost cert (filed under its "waiting on drop-backend"), tracked as B27c (proposed,
  `docs/tasks/B27c/spec.md`) — drop-frontend's PM, relayed by /pm, 30 Nov 2026. B27c merged `d121b8d`:
  `DEV_TLS=1 make dev` serves the gateway at `wss://localhost:8001/v1/live`, and `POST /v1/live/ticket` hands out
  `wss://localhost:8001/v1/live?ticket=…`; the API stays `http://localhost:8000`. Trust the dev CA cert `make dev`
  prints (`tools/keys/dev_tls_ca.pem` on the owner's checkout): Node, and Playwright's Node-side requests, by
  `NODE_EXTRA_CA_CERTS`; a page's WebSocket runs in Playwright's browser, which doesn't read it (assumed, not run),
  so `ignoreHTTPSErrors: true` on that context. The leaf (`tools/keys/dev_tls_localhost.pem`, 30 days) is renewed
  at `make dev` 7 days before its end by the same CA (365 days), so nothing is re-trusted; a new CA says "made a new
  CA and leaf (trust the new CA cert)". Nothing goes in a trust store; the CA covers only TLS servers named
  localhost, 127.0.0.1 and ::1 — waits on the owner's stack restarted with `DEV_TLS=1 make dev` (/pm; until then
  it serves `ws://`), then on drop-frontend: F12e opens the room over wss against it. **Done, 30 Nov 2026:** the
  stack runs `DEV_TLS=1` since 12:45, and drop-frontend's F44 (their main `172c7d2`) ran the room end to end over
  wss (§3's B27c row)
- [ ] Where DROP's media lives: the call desk's source store (`MEDIA_HOST`; not publicly readable, the raw upload
  keeps its EXIF and GPS; not the product images' CDN, `WEB_HOST` or `SHARE_HOST`) and where the re-encoded public
  copy is served from (a store port with adapters, or the API behind the ingress, cached ≤ 60 s) — the owner or ops
  (a hosting call), B23f spec Scope 1, B23c security-privacy M6a, CHANGELOG 0.13.30 — blocks B23f's plan; staging runs on render.yaml's placeholder (B28) (staging and production refuse to start without `MEDIA_HOST` set explicitly);
  until then V14 leaves `publicPhotoUrl` out outside dev
- [ ] drop-frontend's hosted origin (render.yaml predicts drop-staging-web.onrender.com for WEB_HOST,
  SHARE_HOST, MEDIA_HOST, CORS_ORIGINS), and that host forwarding /d/<code> to /v1/share/<code> — B28 plan doc
  conflict 2 — blocks share links on staging. **Answered in part, 1 Dec 2026 (drop-frontend's PM, the owner's
  words: "the web deployement will be handled on vercel"):** the mini-app on Vercel, `https://<project>.vercel.app`
  (project name still the owner's), its production alias in WEB_HOST, SHARE_HOST and CORS_ORIGINS (no previews);
  MEDIA_HOST stays a placeholder; drop-frontend's F56 adds the `/d/:code` → `/v1/share/:code` rewrite. Left: the
  project name; the legal-page URLs (TERMS_URL_*, PRIVACY_URL_*); /pm sends drop-frontend the real Render hosts
  for their CSP after the owner's Blueprint step

## 3. Owed runs and the owner's reviews

- [ ] **Its `make gate`: in the 28 Nov `make verify` (the block above); left: the by-hand empty database.** B27b (merged `38af5f5`): `make gate` owed at the owner's word (DRY=1: 20 slow tests in 3 files), base
  `4d0c940` (`make gate DIFF=4d0c940..38af5f5`). Ran instead: `make check` 3,585 passed, `test_b27b_dev_data.py`
  12 passed. Also owed to the owner, by hand: `make dev` on an older dev database and on an empty one (`docker
  compose down -v` in drop-backend only, never a Docker prune); both come up at head and `GET
  /v1/drops?status=upcoming` answers 200; then `make seed-drop` prints two codes — B27b report, criterion 1 —
  before drop-frontend's next smoke on a fresh database. Partly done (28 Nov 2026): drop-frontend's PM restarted
  `make dev` on the owner's existing dev database with B27b's `tools/dev.sh`, the API answered 200 on
  `/v1/config`, and `make seed-drop` printed DR-CG2SX (SCHEDULED, +5 min) and DR-M0D7H (LIVE). Left: the empty
  database case
Gates that were skipped or dropped at the owner's word. Each one is owed before the point it names.

- [x] **The owed-run block, 28 Nov 2026** (the owner, through /pm in the B21a session: "lets run any make test and
  move to other tasks", then "One combined pass"), `make dev` stopped, AC power, on `main` `d1e74db`:
  - **`make verify`**, 21:04–21:50: ruff, format, mypy, contract drift, import-linter, bandit and pip-audit ok;
    pytest 6,351 passed, 5 failed, 1 error, 2 skipped, 5 xfailed (44 min 42 s). Load 35 from 21:05 to 21:10
    (drop-frontend's Playwright e2e on its restarted `make dev`) and some from 21:18 to 21:30 (B21d's `make check`,
    drop-frontend's mock e2e). Re-run alone (load 3–4), 11 of 12 passed: `test_bid_soak.py`'s 500-user run,
    `test_bid_vs_closer.py::test_bid_commits_first_closer_reschedules`,
    `test_bid_wallet_wait.py::test_wallet_chain_never_holds_the_drop`, `test_join_wallet_wait.py`'s `[keys]` case
    (all load) and `test_gateway_live.py::test_lifecycle_messages_forwarded` (its `[closed]` setup: a Redis connect
    timeout). **One real failure**: `test_b23a_winners_api.py::test_winners_are_capped` (fixed in B21d,
    `788b43c`). This run settles every owed `make gate` range since B16 (B16's, B16c's, the thirteen tasks' row, B27b's gate) and B18's
    and B13b's full `make verify`.
  - **`make perf AB=abbbabd`**, 21:52–22:07 (main before B18a's merge, so one A/B over B18a's, B16's, B16c's,
    B16a's, B19a's, B26a's, B20a's, B21a's and B21b's perf rows; ABBA, `ROUNDS=2`; load 4.3, 4.3, 6.9, 6.9 and 3.6
    on the working-only run). The bid path neutral or better: `bid_http_perf` p50 25.9 → 25.3 ms, p95 66.4/52.4 →
    53.9/57.3 ms; `bid_perf.hold_ms` p99 15.3/13.5 → 12.6/12.4 ms; lock waits, the tx, the wallet waits and the close
    latency the same. The fan-out's commit → client latency the same (p95 411/389 → 458/441 ms, under its 1 s). Two
    tests failed only in the working tree's second round, at load 6.9 (the fan-out's 7 bid messages in a second
    against its 6; `test_join_wallet_wait.py`'s tight chain), both ok in its first. **Two findings** (§4 No task
    yet): the gateway's connect-and-snapshot at 5,000 sockets, p50 296/271 → 5,153/5,175 ms and p95 515/467 →
    10,095/10,050 ms (B21a: each socket's session check on the 2 session permits, then its member read); and B20a's
    `test_bid_p99_under_a_join_burst` on its first run: bids during a 300-join burst p99 2,636 ms against its
    1,000 ms guard (every bid and join 201; joins p50 1,153 ms). Numbers in `build/perf.json` and
    `build/bid_join_burst.json`.
  - Not covered: B09l's perf (an older base; before `PAID_BIDDING_ENABLED`), B18's HTTP-stack A/B against
    `26f3677` (before the pilot), B12's load and chaos runs, the K re-measure, and B27b's by-hand `make dev` on an
    empty database.

- [ ] B09l: `make perf AB=main` (not run, on battery, 25 Nov 2026), with B09c's quiet A/B — before
  `PAID_BIDDING_ENABLED`
- [ ] **The full `make verify` ran 28 Nov (the block above); left: the HTTP-stack A/B against `26f3677`.** B18: the full `make verify` (stopped before its pytest step) and `make perf AB=main`, not run at the owner's
  word (25 Nov 2026); the change-scoped gate ran instead, and the three HTTP-stack perf tests once, no A/B (report
  "Gates"). B13b ran no full `make verify` either (its D2), though it changed `tools/gate.py`, which verify runs —
  one full `make verify` on main after B18's, B13b's and B18a's merges before the demo, at the owner's word; the
  HTTP-stack perf tests A/B against `26f3677` before the pilot
- [ ] B18a, the owner's calls on ledger-money MINORs 3 and 4 (report "Reviews", Follow-ups): revoke `drop_app`'s
  INSERT/UPDATE on `free_tokens` in a new migration ("no grant" is code-enforced only; token test helpers then
  write as the migrator); a `usable_free_token` invariant (an unused, unvoided row after 0013); `cancel_refund_missing`'s
  token clause back, scoped to cancels before 0013's `changed_at` — if yes, the revoke with B12e's migration, the two invariants with B12i (same module) — before the pilot (assumed:
  the report names no point)
- [ ] B18a, before its first production deploy: `SELECT count(*) FROM free_tokens` = 0 (the report's and CSV's
  zeros then hide no past); deploy the code with or before 0013, the old worker and engine stopped first (0013's
  docstring) — into `docs/runbooks/` with the owner's runbook review (B12 criterion 3 below)
- [ ] B13b: the owner's calls that hold its merge (report "Reviews", Follow-ups 1; chain mode doesn't merge with a
  MAJOR open): widen the perf paths to the bid transaction's code (drops, wallet, limits, flags, free_tokens, users,
  `shared/db.py`, outbox, idempotency: concurrency-clock MAJOR 3); a `uv.lock` change runs every perf test (MAJOR
  5's other half); criterion 3 (B09l took 26.5 min under load 4–8, not ~15): cut the route rule's helper symbols
  (−22 files, −427 tests on B09l, and the tests that bid through `post_bid`) or keep them (left with the
  owner at B13e's plan gate: D3, 26 Nov 2026) — before the first task that changes that code with no perf path in its diff.
  B16d (new `users` code only, quoted in its report): **kept** for B16d, the owner, 27 Nov 2026; **kept** for B16e
  (the owner's standing approval, 27 Nov 2026: two new `users` statements, a `FOR UPDATE` and the handle's UPDATE,
  none on the bid path, quoted in its report §4); **kept** for B19b (the owner's standing approval, 27 Nov 2026, its
  D4: `app/modules/public_log` only, no perf path, quoted in its report §4); **kept** for B24 (the owner's standing
  approval, 27 Nov 2026, its P8: the ledger's read statement and page dataclass in `app/modules/wallet` only,
  nothing `debit`, `credit`, `spend` or `lock_wallet` run, quoted in its report §4); **kept** for B23e (the owner's
  standing approval, 27 Nov 2026, as /pm merged it, 28 Nov 2026: one re-export of the existing `get_public_by_code`
  in `app/modules/drops/interface.py` and a docstring in `drops/service.py`, nothing the bid transaction runs; its
  report §4 says no perf path changed but doesn't quote MAJOR 3); B21e changed `app/shared/idempotency.py` (which the
  join imports) but not `lock_key`'s code (its docstring only; the new `lock_key_nowait` beside it), the users and
  limits routers take the key before their row, and nothing the bid transaction runs changed; its report §5 says no
  perf path changed
- [ ] B13d D2's cost, the owner's to revisit: with `BID_TABLES` widened by review M1 (22 tables), nearly every
  migration on a core table runs every perf test (~15–20 min, `make perf AB=main`, at the owner's yes in chain
  mode); B16's 0014 (`users`) is the first: `make gate DRY=1` selected ~1,854 of 1,899 slow tests and every perf
  test, not run (the B16 row below) — B13d report Follow-ups 2 — accepted for B19a's 0015 (`drops`, `products`)
  at its plan gate (27 Nov 2026, "Yes, run it"), the run then deferred (B19a's row below); the owner's again at
  the next migration on a core table. B26a's 0016 (`drops`): every perf test, owed (the B26a perf row); B20b's 0018
  (`users`): every perf test, owed (the B20b perf row)
- [ ] B13b: the owner's calls on the perf trigger's minors (report "Reviews", Follow-ups 1): the reconcile's files
  (MINOR 7) and the outbox relay (MINOR 8) as perf paths; changed perf tests and perf helpers run (MINOR 6); a
  cross-session lock in `build/` for verify, gate, perf, load and chaos (Q3); optionally, perf's walk cut at
  `tests._api` → `app.entrypoints.api` — the report names no point
- [ ] B13b: `.claude/agents/project-lead.md:37–39` still says "`make verify` takes about 30 minutes … Both are
  required before a report", stale since `make gate` — the owner's wording (report "Not reworded", Follow-ups 4);
  until then the lead plans by the GATES line and CLAUDE.md
- [ ] B12: one `make chaos` run on the final checks (5d34b41 made `Run.check` stricter after the recorded
  run at 75cdc50) — before launch
- [ ] B12 criterion 3: the owner's review of `docs/runbooks/` — before launch. It takes the deploy notes the rows
  below send there (B18a's 0013, B19a's 0015, B26a's 0016: 0016 refuses while a drop is LIVE or PAUSED, both ways,
  so apply it between drops, then deploy the server; B23e's share host: its DNS and TLS and the ingress's share
  server first, then the API's template (the staging row below); B23d's 0017: migrate, then the server
  (`confirmed_at`'s DB-clock default covers the window); its downgrade refuses once a typed name was purged, and
  after a downgrade typed names are no longer purged (0017's docstring says what to do))
  On Render: in docs/runbooks/render-staging.md (B28). Stays open until the owner's first staging deploy. And render-staging.md itself (0017's rule is in its step 4).
- [ ] B12: load runs at size, dropped 25 Nov 2026 to save time: S3 (criteria 4b, 4c and D9's audit-lock
  decision), S4 (B12f: at size, then a batched cancel only if it misses the bound), S2, K; S1 and S2 need a Linux host for 20,000 viewers — before launch
- [ ] B12: the owner's call on the 200 bids/s target (one drop tops out near 185 bids/s on the laptop, report
  "Gap plan") — before launch
- [ ] B21a: the capacity knee (B12 scenario K) re-measured with lobby connections (outsiders) and room players, the
  load harness's viewers on session tickets first (§4 No task yet), with the connect-cost row — B21 spec, plan §8,
  B21a report §5 — before the pilot (B12's own K is owed before launch)
- [ ] Safer play decided again (limits, breaks, self-exclusion, reality check: `SAFER_PLAY_ENABLED`, request
  015) — plan O20, P5, ADR-021 Decision 5 (B20d's and B20e's guards refuse paid play in production while it is off:
  B20d the join and the bid, B20e top-ups). Before it is turned on, the reality check (O19, request 015) and the
  safer-play `/config` keys (a contract patch) are built, else turning it on lifts the guards with no reality check; turning it off again once people played with
  it on is the owner's call, running breaks and self-exclusions then unhonoured (ADR-021 Decision 6, B17a D4) —
  before real money (`PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` in production), or sooner if Ethio Telecom asks
- [ ] **B20e before any production deploy with `TOPUP_ENABLED` on** (the owner, 29 Nov 2026, B20c plan D3; B20d
  plan D6). B20d (merged `de303dc`) holds ADR-021 §4's property for the paid join and the bid: a production process
  (any deployment not known to be dev, test or staging) with `SAFER_PLAY_ENABLED` off answers them 409 `FLAG_OFF`,
  whatever the flag rows say (`docs/runbooks/paid-flags.md`). No new top-up is guarded until B20e, and a paid
  webhook's credit-or-park is the owner's money decision (B20e scope 3); `TOPUP_ENABLED` stays OFF (phase 2) — B20c
  security-privacy MINOR 1, B20d report §6 — before `TOPUP_ENABLED` in production
- [ ] A real age check (telebirr KYC or another), covering the accounts that only ticked 18+, before
  `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` go on in production — ADR-018 Decision 8 (B17 D4: written down, not
  enforced; no code stops it, so it rests with whoever switches the flags, the migrator, ADR-009) — before real money
- [ ] CLAUDE.md's wording, the owner's to approve: rule 11's copy "Verified · number hidden" (drop-frontend's rule 9)
  — B17 report, joint plan §7 — before the demo (rule 5's replay exception: approved and applied by B16, `5e2e396`).
  B20b's two, the owner's: the PRD's Joining row sentence as proposed ("The first join asks once that entry fees
  aren't refunded"; the tick's own copy is drop-frontend's, O26–O30), and optionally rule 3's "the user's row only
  NOWAIT under the drop (B20a, B20b)" — B20b report §7, plan §8 conflict 2 — before the demo (assumed). B22a's, the
  owner's (optional): the PRD's notice table (Outbid as a push; Joined and Limit near in-app) against the
  contract's eight `Notification.type` values. B22a followed the contract (plan §4 conflict 3, TDD v1.2 §0) —
  before the demo (assumed). B22c's, the owner's: PRD §5.4's reminder rows (15 min push + SMS "opt-in", 1 min push,
  "Top up now" in the copy) and its join line "We'll remind you 15 min and 1 min before" against O21 and D1–D3 as
  built (one SMS at T−15 following `smsReminders`, no 1-minute push, "Open DROP to be ready"; TDD §2.4 updated) —
  B22c plan §6 C1, C2 — before the demo (assumed). B21f's, the owner's: rule 2 → "A bid's time is the database
  clock, never earlier than the drop's time floor (`drops.time_floor_at`: its latest start, bid, pause or resume):
  `core.clock.bid_now` (B15, B21f, ADR-002)." — B21f report §8.3 — before the demo (assumed)
- [ ] B16 D1 (how a telebirr login links to a phone account) and D4 (the ETB 1,000 balance cap, and with it B16a's
  sign-up amount `SIGNUP_TEST_CREDIT_SANTIM`, ETB 1,000 = the cap by default): the owner's call — plan O11, P4, B16a
  report Follow-ups — after the demo (M2); D1 before telebirr login is built (phase 2)
- [x] **Ran 28 Nov 2026 (the block above): the gate inside `make verify`, perf inside `AB=abbbabd`, neutral.** B16: `make gate` and `make perf AB=main`, **owed at the owner's word** ("lets step testing and move to other
  process to end it", 26 Nov 2026; on battery, perf refuses there): B16 merged without them (`f42f3b7`). `make gate
  DRY=1` on `6f1b6b8`: ~1,854 of 1,899 slow tests (0014 on `users` and `auth_sessions`, B13d D2) and all 18 perf
  tests (`api.py`, the migration), ~15 min then ~15–20 min on AC power, alone on the machine. B16's slow set ran
  once on `c106803` (276 of 278, on battery); the two fixes in `b9b60c2` (`otp.py`'s replay audit key, a test's
  caps) are both in `tests/integration/test_otp_api.py`, re-run green on `f2c6d5b` (53 passed, /pm at the owner's
  word, 26 Nov 2026). Run on `main` with `make gate DIFF=823d7aa..f42f3b7` and `make perf AB=823d7aa` (main before
  B16's merge) — before the demo at the latest
- [ ] B16 security-privacy MAJOR 1's residual, **accepted by the owner until before real money** (26 Nov 2026): a
  stranger with many networks can still lock a number (O10) or hold it at the per-number ceiling; one behind the
  owner's carrier-NAT address shares the owner's counts; the full fixes (tries counted per network, or a verify
  bound to its request) change O10 or ADR-018 D3 — ADR-018 "As built" 3, B16 report Follow-ups — before real money
- [ ] The OTP SMS text in Amharic and Afaan Oromo (`app/core/otp.py`), and B22c's 15-minute reminder in Amharic
  (`app/core/notices.py`, plan D3's draft), for the owner and drop-frontend to check; with them the notices'
  Amharic lengths (B16b plan D7, report §6: 9–65 characters before the product name, so most notices go out as 2
  parts with a real product name, each billed; CLAIM_UNREACHABLE_LINE, 65 + the support number, always 2; English
  REMINDER_1M's em dash sends it as UCS-2, 70 a part): shorten them or accept 2 parts, at M6's copy review — B16
  report Follow-ups, B16b report §6 — before a non-English code SMS goes out through B16b (`make sms-test
  LOCALE=am|om`, B16b's test-send row) or a non-English reminder SMS
- [ ] B21d (merged `788b43c`): `make gate` owed at the owner's word (27 Nov 2026: no `make gate` / `make perf` /
  `make verify` for now). Expected "perf: no perf path changed" (`app/modules/invariants`, tests and docs, no
  migration, none of B13b MAJOR 3's bid-transaction files); not counted (`make gate DRY=1` not run). `make gate
  DIFF=788b43c^1..788b43c` (`c6e974d..788b43c`), or inside the combined range `make gate DIFF=c6e974d..d6a4d4b`, or
  `c6e974d..d0ecb7e` with B21i's (the same `app/modules/invariants`). Ran instead, on `f8e4aaa`: `make check` 3,862 passed; `test_b15_clock_step.py` + `test_invariants.py` + `test_b23a_winners_api.py` 85 passed; the
  criterion 1 test red on main's `service.py`. `tests/_db.py` changed (`insert_user`'s counter), so the gate's
  selection is wide: every slow test that imports it. An earlier `make check` (3,858 on `c4f8d9c`, ~21:18–21:20)
  overlapped the owed-run block — the block's row already names it — before the next gate that selects
  `app/modules/invariants`
- [ ] B20b (merged `a0a77ab`): `make gate` owed at the owner's word (27 Nov 2026; /pm, 28 Nov 2026). `make
  gate DRY=1` on `a3d021d`: 32 changed paths, 154 of 160 slow files, 2,543 of 2,564 slow tests (0018 on `users`,
  B13d: every module naming it), 19 perf tests (the perf row below). One run covers B21d's row too, and B21g's,
  B22a's, B21c's and B22c's: `make gate DIFF=c6e974d..d6a4d4b`, ~30+ min, AC power, `make dev` stopped, alone;
  B20b alone: `make gate DIFF=a0a77ab^1..a0a77ab`. The helpers tick their accounts by default
  (`consented_session`, `make_bidders`), so the other slow files should keep their joins' meaning; only this run
  shows it. Ran instead: `make check` 3,864 passed on `1aa1c80`; 93 + 201 slow tests (the three failures fixed in
  `a3323c8` and `a3d021d`) — B20b report §3, §5 — before the demo at the latest (assumed, as B21d's; the report
  names no point)
- [ ] B21g (merged `9fd3bc7`): `make gate` owed at the owner's word. `make gate DRY=1` on `a1544d2` (the report's
  edit uncommitted): 12 changed paths, 11 of 160 slow files, 249 of 2,564 slow tests, 19 perf tests (the B20b and
  B21g perf row below). Run so far: 3 of those 11 slow files (`test_gateway_sessions.py`,
  `test_admin_sessions_revoke.py`, `test_no_pii_in_logs.py`), and `test_live_reads.py`, which the gate doesn't
  select; `test_gateway_live.py`, `test_gateway_feed.py`, `test_live_ticket_api.py` 45 passed, 1 failed (the engine
  race, §4 No task yet). Not run: `test_b08_responses_match_contract.py`, `tests/ingress/test_ingress.py`,
  `test_config_api.py`, `test_gateway_feed.py`, `test_gateway_live.py`, `test_live_ticket_api.py` (as the gate
  runs them), `tests/meta/test_b13_gate.py`, `test_gates_catch_violations.py`. One run covers B21d's, B20b's,
  B22a's, B21c's and B22c's gate rows too: `make gate DIFF=c6e974d..d6a4d4b`; B21g alone: `make gate
  DIFF=9fd3bc7^1..9fd3bc7`. A replayed range refuses its perf step, so the A/B below stays its own run, after this
  gate and never beside it — B21g report §3, §8 — before the demo, as B20b's row
- [ ] B22a (merged `6cd6c49`): `make gate` owed at the owner's word (27 Nov 2026: only `make check`, the
  migration test and the new test files ran). `make gate DRY=1` on `8b0d060`, before the review fixes and before
  B21g was merged in: 34 changed paths, 144 of 163 slow files, 2,348 of 2,622 slow tests. The reach is wide
  because most rigs call `/v1/me`, whose `MeOut` gained a field, and `app/modules/notifications` names 0019's
  tables. The dry run printed "perf: no perf path changed". Ran instead: `make check` 3,947 passed on `ac053ad`;
  slow batches of 172 (1 failure, fixed in `4d59503`), 138 and 241, all on battery. One run covers B21d's, B20b's,
  B21g's, B21c's and B22c's too: `make gate DIFF=c6e974d..d6a4d4b`. B22a alone: `make gate DIFF=6cd6c49^1..6cd6c49`.
  Either takes about 30 min or more, on AC power, with `make dev` stopped and nothing else running, before the
  B20b + B21g A/B and never beside B21c's runs. No perf row: the OUTBID pass reads `drops`, `bids` and
  `registrations` without locks every 5 s beside a running drop. That this is harmless is reasoned, not measured
  — B22a report §3, §5 — before the demo, as B20b's and B21g's rows
- [ ] B21c (merged `e1ad723`): `make gate` and `make perf AB=main` owed at the owner's word (27 Nov 2026: no `make
  gate` / `make perf` / `make verify` for now). `make gate DRY=1` on `7bbe802`: 18 changed paths, 81 of 165 slow
  files, 1,181 of 2,640 slow tests, 19 perf tests. Gate: `make gate DIFF=e1ad723^1..e1ad723`, or inside the combined
  range `make gate DIFF=c6e974d..d6a4d4b`, which covers B21d's, B20b's, B21g's, B22a's and B22c's rows too. Perf,
  required (the bid path, B13; spec criterion 3): the 19 perf tests; quote `test_bid_tx_p95_under_5ms_at_200_per_s`
  and `test_bid_http_p95_reported`, within the noise of main (`test_bid_perf.py`'s bids now carry production's 3 s
  ceiling, so the A/B times the bounded path). Either the B20b + B21g row's `make perf AB=788b43c` run on main after
  `e1ad723` (neutral closes all three) or `make perf AB=e1ad723^1` (`6faea24`, B21c alone). Ran instead: `make check`
  3,950 passed on `2ecf4c8`; the bid slow files 97 passed on `42d7fbc` (load 4–11: no timing judged). AC power, `make
  dev` stopped, alone, after the gate rows above and never beside them — B21c report §3, §5 — before the demo
  (assumed, as B20b's)
- [ ] B22c (merged `7aca598`): `make gate` owed at the owner's word (`make check` and the changed test files
  only). `make gate DRY=1` on `4d7a04b`: 17 changed paths, 35 of 164 slow files, 299 of 2,642 slow tests (the
  notifications and inbox files, `tests/concurrency/test_inbox_races.py`, `test_claim_concurrency.py`, the contract
  files reaching `notifications.interface`), "perf: no perf path changed" (`app/modules/limits` not edited). Ran
  instead: `make check`, `test_reminders.py`, `test_inbox_notices.py`, `test_inbox_api.py`, `test_notifications.py`
  (report §3). B22c alone: `make gate DIFF=7aca598^1..7aca598`, or inside the combined range `make gate
  DIFF=c6e974d..d6a4d4b`; AC power, `make dev` stopped, never beside a perf run — B22c report §3 — before the demo,
  as B22a's row
- [ ] **B21f** (merged `8dfaf28`): `make gate` and `make perf AB=main` owed at the owner's word (27 Nov 2026).
  - **Selection:** `make gate DRY=1` on `eedcba8` picked 137 of 166 slow files, 2,347 of 2,656 slow tests (0020 names
    `drops`, B13d).
  - **Gate command:** `make gate DIFF=8dfaf28^1..8dfaf28` (`776fef2..8dfaf28`), or the combined `make gate
    DIFF=c6e974d..d6a4d4b`, which covers B21d's, B20b's, B21g's, B22a's, B21c's and B22c's rows too.
  - **Perf is required, every perf test:** 0020 is on a bid-transaction table (B13d), and lifecycle and bids are
    perf paths. Quote `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported` (criterion 4).
    Expected neutral; not measured.
  - **Reusing the A/B:** the B20b + B21g row's `make perf AB=788b43c` on main after `8dfaf28` measures B21f
    too, and a neutral result closes all four rows. Otherwise run `make perf AB=776fef2` (`8dfaf28^1`).
  - **Conditions:** AC power, `make dev` stopped, alone, after the gate — B21f report §3, §5 — before the demo
    (assumed).
- [ ] **B21e** (merged `d6a4d4b`): `make gate` owed at the owner's word (27 Nov 2026). Selection (`make gate DRY=1` on
  `0bac28a`): 20 changed paths, 146 of 166 slow files, 2,377 of 2,671 slow tests (wide: `app/shared/idempotency.py`
  and the routers reach most slow tests through `ApiRig` / `PayRig`); "perf: no perf path changed". Run as
  `make gate DIFF=d6a4d4b^1..d6a4d4b`, or within the combined `make gate DIFF=c6e974d..d6a4d4b` (B21d, B20b, B21g,
  B22a, B21c, B22c, B21f, B21e). Ran instead: see B21e's §1 row. Conditions: AC power, `make dev` stopped, alone,
  never beside a perf run — B21e report §3, §5 — before the demo
- [ ] **B21i** (merged `d0ecb7e`): `make gate` owed at the owner's word (27 Nov 2026).
  - **Selection:** not counted (`make gate DRY=1` not run). Expected small (assumed): `app/modules/invariants` and
    three test files, no migration, no shared test helper. Expected "perf: no perf path changed" (B13).
  - **Gate command:** `make gate DIFF=d0ecb7e^1..d0ecb7e`, or the combined `make gate
    DIFF=c6e974d..d0ecb7e`. The combined range also covers the rows from B21d's to B21e's, since their
    `c6e974d..d6a4d4b` lies inside it.
  - **Ran instead:** see B21i's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B21i report §3 — before the demo
    (assumed, as B21d's).
- [ ] **B20c** (merged `36af30a`): `make gate` and `make perf AB=main` owed at the owner's word (27 Nov 2026).
  - **Selection:** not counted (`make gate DRY=1` not run). Expected wide: `tests/_api.py`'s `api_settings` changed,
    so most slow tests are reached through `ApiRig` (as B21e's 146 of 166 files). Perf paths changed
    (`app/modules/bids`, `app/modules/registrations`); no migration.
  - **Gate command:** `make gate DIFF=36af30a^1..36af30a`, or the combined `make gate DIFF=c6e974d..36af30a` (which
    also covers the rows from B21d's to B21i's).
  - **Perf is required** (the bid and join paths, B13): the perf tests the change reaches. Quote
    `test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported` and `test_join_wallet_wait.py`. It is
    Python only, with no statement or round trip added or removed on either path. Expected neutral, not measured.
    `test_bid_perf.py` builds `BidCommand` with the default (on), so it times the on path; phase 1 runs off on the
    same SQL (security-privacy NIT 5). The B20b + B21g row's `make perf AB=788b43c` on main after `36af30a` measures
    B20c too (a neutral result closes this row); otherwise `make perf AB=36af30a^1`.
  - **Ran instead:** see B20c's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, gate first and perf after, never side by side — B20c report
    §3, §5 — before the demo (assumed, as B21c's)
- [ ] **B20d** (merged `de303dc`): `make gate` and `make perf AB=main` owed at the owner's word (27 Nov 2026).
  - **Selection:** not counted (`make gate DRY=1` not run). Expected wide: `app/shared/config.py` is imported by
    most modules and the rigs. Perf paths changed (`app/modules/bids`, `app/modules/registrations`,
    `app/entrypoints/api.py`'s lifespan); no migration.
  - **Gate command:** `make gate DIFF=de303dc^1..de303dc`, or the combined `make gate DIFF=c6e974d..de303dc` (which
    also covers the rows from B21d's to B20c's).
  - **Perf is required** (the bid and join paths, the HTTP stack, B13). Quote `test_bid_tx_p95_under_5ms_at_200_per_s`,
    `test_bid_http_p95_reported` and `test_join_wallet_wait.py`. Each request adds one settings read and two
    boolean checks per path (the pre-check and the spend site); no SQL, statement, lock or round trip
    (`test_bid_round_trips.py` passed); the start-up line runs once. Expected neutral, not measured.
    `test_bid_perf.py`'s `BidCommand` takes the default (allowed, D8). The B20b + B21g row's `make perf AB=788b43c`
    on main after `de303dc` measures B20d too (a neutral result closes this row); otherwise `make perf AB=de303dc^1`.
  - **Ran instead:** B20d's report §3.
  - **Conditions:** AC power, `make dev` stopped, alone, gate first and perf after, never side by side — B20d report
    §3, §5 — before the demo (assumed, as B20c's)
- [ ] **B22b** (merged `6f05447`): `make gate` owed at the owner's word (27 Nov 2026).
  - **Selection:** `make gate DRY=1` on `92277f5`'s tree (27 changed paths): 140 of 170 slow files, 2,235 of 2,743
    slow tests. Wide because most rigs call `/v1/me` through `tests._api.ApiRig`, so `app/modules/users/router.py`
    reaches them (and `public_log`'s `gross_spend` moved to `app/core/fees.py`). "perf: no perf path changed"; no
    migration.
  - **Gate command:** `make gate DIFF=6f05447^1..6f05447`, or the combined `make gate DIFF=c6e974d..6f05447` (which
    also covers the rows from B21d's to B20d's).
  - **No perf row:** no perf path (the route sits in the users router; `api.py`, `app/modules/registrations` and
    `app/modules/lifecycle` code are unchanged, only two READMEs there). The read scans `registrations` by user
    without a lock (plan D8; the index: B22e's 0021, `ee72fc5`). That this is harmless beside a running drop is reasoned, not
    measured.
  - **Ran instead:** see B22b's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22b report §3, §5 — before the
    demo (assumed, as B22a's)
- [ ] **B21h** part A (merged `cda591f`): `make gate` owed at the owner's word (27 Nov 2026).
  - **Selection:** `make gate DRY=1` on `3e6b488`'s tree (9 changed paths): 27 of 170 slow files, 225 of 2,754
    slow tests (the three changed slow files and the 24 slow contract files every `contracts/openapi.yaml` change
    reaches). "perf: no perf path changed"; no migration.
  - **Gate command:** `make gate DIFF=cda591f^1..cda591f`, or the combined `make gate DIFF=c6e974d..cda591f` (which
    also covers the rows from B21d's to B22b's).
  - **No perf row:** no perf path (no file under `app/` changed; tests and contracts only).
  - **Ran instead:** see B21h's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B21h report §3, §5 — before the
    demo (assumed, as B22b's)
- [ ] **B22d** part 1 (merged `1cfb168`): `make gate` owed at the owner's word (27 Nov 2026).
  - **Selection:** `make gate DRY=1` on `02ad991`'s tree: 140 of 171 slow files, 2,275 of 2,787 slow tests. Wide
    because most rigs call `/v1/me` (`app/modules/users/router.py` reaches them). "perf: no perf path changed";
    no migration.
  - **Gate command:** `make gate DIFF=1cfb168^1..1cfb168`, or the combined `make gate DIFF=c6e974d..1cfb168`
    (which also covers the rows from B21d's to B21h's).
  - **No perf row:** no perf path (users, claims, auth's deps and interface, `core/phone.py`, contracts; no
    `api.py`, bids, registrations, lifecycle or live code). `pendingClaim` adds one unlocked read of `awards` by
    winner to `GET /me` (no index: weighed in B22e, not built, §4 No task yet); harmless at launch size is assumed, not measured.
  - **Ran instead:** see B22d's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22d report §3, §5 — before
    the demo (assumed, as B21h's)
- [ ] **B27c** (merged `d121b8d`): `make gate` owed at the owner's word (27 Nov 2026). Its room proof by hand is
  **done** (drop-frontend's F44, below).
  - **Selection:** `make gate DRY=1` on `1f6c738`'s tree (9 changed paths): 2 of 171 slow files, 8 slow tests
    (`tests/meta/test_b13_gate.py` [3], `tests/meta/test_gates_catch_violations.py` [5], reached through `tools/`).
    "perf: no perf path changed"; no migration.
  - **Gate command:** `make gate DIFF=d121b8d^1..d121b8d`, or the combined `make gate DIFF=c6e974d..d121b8d` (which also
    covers the rows from B21d's to B22d's). AC power, `make dev` stopped, alone, never beside a perf run.
  - **No perf row:** no perf path (`tools/`, unit tests, README, CLAUDE.md; nothing under `app/`).
  - **Ran instead:** see B27c's §1 row.
  - **By hand (D3 = A, criterion 4):** at the restart F12e needs (`DEV_TLS=1 make dev` on the owner's stack, /pm's),
    then `make seed-drop`: `POST /v1/live/ticket`'s `url` starts `wss://localhost:8001/`, a client trusting
    `tools/keys/dev_tls_ca.pem` gets the room's first frame (drop-frontend's F12e smoke counts), plain `make dev`
    unchanged. Proven in the task on free ports against the real gateway app with fake resources (report §3) —
    B27c report §3, criterion 4 — before the demo (assumed, as B22d's)
  - **Done, 30 Nov 2026 (drop-frontend's F44, their main `172c7d2`, relayed by their PM):** on this stack at main
    `3b4d352` with `DEV_TLS=1` (the CA made 12:45), `make seed-drop`, then their smoke at ~13:07 EAT: 24 passed, 2
    skipped by their own conditions. The room's context took `wss://localhost:8001` trusting only
    `tools/keys/dev_tls_ca.pem`; the snapshot's phase from `kind`; three bids tapped in the room, a rival's by API
    reached it; a socket cut (a pass-through route's 4000: Chromium's offline mode keeps a WebSocket open) and the
    fresh snapshot on reconnect; the drop closed on the server's clock, the result, one CLAIM_UPDATE row. Plain
    `ws://` `make dev` not re-run here (its branch read, not run, on their side)
- [ ] **B22f** (merged `a9e0d75`): `make gate` owed at the owner's word (27 Nov 2026).
  - **Selection:** `make gate DRY=1` on `984aae1`'s tree: 136 of 172 slow files, 2,217 of 2,803 slow tests. Wide
    because `app/modules/auth/signup.py` and `app/modules/admin/users_router.py` reach every rig that calls the
    API. "perf: no perf path changed"; no migration.
  - **Gate command:** `make gate DIFF=a9e0d75^1..a9e0d75`, or the combined `make gate DIFF=c6e974d..a9e0d75`
    (which also covers the rows from B21d's to B22d's and B27c's).
  - **No perf row:** no perf path (notifications, claims, auth's sign-up, the admin users router, contracts; no
    `api.py`, bids, registrations, lifecycle or live code). The insert waits on no bid-path lock
    (`test_claim_and_credit_rows_never_wait_on_the_bid_path`); its cost on a claim or a credit isn't measured.
  - **Ran instead:** see B22f's §1 row (the reached suites stopped at ~30 %, all passing).
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22f report §3, §5 — before
    the demo (assumed, as B22d's)
- [ ] **B26b** (merged `b85a3b8`): `make gate` owed at the owner's word (27 and 30 Nov 2026).
  - **Selection:** `make gate DRY=1` on `9425aa0`'s tree: 114 of 172 slow files, 1,959 of 2,810 slow tests (wide:
    `tests/_drops.py`'s `insert_drop` and `app/modules/drops/service.py` reach most rigs); no migration; perf
    paths `app/modules/live/{lobby,messages,snapshot}.py`, 19 perf tests (the row below).
  - **Gate command:** `make gate DIFF=b85a3b8^1..b85a3b8`, or the combined `make gate DIFF=c6e974d..b85a3b8`
    (which also covers the rows from B21d's to B22f's and B27c's).
  - **Ran instead:** see B26b's §1 row (the five slow files 138 passed on `284d6f1`, not re-run after `3b533a9` /
    `1530203`; `test_admin_drops_api.py` and `test_b26_migration.py` got only comment edits and were not run).
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B26b report §3, §5 — before
    the demo (assumed, as B22f's)
- [ ] **B26b** (merged `b85a3b8`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026: features and
  integration first, perf and hardening later): the gateway's snapshot and lobby (`app/modules/live`), 19 perf
  tests. Expected neutral (the kinds are read once per snapshot read from the row's jsonb, one tuple index per
  lobby build, five short strings more per snapshot); not measured (on battery). **Reusing the A/B:** the quiet
  slot's `make perf AB=788b43c` on main after `b85a3b8` measures B26b too, and a neutral result closes this row.
  Otherwise run `make perf AB=f2e9fb6` (`b85a3b8^1`, B26b alone). AC power, `make dev` stopped, alone, after the
  gate — B26b report §5 — before the demo (assumed)
- [ ] **B22e** (merged `ee72fc5`): `make gate` owed at the owner's word (30 Nov 2026).
  - **Selection:** `make gate DRY=1` on `9ed18eb`'s tree (29 changed paths): 169 of 174 slow files, 2,814 of
    2,831 slow tests. Wide because `app/modules/users/router.py` reaches every rig that calls `/v1/me`, and 0021
    names `drops`, `registrations` and `users`. Perf path: `migrations/versions/0021_me_stats.py` (the row below).
    Not re-printed after `2c7b88a`.
  - **Gate command:** `make gate DIFF=ee72fc5^1..ee72fc5`, or the combined `make gate DIFF=c6e974d..ee72fc5`
    (which also covers the rows from B21d's to B26b's and B27c's).
  - **Ran instead:** see B22e's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22e report §3, §5 — before
    the demo (assumed, as B26b's)
- [ ] **B22e** (merged `ee72fc5`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026): 0021 is a
  migration on `registrations`, a bid-transaction table (B13d: every perf test, 19). It must show:
  - `test_bid_perf` (`test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported`): the bid's p95
    transaction time and drop-row hold in line with main; its UPDATEs of `bids_used` / `spent_santim` stay HOT
    (neither indexed column changes; ideally the HOT share of `registrations` updates recorded);
  - `test_engine_close_latency`: unchanged (`awards` has no new index);
  - `test_join_wallet_wait`: the drop-hold bound still met;
  - `test_bid_p99_under_a_join_burst`'s `join_ms` on each side (300 paid joins of 1,000 santim, written to
    `build/bid_join_burst.json` and gathered into `build/perf.json`; outcomes asserted, no time bound; its bid
    guard failed on 28 Nov, §4 No task yet): the nearest number to a paid join's cost (concurrency MINOR-2);
  - the rest in line with main. The perf tables are small and cached, so the join's extra index entries will
    look smaller than at launch size.
  - **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main after `ee72fc5` measures B22e too, and a
    neutral result closes this row. Otherwise `make perf AB=3b4d352` (`ee72fc5^1`, B22e alone). AC power,
    `make dev` stopped, alone, after the gate — B22e report §5 — before the demo (assumed, as B26b's)
- [ ] **B16b** (merged `1d7fe15`): `make gate` owed at the owner's word (27 Nov 2026: `make check` and the changed
  tests for now).
  - **Selection:** `make gate DRY=1` on `b869d68` (38 changed paths): 145 of 173 slow files, 2,313 of 2,813 slow
    tests. Wide because `app/shared/config.py`, `app/core/otp.py`, `app/modules/auth/otp.py` and
    `app/entrypoints/worker.py` reach every test that logs in by phone. No migration.
  - **Gate command:** `make gate DIFF=1d7fe15^1..1d7fe15`, or the combined `make gate DIFF=c6e974d..1d7fe15`
    (which also covers the rows from B21d's to B22e's and B27c's).
  - **Ran instead:** see B16b's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B16b report §3 — before the demo
    (assumed, as B22e's)
- [ ] **B16b** (merged `1d7fe15`): `make perf AB=main` owed at the owner's word: `app/shared/ratelimit.py` gained
  `RateLimiter.release` (the review's m2), which no hot path calls; the 6 perf tests the HTTP stack reaches
  (`test_b09d_flood.py` ×2, `test_bid_perf.py`, …) — B16b report §3, §6 — with the gate above, AB=1d7fe15^1
- [ ] **B16b** (merged `1d7fe15`): the owner's real test send, never run by Claude. **English done, 30 Nov 2026:**
  the owner ran `make sms-test STATUS_AFTER=20` and the SMS arrived ("it works it sends the message"; the status
  line's value not recorded). Left: `LOCALE=am` and `om`, a Safaricom `07…` number. The row as written:
  `make sms-test STATUS_AFTER=20`
  in the main checkout (the `.env` already holds the token, `AFROMESSAGE_SENDER=AfroMessage` and the identifier;
  `SMS_MODE` stays `sink`; the tool needs no budget). Per locale (`LOCALE=en`, `am`, `om`): the From name, the text
  and the last line `@<WEB_HOST> #<code>` (WebOTP); the `to` format AfroMessage accepts; one Safaricom `07…` number
  if there is one (`docs/sms-providers.md`: is +2517 delivered?); the status lookup's `DELIVRD` and parts. Each
  send spends balance; "refused" with `http_status=401` in the log line is a wrong or inactive token — B16b report
  §5, plan §7 — before a hosted phone demo (staging with `SMS_MODE=afromessage`)
- [ ] **B16b security-privacy M1's residual, the owner's call:** one source sending codes to many fresh numbers
  (720 an hour from one IPv4 at the per-IP limit, more from a /48 or several hosts) can spend the hourly login
  window, and then nobody gets a code until it opens (alerted: Sentry "sms budget spent: login" once per spell).
  AfroMessage's daily plan cap does the same without the budget. The fix: a share of the window per source network
  (an IPv4 address, an IPv6 /64 and /48), counted when a code is about to be sent; it can refuse users behind one
  carrier-NAT address at a busy hour, so its size is the owner's — B16b report §4, ADR-018 "As built · B16b" 3 —
  before launch (with B16's MAJOR 1 residual, "before real money")
- [ ] **B22g** (merged `0e04f1b`): `make gate` owed at the owner's word (30 Nov 2026).
  - **Selection:** `make gate DRY=1` on `e9651f0` plus the report (17 changed paths, run at the close): 152 of 175
    slow files, 2,539 of 2,844 slow tests. Wide because `registrations/service.py`, `bids/you.py` and the users /
    auth schemas reach every rig that joins, bids or signs up. No migration. Perf paths: the row below.
  - **Gate command:** `make gate DIFF=0e04f1b^1..0e04f1b`, or the combined `make gate DIFF=c6e974d..0e04f1b`
    (which also covers the rows from B21d's to B16b's and B27c's).
  - **Ran instead:** see B22g's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22g report §3, §5 — before the
    demo (assumed, as B16b's)
- [ ] **B22g** (merged `0e04f1b`): `make perf AB=main` owed at the owner's word: `app/modules/registrations` (the
  join body's type, `my_state`, `member_state`) and `app/modules/bids/you.py` (`bidder_you`, one `gross_spend`
  call in the bid transaction) are perf paths; 19 perf tests (`test_bid_perf.py` ×3, `test_bid_wallet_wait.py`
  ×4, `test_join_wallet_wait.py` ×3, `test_engine_close_latency.py` ×2, `test_gateway_fanout_load.py`,
  `test_b09d_flood.py` ×2, `test_wallet_wait.py` ×2, `test_b09b_reconcile.py` ×2). It must show the bid's p95
  and the join's drop hold in line with main. **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on
  main after `0e04f1b` measures B22g too, and a neutral result closes this row; otherwise `make perf AB=b1b932d`
  (`0e04f1b^1`, B22g alone) — B22g report §5 — after the gate above, before the demo (assumed)
- [ ] **B23c** (merged `fce2cd9`): `make gate` owed at the owner's word (30 Nov 2026).
  - **Selection:** `make gate DRY=1` on `02c7c4e` plus the report (39 changed paths, run at the close): 158 of 178
    slow files, 2,600 of 2,870 slow tests. Wide because 0022 is a new migration on `awards` (its tests and the
    tables its triggers guard) and `admin/claims_router.py` and `public_log` reach every rig that creates a drop or
    bids. Perf paths: `migrations/versions/0022_delivery_photo.py`, `app/shared/ratelimit.py` (a comment): the row
    below.
  - **Gate command:** `make gate DIFF=fce2cd9^1..fce2cd9`, or the combined `make gate DIFF=c6e974d..fce2cd9`
    (which also covers the rows from B21d's to B22g's and B27c's).
  - **Ran instead:** see B23c's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B23c report §3 — before the demo
- [ ] **B23c** (merged `fce2cd9`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026): 0022 is a
  migration on `awards`, a bid-transaction table (B13d: every perf test, 19). It must show `test_engine_close_latency`
  unchanged (the close only INSERTs an award; the new trigger is BEFORE UPDATE, 0022's docstring; two defaulted
  columns) and the bid's p95 and the join's drop hold in line with main. **Reusing the A/B:** the quiet slot's
  `make perf AB=788b43c` on main after `fce2cd9` measures B23c too, and a neutral result closes this row; otherwise
  `make perf AB=fce2cd9^1` (B23c alone). AC power, `make dev` stopped, alone, after the gate — B23c report §3 —
  before the demo
- [ ] **B23b** (merged `daffd9f`): `make gate` owed at the owner's word (30 Nov 2026).
  - **Selection:** `make gate DRY=1` on `06cd26a` (13 changed paths; the report adds a 14th, docs only): 78 of 180
    slow files, 1,108 of 2,878 slow tests (assumed: `app/modules/registrations` reaches the rigs that join or read
    `/me`). No migration. Perf paths: `app/modules/registrations/{repo,router,schemas,service}.py`: the row below.
  - **Gate command:** `make gate DIFF=daffd9f^1..daffd9f`, or the combined `make gate DIFF=c6e974d..daffd9f` (which
    also covers the rows from B21d's to B23c's and B27c's).
  - **Ran instead:** see B23b's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B23b report §3 — before the demo
- [ ] **B23b** (merged `daffd9f`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026):
  `app/modules/registrations/{repo,router,schemas,service}.py` are perf paths (B13); 19 perf tests. Expected
  neutral: no perf, load or chaos test calls `GET /drops/{id}/me`, and `member_state`, `you_payload` and the bid
  transaction are unchanged (one read-only statement, at most 10 rows by `bids (drop_id, user_id)`, only for a
  registration with bids). It must show the bid's p95 and the join's drop hold in line with main. **Reusing the
  A/B:** the quiet slot's `make perf AB=788b43c` on main after `daffd9f` measures B23b too, and a neutral result
  closes this row; otherwise `make perf AB=daffd9f^1` (B23b alone; that is `4005a55` if main doesn't move before
  the merge). AC power, `make dev` stopped, alone, after the gate — B23b report §3 — before the demo
- [ ] **B25** (merged `c9de52b`): `make gate` owed at the owner's word (30 Nov 2026).
  - **Selection:** `make gate DRY=1` on the branch (47 changed paths): 174 of 182 slow files, 2,865 of 2,903 slow
    tests. 0023 is a new migration on `drops` (and `admin_approvals`, `notice_fanouts`), which reaches nearly every
    slow test. Perf paths: `app/modules/lifecycle/{interface,service}.py`, `app/modules/live/messages.py`,
    `migrations/versions/0023_admin_postpone.py`: the row below.
  - **Known reds:** none left. B23c's (`test_db_roles.py`) and B26b's (`test_create_reset_minimum_is_10_s`)
    pre-existing reds are fixed by B25 (`2fce433`, test only).
  - **Gate command:** `make gate DIFF=c9de52b^1..c9de52b`, or the combined `make gate DIFF=c6e974d..c9de52b`
    (which also covers the rows from B21d's to B23b's and B27c's).
  - **Ran instead:** see B25's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B25 report §3 — before the demo
- [ ] **B25** (merged `c9de52b`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026): 0023 alters
  `drops`, a bid-transaction table (B13d: every perf test, 19), and `app/modules/lifecycle` and
  `app/modules/live/messages.py` are perf paths (B13). Expected neutral: no bid statement names the new column
  (`_LOCK_BID` unchanged; `_COLS` and `_LOCK_LIFECYCLE` read one more); the new trigger is `BEFORE UPDATE OF
  postponed_from_start_at`, which no bid sets; the bid's UPDATE pays two more NULL-passing row CHECKs on `drops`;
  the gateway's allowlist gained two keys. It must show `test_bid_tx_p95_under_5ms_at_200_per_s`,
  `test_bid_http_p95_reported` and the join's drop hold in line with main. **Reusing the A/B:** the quiet slot's
  `make perf AB=788b43c` on main after `c9de52b` measures B25 too, and a neutral result closes this row; otherwise
  `make perf AB=c9de52b^1` (B25 alone). AC power, `make dev` stopped, alone, after the gate — B25 report §3 —
  before the demo
- [ ] **B25's timed entries:** the four `tests/meta/timed_in_verify.py` entries B25 added carry worst-seen times
  from unloaded runs ("1 Dec 2026, unloaded: B25 ran no loaded make verify"). Re-measure with the owed full
  verify: `DROP_MEASURE_DEADLINES=1 make verify`, then `python -m tools.timing_scan --measured`; widen any bound
  less than 4× the loaded worst — B25 concurrency-clock NIT 4 (left), report §4 — with the owed full `make verify`
  (B18's row), before the demo
- [ ] **B25, at its first staging deploy:** migrate 0023 between drops (`lock_timeout` 2 s, ACCESS EXCLUSIVE on
  `drops` and `notice_fanouts`; refused while a drop is LIVE or PAUSED or starts within 20 minutes; on 55P03,
  retry), then the worker and the gateways together, then the API; no postpone until every process runs 0.13.32.
  To undo: roll the code back first, then downgrade. This works only before the first postpone: after it the
  downgrade refuses, so the only way out is a forward fix; let pending requests expire first. Into
  `docs/runbooks/` with the owner's runbook review (B12 criterion 3) — CHANGELOG 0.13.32's deploy order,
  contract-keeper MAJOR 1, concurrency-clock MINOR 1 — before B25 reaches staging (B28's first deploy)
  On Render: in docs/runbooks/render-staging.md (B28). Stays open until the owner's first staging deploy.
- [ ] **B25a, at its staging deploy** (no migration): between drops, no drop starting within 30 min, the worker first
  (the engine runs in it); create, publish or postpone nothing until its log shows `engine_leader_acquired`; then the
  gateway and the API, in any order. Rolling the worker back past B25a turns the gate back on: fix forward, or first
  run the runbook's `UPDATE drops SET funding_checked_at …` as the database's owner. POSTPONED drops stay POSTPONED.
  After it, test drops with `--start-in 20` (no `--min-registrations`); once the worker runs B25e, `--start-in 6`
  (3 at least; Postman: 6 minutes, `startInMinutes`, once `drop-staging-admin` runs B25e) — render-staging.md's B25a
  and B25e notes, CHANGELOG
  0.13.34, concurrency-clock MINOR 1 — closes at the owner's redeploy
- [ ] **B30, at its staging deploy** (no migration, no contract change): between drops (a deploy closes every live
  socket). **The gateway's new code first**, then `curl -s https://<gateway>/livez` → `{"status":"ok"}`, **then the
  Blueprint sync, between drops too**: it moves Render's check to `/livez` and pins the worker's
  `maxShutdownDelaySeconds: 30`, which may redeploy the worker and the engine with it. In the other order, the old
  gateway answers `/livez` with 404 and Render restarts it every minute. **Rolling the gateway back past B30:** set
  its health check path back to `/healthz` first. Goes with the B25a redeploy (worker first). Then the smoke
  checklist's `/livez` and `/readyz` lines — render-staging.md's B30 note, security-privacy NIT 4 — before a demo on
  Render. **Deployed** (B30a report §2.5, the owner's Render logs): B30's startup order (`live_feed_up` before
  "Application startup complete") in the 3 Dec 20:40 deploy and every 4 Dec start. The health check path is likely
  `/livez` (inferred: the 3 Dec 12:59 deploy, still pre-B30 code, "Timed Out" after 15 minutes, as the order above
  warns), not confirmed — closes at the owner's one look at the gateway's **Settings** → Health Check Path
- [ ] **B25d, at its staging deploy** (migration 0024, no contract change), per render-staging.md step 4's 0024
  note: (1) the pre-check first (0024's `PRE_DEPLOY_CHECK`, the same SQL as in the runbook) must print `0 | 0 | 0`;
  anything else, stop and ask; (2) one push with the pending B29 + B25a + B30 + B31 redeploy (or B25a's commit
  first), between drops, none starting within 30 min (0024 and the pre-deploy refuse otherwise; on 55006 / 55P03,
  retry later); (3) if the worker's deploy fails after its pre-deploy applied 0024, Render keeps the old worker,
  which can't start an under-minimum drop: run B25a's `funding_checked_at` SQL; (4) rolling the worker back past
  B25a needs 0024 downgraded first — B25d report §6 item 2, concurrency-clock MINOR 1, ledger-money MINOR 2 —
  closes at the owner's redeploy
- [ ] **B26c, at its staging deploy** (contract 0.13.36, no migration), in the one push with the pending B29 + B25a +
  B30 + B31 + B25d redeploy: (1) `tools/staging_drops.py` ships with the server (plan D9). Main's tool sends phase
  kinds, which staging before 0.13.36 refuses (422), so create test drops only after the redeploy (its
  `--min-registrations` flag is gone; since B28a its `drop` and `list` call the admin service: `export
  ADMIN_API_URL=<admin URL>` first); (2) re-import `docs/postman/drop-staging-admin.postman_collection.json` (a
  saved old create answers 422; since B28a set its `baseUrl` to the admin service's URL, no tunnel); (3) a staging
  DRAFT of 6–8 phases or with a reset over an hour can't be published (422 `guardrail.phases_length` /
  `guardrail.reset_too_long`): create it again; (4) then §4 No task yet's 6–8-phase query — B26c report §6 items
  1–2, render-staging.md's B26c and B28a notes — closes at the owner's redeploy
- [ ] **B12c, after its staging deploy** (no migration, no contract change; in the one push with the pending B29 +
  B25a + B30 + B31 + B25d + B26c redeploy): run the invariants once on staging before the first nightly run. Old
  rows may raise the new kinds (`spend_counter_mismatch`, `deadline_not_last_bid`) or the tightened
  `refund_without_cancel`, which would page through Sentry; a finding is a data question for the owner, not a code
  bug by itself. render-staging.md has no invariants step (assumed: `make invariants` from the worker's Shell) —
  B12c report §6 item 1 — closes at the owner's redeploy
- [ ] **B31a, at its staging deploy** (contract 0.13.38, no migration; in the one push with the pending B29 + B25a +
  B30 + B31 + B25d + B26c + B12c + B12d + B16g + B28a redeploy): `drop-staging-api` (the subscription),
  `drop-staging-worker` (the engine: the start row) and, since B28a, `drop-staging-admin` (the admin surface: the
  pause, resume and postpone rows; created at this push's Blueprint sync, so it runs B31a from its first deploy)
  must run it, in any order (assumed: nothing old reads the new types, and the notifications worker ignores them).
  After all three, and after B31's curl check: read a SCHEDULED test drop's Detail anonymously (`GET
  /v1/drops/{id}`, no token) so a copy is held, postpone the drop at the admin URL (Postman, B28a), and read it again
  anonymously within a second. Expect the new `startAt`, `postponedFromStartAt` set and no `age` header. A stale
  answer means the API's subscription isn't up: look for the `live_feed_*` lines in the API's log. One more Redis
  connection per public API process (Render Key Value's connection limit not checked, plan §7). render-staging.md
  has no B31a note (assumed none needed). Then drop-frontend's F64 smoke can drop its 6 s wait (§2) — B31a report
  §6 item 3 — closes at the owner's check
- [ ] **B25e, at its staging deploy** (contract 0.13.40, no migration; render.yaml adds `MIN_START_LEAD_S: "60"` to
  `drop-staging-admin` only): push main; Render → Blueprints → Manual Sync (that one setting, no other service);
  `drop-staging-admin` → Manual Deploy → Deploy latest commit (skip it if the sync started one; safe at any time,
  it isn't the live game); re-import `docs/postman/drop-staging-admin.postman_collection.json` (keep `baseUrl` and
  the token; `startInMinutes` is 6), then create a drop and publish it within 5 minutes: it starts 6 minutes after
  the create (closes B25e criterion 4 on staging). A 422 "at least 15 minutes away" means the admin service runs
  the old code or lacks the setting. The worker, the gateway and the API take B25e at their next deploy, between
  drops; until the worker runs it, `tools/staging_drops.py drop` needs `--start-in 20`. With drops this short,
  create no test drop while deploying the worker or the gateway (the 30-minute check can stop being true a minute
  later). A drop published less than 10 minutes ahead gets no 15-minute reminder or DROP_STARTING (to test them:
  `startInMinutes` 20 or more, publish at once, testers join before the last 15 minutes) — B25e report §6, §8,
  render-staging.md's B25e note — closes at the owner's first 5-minute drop
- [ ] **B28** (merged `40fe5cd`): `make gate` owed at the owner's word. DRY=1 on `5651442` picked 3 of 181 slow files
  (14 tests), no perf path; since then `test_otp_api.py` and the auth importers joined the selection. Command:
  `make gate DIFF=40fe5cd^1..40fe5cd`, or extend the quiet slot to `make gate DIFF=c6e974d..40fe5cd`. AC power, alone —
  before the demo
- [ ] **B29** (merged `cbdc5a9`): `make gate` owed at the owner's word. DRY=1 on `0184022`: no perf path
  (`api.py` untouched). Command: `make gate DIFF=cbdc5a9^1..cbdc5a9`, or extend the quiet slot to
  `make gate DIFF=c6e974d..cbdc5a9` — before the demo
- [ ] **B25a** (merged `444bb93`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 on `333c339`: 63 changed
  paths, 128 of 185 slow files (1,995 of 2,977 slow tests; the wallet docstring and `invariants` widen it through the
  import graph). Ran instead: B25a's §1 row. Command: `make gate DIFF=444bb93^1..444bb93`, or extend the quiet slot to
  `make gate DIFF=c6e974d..444bb93`. AC power, `make dev` stopped, alone — B25a report §3 — before the demo
- [ ] **B25a** (merged `444bb93`): `make perf AB=main` **required, owed**. Perf paths: `app/entrypoints/engine.py`
  (its docstring), `app/modules/lifecycle/{interface,service}.py`; 19 perf tests. Expected neutral: no bid statement
  changed, `start_drop` touches no registration, wallet or ledger row, and `due_work` lost the gate's branch and its
  +30 min horizon. **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main after `444bb93` measures B25a
  too, and a neutral result closes this row; otherwise `make perf AB=444bb93^1`. AC power, `make dev` stopped, alone,
  after the gate — B25a report §3 — before the demo
- [ ] **B30** (merged `de36489`): `make gate` owed at the owner's word (27 Nov 2026). Ran instead: B30's §1 row (`make
  check`, the gateway's slow files by file). B30 changes `pyproject.toml` (the asyncpg floor), so the gate selects
  every slow test. DRY=1 not run. Command: `make gate DIFF=de36489^1..de36489`, or extend the quiet slot to `make gate
  DIFF=c6e974d..de36489`. AC power, `make dev` stopped, alone — B30 report §3 — before the demo
- [ ] **B30** (merged `de36489`): `make perf AB=main` **required, owed**. Perf paths: `app/entrypoints/gateway.py` and
  `app/modules/live` (`source.py`'s `bounded()` runs each read as its own task; `health.py`'s probe takes a session
  permit and, outside a storm, a snapshot permit every 5 s). Perf tests: `test_gateway_fanout_load.py`'s connect and
  snapshot. Expected: a small cost per read, none on fan-out. **Reusing the A/B:** the quiet slot's `make perf
  AB=788b43c` on main after `de36489` reaches these tests too; a neutral result closes this row, otherwise `make perf
  AB=de36489^1`. AC power, `make dev` stopped, alone, after the gate — B30 report §3 — before the demo
- [ ] **B30's timed entries:** the 13 `tests/meta/timed_in_verify.py` keys B30 added (`test_gateway_stuck.py`,
  `test_bounded_reads.py`, `test_health.py::_probe`, `test_gateway_ws.py`, `test_shared_basics.py`) carry worst-seen
  times from this Mac at load 5–11, not from a loaded `make verify`. Re-measure with `DROP_MEASURE_DEADLINES=1 make
  verify`, then `python -m tools.timing_scan --measured`; widen any bound under 4× the loaded worst — B30 report §3,
  concurrency-clock MINOR 6 — with the owed full `make verify` (B18's row), before the demo
- [ ] **B30:** `make load SCENARIO=k` after B30: the capacity knee with `bounded()`'s task per read and the probe's
  permits under a connect storm (concurrency MINOR 3's `storm_served`, security NIT 3). Needs the load viewers on
  session tickets first (§4 No task yet: K's spectator tickets answer 401 since B21a); run it as B21a's K re-measure.
  AC power, alone (`tools/heavy.py`). Staging didn't test it: B30a saw no `live_stuck` and no restart with up to three
  players on 4 Dec, and a handful of sockets is no storm — B30 report §6, B30a report §4 — before the pilot
- [ ] **B31** (merged `589980a`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1
  (`DIFF=1f2196c..9ae22b0`, before the rebase, run by the lead at the close): 16 changed paths, 151 of 186 slow files (2,437 of 2,981
  slow tests: the change to `tests/_api.py` reaches every suite built on the rig). Ran instead: B31's §1 row.
  Command: `make gate DIFF=589980a^1..589980a`, or extend the quiet slot to `make gate DIFF=c6e974d..589980a`. AC power,
  `make dev` stopped, alone — B31 report §3 — before the demo
- [ ] **B31** (merged `589980a`): `make perf AB=main` **required, owed**. Perf path: `app/entrypoints/api.py`.
  `_cache_headers` reads the shared-read table on every answer, a bid's included, and `SharedReadCache` sits in
  front of every route while `PUBLIC_READ_CACHE_BYTES` > 0 (the default, 4 MiB). 6 perf tests:
  `test_b09d_flood.py` ×2, `test_bid_perf.py::test_bid_http_p95_reported`, `test_bid_wallet_wait.py` ×3.
  Expected: a method check and a path-prefix test per request outside the table, so the bid's p95 stays in line
  with main. **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main after `589980a` reaches these
  tests too (assumed: it runs every perf test, as B30's row says). A neutral result closes this row; otherwise
  `make perf AB=589980a^1`. If it shows a cost: §4 No task yet's `_route_path` row. AC power, `make dev` stopped,
  alone, after the gate. B31a's perf row (below) reaches the same 6 tests: one quiet-slot run on main after B31a's
  merge closes both — B31 report §3, §6 — before the demo
- [ ] **B25d** (merged `7d19822`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 on `af0e56c`: 35 changed
  paths, 180 of 188 slow files (2,975 of 3,013 slow tests: 0024 is a new migration on bid-transaction tables, B13d).
  Ran instead: B25d's §1 row. Command: `make gate DIFF=7d19822^1..7d19822`, or extend the quiet slot to `make gate
  DIFF=c6e974d..7d19822`. AC power, `make dev` stopped, alone — B25d report §3 — before the demo
- [ ] **B25d** (merged `7d19822`): `make perf AB=main` **required, owed** (B13d). 0024 adds a `BEFORE INSERT` trigger
  on `ledger_entries` and replaces the `guard_drop_status` trigger function on `drops`, so all 19 perf tests run.
  Expected neutral: the bid's `BID_DEBIT` and the join's `ENTRY_FEE_DEBIT` pay only the trigger's `WHEN` test. The
  numbers that matter: `test_bid_perf.py`, `test_bid_wallet_wait.py`, `test_join_wallet_wait.py`, `test_b09d_flood.py`
  (the webhook's `TOPUP_CREDIT`), `test_engine_close_latency.py` (the replaced guard). **Reusing the A/B:** the quiet
  slot's `make perf AB=788b43c` on main after `7d19822` runs every perf test. A neutral result closes this row;
  otherwise `make perf AB=7d19822^1`. AC power, `make dev` stopped, alone, after the gate — B25d report §3, §6
  item 1 — before the demo
- [ ] **B26c** (merged `26c1eed`): `make gate` owed at the owner's word (27 Nov 2026). No DRY=1 on record:
  `tests/_api.py`'s `drop_body` (kinds, neither field) reaches nearly every slow test through `ApiRig` (24 files
  create drops through admin create). Ran instead: B26c's §1 row (twelve slow files by file on `ad69327`; on
  `e44cb02` the three the fixes reach). `make perf AB=main` not required: no perf-path file, no migration. Command:
  `make gate DIFF=26c1eed^1..26c1eed`, or extend the quiet slot to `make gate DIFF=c6e974d..26c1eed`. AC power,
  `make dev` stopped, alone — B26c report §3 — before the demo
- [ ] **B12c** (merged `dc489ad`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 (report §3): 25 slow
  files, 565 tests; no perf path, no migration. The selection misses 7 files that reach `check_all` through fixtures
  (§4 `tools/selection.py`), so add them: `make gate DIFF=dc489ad^1..dc489ad EXTRA="tests/integration/test_b15_clock_step.py
  tests/concurrency/test_bid_wallet_wait.py tests/concurrency/test_bid_ceiling.py tests/integration/test_payment_webhook.py
  tests/integration/test_b09g_no_returns.py tests/integration/test_admin_claims_api.py tests/integration/test_claim_jobs.py"`,
  or extend the quiet slot to `make gate DIFF=c6e974d..dc489ad` with the same `EXTRA`. Ran instead: B12c's §1 row;
  `test_bid_soak.py` failed there on 503s under load 12–19, before its `check_all` (rerun it on the quiet machine),
  and `test_join_live_races.py`'s two pre-existing failures (§4 No task yet) stay red until that row's fix. AC power,
  `make dev` stopped, alone — B12c report §3, §6 items 2–3 — before the demo
- [ ] **B12c** (merged `dc489ad`): the two perf tests its concurrency MAJOR 2 fix changed (`_due_now` in
  `tests/concurrency/test_bid_wallet_wait.py`: `::test_colluding_busy_wallets_never_make_an_honest_bid_too_late`,
  `::test_final_second_bid_is_not_decided_by_anothers_wallet`) haven't run since. `make perf AB=main` isn't required
  for B12c (no perf path); the quiet slot's `make perf AB=788b43c` on main after `dc489ad` runs every perf test, and
  both green closes this row — B12c report §4, §6 item 2 — before the demo
- [ ] **B12d** (merged `9a8326f`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 with `EXTRA=` (report
  §3): 27 slow files, 570 tests; no perf path, no migration. The selection still misses the 7 fixture files (§4
  `tools/selection.py`): `make gate DIFF=9a8326f^1..9a8326f EXTRA="tests/integration/test_b15_clock_step.py
  tests/concurrency/test_bid_wallet_wait.py tests/concurrency/test_bid_ceiling.py tests/integration/test_payment_webhook.py
  tests/integration/test_b09g_no_returns.py tests/integration/test_admin_claims_api.py tests/integration/test_claim_jobs.py"`,
  or extend the quiet slot to `make gate DIFF=c6e974d..<main's head>` with the same `EXTRA` (one run closes B12c's
  row too). Ran instead: B12d's §1 row. `test_bid_soak.py` (503s under load, before its `check_all`) and
  `test_join_live_races.py`'s two pre-existing failures are as in B12c's row. AC power, `make dev` stopped, alone —
  B12d report §3, §6 item 2 — before the demo
- [ ] **B12d** (merged `9a8326f`): the perf-marked tests that run `check_all` have not run against B12d's checks:
  `tests/concurrency/test_bid_perf.py`, `tests/concurrency/test_engine_close_latency.py` and the two `_due_now`
  tests in `tests/concurrency/test_bid_wallet_wait.py` (B12c's row above). `make perf AB=main` is not required (no
  perf path). Expected clean: their drops start through stand-ins, so bid 1 seeds the chain (D1). The quiet slot's
  `make perf AB=788b43c` on main after `9a8326f` runs every perf test; all green closes this row — B12d report §6
  item 2 — before the demo
- [ ] **B16g** (merged `7f66344`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 (report §3): 25 changed
  paths, 150 of 189 slow files (2,413 of 3,062 slow tests: `app/modules/auth/*` reaches every test that signs in
  through `tests._api.ApiRig` or `tests._payments.PayRig`); no perf path (auth isn't one, plan §7; `tests/_api.py`'s
  new `age_refresh_tokens` is used by auth tests only), no migration. Ran instead: B16g's §1 row (on battery);
  pip-audit not run (network). Command: `make gate DIFF=7f66344^1..7f66344` (the report's `81e8842..7f66344` is the
  same range only if nothing, e.g. B12d, merged in between), or extend the quiet slot to `make gate
  DIFF=c6e974d..7f66344` with B12c's `EXTRA`. AC power, `make dev` stopped, alone, never beside B12d's gate — B16g
  report §3, §6 item 1 — before the demo (assumed, as the other gate rows)
- [ ] **B31a** (merged `5810133`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 on `a7c510b` (report
  §3): 156 of 190 slow files, 2,519 of 3,076 slow tests (`tests/_api.py`'s `start_api` gained `drop_feed=`, so
  every suite that starts the API is reached); perf on the perf paths (the row below); no migration. Ran instead:
  B31a's §1 row (15 slow files by file, 279 passed). Command: `make gate DIFF=5810133^1..5810133`, or extend the
  quiet slot to `make gate DIFF=c6e974d..5810133` with the 7 fixture files' `EXTRA=` (B12c, B12d). AC power,
  `make dev` stopped, alone — B31a report §3, §6 item 1 — before the demo (assumed, as the other gate rows)
- [ ] **B31a** (merged `5810133`): `make perf AB=main` **required, owed**. Perf paths: `app/entrypoints/api.py` (the
  drop feed in the lifespan; the stamps in `SharedReadCache`, `app/shared/shared_reads.py`, in front of every
  route), `app/modules/lifecycle/service.py` (the engine: one `drops` insert more in start, pause, resume and
  postpone, under the drop lock), `app/modules/live/interface.py` (a re-export). DRY=1 on `a7c510b`: 19 perf tests
  (`test_b09d_flood` ×2, `test_bid_perf` ×3, `test_bid_wallet_wait` ×4, `test_engine_close_latency` ×2,
  `test_gateway_fanout_load::test_5000_sockets_50_bids_per_s_p95_under_1s`, `test_join_wallet_wait` ×3,
  `test_b09b_reconcile` ×2, `test_wallet_wait` ×2). It decides concurrency-clock NIT 4: fold the start's two
  outbox rows into one insert only if the start's drift moves. **Reusing the A/B:** the quiet slot's `make perf
  AB=788b43c`, run on main after `5810133`, reaches these tests and B31's (788b43c is before B31's 589980a; assumed:
  it runs every perf test, as B31's row says). A neutral result closes this row and B31's; otherwise
  `make perf AB=5810133^1` isolates B31a. AC power, `make dev` stopped, alone, after the gate — B31a report §3,
  §6 item 1 — before the demo
- [ ] **B28a** (merged `4817d9b`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 on `6f8762b`: 30 of
  190 slow files, 223 of 3,076 slow tests (27 contract files through `contracts/openapi.yaml` and the CHANGELOG,
  `tests/integration/test_render_predeploy.py` through `tools/render_launch.py` / `tools/staging_drops.py`, 2 meta
  files); no perf path (no `app/` change), no migration. Ran instead: `make check` on the final tree (5,054
  passed, 1 skipped), the task's files (278 passed), `test_render_predeploy.py` (10 passed), `make openapi` drift OK, the
  fast contract tests green. Command: `make gate DIFF=4817d9b^1..4817d9b`, or extend the quiet slot to
  `make gate DIFF=c6e974d..4817d9b` (EXTRA= the 7 fixture files). AC power, alone — B28a report §3 — before the demo
- [ ] **B25e** (merged `01d1d37`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 (report §3): 156 of 191
  slow files, 2,523 of 3,079 slow tests (`app/core/schedule.py` and `app/shared/config.py` reach most of the app),
  plus the static steps and every fast test with coverage. Ran instead: `make check` on `e40a4b0` 5,099 passed,
  1 skipped; 6 slow files by file, 154 passed (report §3). Command: `make gate DIFF=01d1d37^1..01d1d37`, or extend
  the quiet slot to `make gate DIFF=c6e974d..01d1d37` (EXTRA= the 7 fixture files). AC power, `make dev` stopped,
  alone — B25e report §3, §6 — before the demo
- [ ] **B25e** (merged `01d1d37`): `make perf AB=main` **required, owed**. Perf path: `app/modules/lifecycle/service.py`
  (one required keyword, `lead_ms`, on the admin-only `postpone`); 19 perf tests in 8 files (the bid perf, the
  wallet waits, the engine's close latency, the gateway fan-out, reconcile). Expected neutral: the engine's start,
  close and tick are untouched, and no picked perf test times create, publish or postpone (concurrency-clock).
  **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main after `01d1d37` reaches these tests; a neutral
  result closes this row, otherwise `make perf AB=01d1d37^1`. AC power, `make dev` stopped, alone, after the gate —
  B25e report §3 — before the demo
- [ ] **B28b** (merged `a8c4471`): `make gate` owed at the owner's word (27 Nov 2026); no DRY=1 recorded (assumed wide:
  `app/shared/config.py` reaches most of the app, as B25e's did). Ran instead: `make check` on `91201e4` 5,155 passed,
  1 skipped; 461 slow and neighbour tests by file (the webhook's five slow files, the B28b socket file,
  `test_b09j_bodies.py`, `test_b09h_statements.py`); `make openapi` drift OK. Command: `make gate
  DIFF=a8c4471^1..a8c4471`, or extend the quiet slot's range to main's head (EXTRA= the 7 fixture files). AC power,
  `make dev` stopped, alone — B28b report §3, §6 item 3 — before the demo
- [ ] **B28b** (merged `a8c4471`): `make perf AB=main` **required, owed**. Perf path: `app/entrypoints/api.py` (`BodyCap`,
  a layer every request passes: a path fold and a header scan, then a framed body untouched; a request with neither
  `Content-Length` nor `Transfer-Encoding`, every GET, takes one extra `receive` before routing). Quote the bid's
  HTTP p95 (`test_bid_http_p95_reported`); if GETs show a cost, pass requests with neither header straight through
  (RFC 9112 §6.3; security-privacy NIT, kept). **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main
  after `a8c4471` reaches it; neutral closes this row, otherwise `make perf AB=a8c4471^1`. AC power, `make dev`
  stopped, alone, after the gate — B28b report §3, §6 item 3 — before the demo
- [ ] **B28b's timed entries** (`tests/meta/timed_in_verify.py` for `tests/integration/test_b28b_body_cap_socket.py`):
  the worst seen (uvicorn's start 42.9 ms, the 413 127 ms of 5 s, the close 1.1 ms of 1 s) are this Mac's at load
  4–5, not a loaded `make verify`: re-measure with `DROP_MEASURE_DEADLINES=1 make verify`, then `python -m
  tools.timing_scan --measured` — B28b report §3a, §6 item 4 — with the next full `make verify` (the owner's word),
  before the demo
- [ ] **B28b on staging, after its deploy** (optional): a 17 KiB body to `drop-staging-api` (`curl --data-binary
  @file`) answers the API's 413 problem+json through Render and Cloudflare, not a 502 from the reset race — B28b
  report §6 item 5 — at the next redeploy, before a demo with anyone outside the team
- [ ] **B33** (merged `74a2903`): `make gate` and every perf test owed at the owner's word (27 Nov 2026). DRY=1: all 19
  perf tests (B13d: 0025 alters `products`, in `BID_TABLES`) and a broad slow selection. Ran instead: §1's B33 row.
  Command: `make gate DIFF=74a2903^1..74a2903`, AC power, alone. Any every-perf-test A/B on main after `74a2903` covers
  the perf half (the quiet slot's `make perf AB=788b43c`, or B12e's run). Watch the two `awarded_drop` races seen
  under load (B33 report §3) — before the demo
- [ ] **B33 at its staging deploy** (0.13.41, migration 0025): migrate between drops first (0025 refuses with 55006
  while a drop is LIVE or PAUSED; `lock_timeout` 2 s), then the code. The downgrade refuses while a kit or a
  new-category product exists. `LAUNCH_MODE` stays false until the owner wants counts hidden (Render env var,
  restart). Check: Postman's "1b. Add a business kit", then `GET /drops?kind=kit` — B33 report §3, §6 — at the next
  redeploy, before drop-frontend tests kits on staging
- [ ] **B34a** (merged `63d452f`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 on the branch: every perf
  test (19: B13d, 0026 references `users`, which is in `BID_TABLES`; and `api.py` is the HTTP stack) and a wide slow
  selection (the API suites through `tests/_api.py`). Ran instead: §1's B34a row. Command: `make gate
  DIFF=63d452f^1..63d452f`, AC power, `make dev` stopped, alone. B34a's tests also run in the owed full `make verify`
  (B18's row, the owner's word) — B34a report §3, §6 — before the demo
- [ ] **B34a** (merged `63d452f`): `make perf AB=main` **required, owed**, every perf test. Perf paths:
  `app/entrypoints/api.py` (one more `MODULE_ROUTERS` entry, `polls_router`); `app/shared/shared_reads.py` (the
  shared-read cache middleware every request passes: a sixth row, `/v1/polls` in `_PREFIXES`; not in
  `tools/selection.py`'s `HTTP_STACK`, §4); 0026 references `users` (in `BID_TABLES`; concurrency-clock found the
  bid path untouched). Quote the bid's HTTP p95 (`test_bid_http_p95_reported`). **Reusing the A/B:** any
  every-perf-test A/B on main after `63d452f` covers it (the quiet slot's `make perf AB=788b43c`, or B12e's run); a
  neutral result closes this row, otherwise `make perf AB=63d452f^1`. AC power, `make dev` stopped, alone, after the
  gate — B34a report §3, §6 — before the demo
- [ ] **B34a at its staging deploy** (0.13.43, migration 0026): after B33's 0025 (row above), migrate 0026 first,
  between drops, then the code (on 0025 the poll read and the admin poll routes fail with 42P01, a 500). 0026 only
  creates tables, but its `REFERENCES users` takes a brief lock on `users` (2 s `lock_timeout`) that the join's
  first-time entry-fee tick would queue behind, so apply it between drops (0026's docstring). The downgrade refuses
  (23001) while a poll exists. Re-import the admin Postman collection (four poll requests). Check:
  `GET /v1/polls/current` with no token answers 200 `{"poll": null}` with `Cache-Control: public, max-age=0,
  s-maxage=30`; create and open a poll in Postman, read again (up to 30 s for the shared copy), close it — B34a
  report §6 — at the next redeploy, before drop-frontend wires the read on staging (F81)
- [ ] **A dev database migrated on `task/B34a` before `9c4800b`** (only if `make dev` ran on the branch then): it holds
  0026's first version (the vote guard read the clock before its lock; `drop_readonly` read three `poll_votes`
  columns), and main's 0026 won't re-run there because the revision is the same. Check: `SELECT
  has_any_column_privilege('drop_readonly', 'poll_votes', 'SELECT')` must be false. If true: clear `polls` as the
  superuser, downgrade to 0025, upgrade to head. Staging and main never had it — B34a report §6 — before B34b or
  drop-frontend smoke-test polls on that database
- [ ] **B34b** (merged `2c9ed5b`): `make gate` owed at the owner's word (27 Nov 2026). Expected selection (B13d; DRY=1
  not run): every perf test (0027 names `idempotency_keys`, in `tools/selection.py` `BID_TABLES`) and a wide slow
  selection. Ran instead: §1's B34b row. Command: `make gate DIFF=2c9ed5b^1..2c9ed5b`, AC power, `make dev` stopped,
  alone. B34b's tests also run in the owed full `make verify` (B18's row, the owner's word) — B34b report §3, §6 —
  before the demo
- [ ] **B34b** (merged `2c9ed5b`): `make perf AB=main` **owed by B13d alone**, every perf test: 0027 is a column REVOKE
  on `idempotency_keys` (in `BID_TABLES`); the code touches no perf path (`api.py`, its middlewares,
  `shared_reads.py`, `ratelimit.py`, `json_body.py` unchanged; the vote uses the `me_writes` bucket). **Reusing the
  A/B:** B34a's every-perf-test row, the quiet slot's `make perf AB=788b43c` or B12e's run, any of them on main after
  `2c9ed5b`, covers it; a neutral result closes this row, otherwise `make perf AB=2c9ed5b^1`. AC power, `make dev`
  stopped, alone, after the gate — B34b report §6 — before the demo
- [ ] **B34b at its staging deploy** (0.13.44, migration 0027): after B34a's 0026 (row above), migrate 0027 (a column
  REVOKE from `drop_readonly`: no lock on the table, safe while drops run, any order with the code), then the code.
  Check: `SELECT has_any_column_privilege('drop_readonly', 'idempotency_keys', 'SELECT')` is false; with a poll open,
  vote once with a session (Postman or the app): 201 `{poll, choice}`, then `GET /v1/me` shows `openPollChoice` —
  B34b report §6 — at the next redeploy, before drop-frontend tests F81's vote on staging
- [ ] **B36** (merged `90177a2`): `make gate` owed at the owner's word (27 Nov 2026). Its dry run picks
  nearly every slow test (`products` is named by many tests) and every perf test (B13d: 0028 is on `products`, in
  `BID_TABLES`). Ran instead: §1's B36 row. Command: `make gate DIFF=90177a2^1..90177a2`, AC power,
  `make dev` stopped, alone. B36's tests also run in the owed full `make verify` (B18's row, the owner's word) — B36
  report §3, §6 — before the demo
- [ ] **B36** (merged `90177a2`): `make perf AB=main` **required, owed**, every perf test: 0028 is on `products` (`BID_TABLES`, B13d), and
  `GET /drops/{id}` now reads `registeredCount` and `joinedLastHour` in one statement (`registrations.detail_counts`)
  instead of `counts`. With it, give the perf tests' products B36 content (assumed `tests/_drops.py`'s
  `insert_product`) so the timed reads carry the new columns — B36 concurrency-clock NIT 2 (left). Command on main:
  `make perf AB=90177a2^1`, AC power, `make dev` stopped, alone, after the gate — B36 report §3, §6 —
  before the demo
- [ ] **B36 at its staging deploy** (0.13.45, migration 0028): migrate first, between drops (0028 refuses with 55006
  while a drop is LIVE or PAUSED; `lock_timeout` 2 s; staging's drops run in the evenings, Addis, 8–15 Dec), then the
  code. To undo: the code first, then the downgrade (it refuses with 23514 while any product holds B36 content).
  Then /pm adds the staging products with the new fields through `POST /admin/products` and their drops through
  `POST /admin/drops` (the four kits and the plain prizes, sample text from the owner's boards), never a database
  script; products are add-only, so the content shows only on drops of the new products. Check: `GET /v1/drops/{id}`
  carries `joinedLastHour` and the five `Product` members — B36 report §6 — at the next redeploy, before drop-frontend
  ships F90b
- [ ] **B37** (merged `0e9f8c8`): `make gate` owed at the owner's word (27 Nov 2026). No migration; the diff
  reaches the `/winners` slow tests by the graph and the routes, plus whatever imports `app/shared/shared_reads.py`
  (assumed wide: every request passes it; `DRY=1` not run). It selects no perf test (`tools/selection.py`'s
  `HTTP_STACK` leaves out `shared_reads.py`, §4's row). Ran instead: §1's B37 row. Command after the merge:
  `make gate DIFF=0e9f8c8^1..0e9f8c8`, AC power, `make dev` stopped, alone. B37's tests also run in the owed full
  `make verify` (B18's row, the owner's word) — B37 report §6 — before the demo
- [ ] **B37**: `make perf AB=main` **required by CLAUDE.md's wording, owed**: `app/shared/shared_reads.py` is one of
  "`api.py` and its middlewares" (two names added to `/winners`' key parameters; no timing claimed). `make gate`
  won't pick the perf tests (row above), so name them: the perf tests an `api.py` change selects (assumed: the
  HTTP-stack perf tests). **Reusing the A/B:** B36's every-perf-test row run on main after B37's merge with
  `AB=90177a2^1` covers both; a neutral result closes this row, otherwise `make perf AB=<merge>^1`. AC power,
  `make dev` stopped, alone, after the gate — B37 report §5, §6 — before the demo
- [ ] **B37 at its staging deploy** (0.13.46, no migration): the code only, any time (after B36's 0028 row above if
  both go in one redeploy). Check: `GET /v1/winners` carries `stats` (null below 10 won drops) and `filters`;
  `GET /v1/winners?kind=kit` pages only kits; `?category=PHONE&kind=kit` is 422 — B37 report §1, §7 — at the next
  redeploy, before drop-frontend ships F100's stats row and chips
- [ ] **B38** (on `task/B38`, not merged): `make gate` owed at the owner's word (27 Nov 2026). No migration, no perf
  path (`app/modules/public_log`, new `app/core/bidlog.py`, tests): `make perf AB=main` not required. The diff also
  moves B15's `FakeClock` to `tests/_fake_clock.py`, so `test_b15_clock_step.py` is selected; near Addis midnight
  its forged-bid test fails on its own (§4 B12i's row), so run the gate away from 23:30–00:30 Addis. Ran instead:
  §1's B38 row. Command after the merge: `make gate DIFF=<merge>^1..<merge>`, AC power, `make dev` stopped, alone —
  B38 report §3, §6 — before the demo
- [ ] **B38 at its staging deploy** (0.13.47, no migration): the code only, any time (with B36's 0028 and B37's
  0.13.46 if they go in one redeploy, 0028 first). Check: `GET /v1/drops/{id}/bids` on an ended engine-started drop
  carries `resetS` and `clockLeftMs` on every row; staging's older drops (resumes before B21f, or started by a seed)
  may show nulls — B38 report §6 — at the next redeploy, before drop-frontend ships F103's clocks
- [ ] **Replace the placeholder support Telegram link before real users** (the owner, 7 Dec 2026, via drop-frontend's
  PM: "use dummy support telegram link for now"): `render.yaml` sets `SUPPORT_CHAT_URL` to
  `https://t.me/drop_support_placeholder`, which nobody at DROP owns (anyone could claim the handle and receive
  players' messages with their drop codes). Before any outside user: DROP's own Telegram link, in `render.yaml` and
  production's settings; drop-frontend's mock /config too. Local dev: pass it on the next `make dev` restart.
- [x] **Kit drops on staging, after that redeploy** (done 7 Dec 2026, after the owner's redeploy to 0.13.44: /pm
  through the admin API, a laptop-signed 15-minute OPS token; four kits at 20:00 Addis, DR-2VJQR Game zone 9 Dec,
  DR-7JAR8 Barber shop 11 Dec, DR-XCNY6 Café 13 Dec, DR-GFW1T Juice bar 15 Dec, Unsplash photos; three plain drops
  DR-C26EB 8 Dec, DR-CS2X8 10 Dec, DR-HAHXP 12 Dec at 18:00 Addis; DR-XHER9 Galaxy A17 live from 12:24Z with a
  1-hour first reset; the admin service needed its own redeploy: the first try met its old code) (drop-frontend's F85 guest hero, the owner's ask via their PM,
  6 Dec): staging needs 0025 for kits. /pm makes them through the admin API (`POST /admin/products` kind KIT with
  its items, then `POST /admin/drops`), never a database script. Make 3–4 upcoming kits days apart (GAMING, BARBER,
  CAFE, JUICE), each with its own photo, plus a live drop when the owner looks. Local dev has them since 6 Dec
  (Unsplash photos on `images.unsplash.com`). On staging, that host goes into our `PRODUCT_IMAGE_HOSTS` and their
  `DROP_IMAGE_ORIGINS` together (the owner's call), or the photos come from a host already listed. The
  reusable seed option is its own proposed task.
- [ ] **B28, the owner's first staging deploy** (render-staging.md "First deploy" steps 1–7, then the Smoke
  checklist). Checked only there: Render's proxy chain (`tools/render_probe.py`, step 7, D4); CREATEROLE on
  Render's database user (if the pre-deploy stops, stop and ask); the admin API at `drop-staging-admin`'s URL (B28a
  replaced the `ssh -L` tunnel: the smoke checklist's admin item; the SSH key is optional now); the plan names;
  PID 1's environment — B28 report §6 — before drop-frontend's hosted smoke and the hosted phone demo
- [ ] **B28, free → paid** (render-staging.md "From free to paid"): `drop-staging-db` → `0.1c-256mb` before day
  30 after creation (after that it is unreachable, and 14 days later deleted); api and gateway → `0.5c-512mb` and
  kv → `256mb` before a demo; `drop-staging-admin` (B28a, free) → `0.5c-512mb` ($7/month) only if its wake (about
  a minute after 15 min idle) gets in the way, or if scanners keep it awake and use up the workspace's 750 free
  instance hours (Render then suspends the free services for the rest of the month; suspending the admin service
  between sessions avoids both)
- [x] **Ran 28 Nov 2026 inside `AB=abbbabd` (the block above): neutral.** B19a: `make perf AB=main`, **owed at the owner's word** ("We will make any make runs, let move to other
  processes", 27 Nov 2026, relayed by /pm): B19a merged without it (`d337806`). All 18 perf tests (0015 on `drops`,
  a bid-transaction table; ~15–20 min + up to 3 min settle), on AC power, alone on the machine, run on `main` with
  `make perf AB=57d731b` (main before B19a's merge; B27 and B16e after it touch no perf path); it quotes
  `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported` (concurrency-clock MINOR 2: the bid
  UPDATE's new `drops_code_uq` entry and `drops_code_valid` check; a step moves the check to an INSERT trigger) —
  B19a report "What ran" — before the demo at the latest (assumed, as B16's; the report names no point)
- [x] **Ran 28 Nov 2026 inside `AB=abbbabd` (the block above): neutral.** B26a: `make perf AB=main`, **owed at the owner's word** (27 Nov 2026): all 18 perf tests (0016 on `drops`,
  a bid-transaction table, B13d; and `bids/service.py`, `lifecycle/service.py`, `live/snapshot.py`), ~15–20 min +
  up to 3 min settle, on AC power, alone on the machine; on main, `make perf AB=cf43158` (main before B26a's merge
  `f6b45b0`); quote `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported`; expected neutral
  or slightly better (one CHECK and one `min` fewer), not measured — B26a report §4 — before B23b starts (its spec
  waits for B26a's gates) and before B20a's own A/B; the demo at the latest
- [x] **Ran 28 Nov 2026 inside `AB=abbbabd` (the block above): neutral, but its join-burst guard failed (§4 No task yet).** B20a: `make perf AB=363ad2a` (main before its merge `87f2b41`), owed at the owner's word (27 and 28 Nov 2026):
  after B26a's `AB=cf43158`, never at the same time; the 19 perf tests, ~15–20 min, AC power, nothing else running.
  Quote `test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported`, `test_join_wallet_wait.py` and the
  first number for `test_bid_p99_under_a_join_burst` (no main side; it goes into ADR-012's amendment) —
  concurrency-clock MINOR 5, B20a report §4 — before B21a's own A/B (its row below), before the demo at the latest
- [ ] B20b and B21g: one `make perf AB=788b43c` on main (B21g merged `9fd3bc7`; `788b43c..a0a77ab^1` is board
  commits only), owed at the owner's word (27 Nov 2026; /pm, 28 Nov 2026: while `make dev` serves drop-frontend).
  B20b's half: `app/modules/registrations` is a bid-path perf path, and 0018 is on `users`, a bid-transaction
  table (B13d: every perf test). B21g's half: the gateway and `app/modules/live` (B13; `make gate DRY=1` reaches
  all 19 perf tests). The 19 perf tests, ~15–20 min, AC power, `make dev` stopped, after the gate rows above and
  never beside B21c's runs. Quote `test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported`,
  `test_join_wallet_wait.py`, `test_bid_p99_under_a_join_burst` (p99 2,636 ms against its 1,000 ms on its first
  run: §4 No task yet), and `test_gateway_fanout_load.py`'s connect-and-snapshot p50/p95 at 5,000 sockets (before
  B21a 296/515 ms, after it 5,153/10,095 ms), recorded in ADR-014's B21g amendment. Then:
  - if the connect p95 stays above ~2 s, add a §4 row for the players' `you` reads at connect (8
    `GATEWAY_READ_CONCURRENCY` permits, one per socket; B21g spec criterion 5);
  - if the session read still dominates, raise `BATCH_MAX`, never a second read in flight (B21g concurrency NIT 5).
  Expected for B20b: a ticked join (every perf test's) adds one unlocked primary-key read of `users` before the
  drop lock and nothing under it; the tick's write runs once per account; not measured. Run on main after B21c's
  merge (`e1ad723`), it also measures B21c's bid-path change (its row above): neutral closes B21c's perf too,
  and B21f's (its row above); otherwise `make perf AB=e1ad723^1` isolates it; on main after `36af30a` it measures
  B20c's join and bid change too (B20c's row above) — B20b report §5, B21g report §3, §7
  — before the demo (assumed, as B20a's)
- [ ] B21a, B13a: the three new `timed_in_verify.py` entries' margins, measured alone only (the tightest 4.6x),
  under a loaded `make verify`: `DROP_MEASURE_DEADLINES=1`, then `python -m tools.timing_scan --measured` — B21a
  report §3, §5 — with the owed full `make verify` (B18's row), before the demo
- [ ] B21c: in the owed full `make verify` (B18's row, loaded), watch
  `test_bid_concurrency.py::test_many_bidders_one_drop_seq_contiguous`, `test_b09d_flood.py` and `test_bid_soak.py`:
  every HTTP bid in the tests now carries the server-side 3 s ceiling (outside `tools/timing_scan`), and these queue
  many in-process bids on one drop from the route's first dependency. A 503 with a `BUSY` / `CEILING` timing there is
  the ceiling, not a lost bid: give that rig a larger `bid_decision_ceiling_ms` (assumed fix) — B21c
  concurrency-clock N4 (left), report §8 — with the owed full `make verify`, before the demo
- [ ] B20a, B13a: re-measure `timed_in_verify.py`'s `test_joins_racing_the_start_land_before_it_or_live` (bound
  500 ms; its 33 ms seen predates B20a; 42–72 ms alone after it, 818 ms under load ~50, report §2):
  `DROP_MEASURE_DEADLINES=1` at the owed full `make verify` (B18's row), then `python -m tools.timing_scan
  --measured`; 675 ms in B22g's reviewer run, on battery at load 27–35 (B22g's §3 row) — concurrency-clock MINOR 4 —
  with that verify, before the demo
- [ ] B22c, B13a: re-measure `tests/integration/test_reminders.py::test_reminders_on_the_db_clock` (moved from the
  1-minute to the 15-minute window; its `timed_in_verify.py` entry keeps B10's 50.6 ms worst, not re-measured):
  `DROP_MEASURE_DEADLINES=1` at the owed full `make verify` (B18's row), then `python -m tools.timing_scan
  --measured` — concurrency-clock NIT 4 — with that verify, before the demo
- [ ] B21e: in the owed full `make verify` (B18's row, loaded), watch
  `tests/integration/test_admin_lifecycle_api.py::test_resume_needs_a_second_admin`: on `82871be`, at load 4–12, the
  resume's approval answered 503 `INTERNAL` from lifecycle's own guard (`lifecycle.clock_behind`, `behind_ms` 11: the
  database clock read 11 ms behind the pause just made, B21b's rule), a container clock step, not B21e's key. B21f's
  time floor (`8dfaf28`) changed the resume since (it passed on `0bac28a` and `d10b602`). If it fails again: the test
  retries the approval after `Retry-After`, as a client does; the guard stays — B21e report §3, §6 — with that
  verify, before the demo
- [ ] B27: `make dev` (`tools/dev.sh`) by hand with `TELEBIRR_PRIVATE_KEY_PATH=` in `.env` (criterion 1's last
  clause: the preflight it runs was checked, the script itself not), the owner, once, on their own `.env` — B27
  report "Gates not run" — before drop-frontend's real-backend e2e relies on it (assumed; the report names no point)
- [ ] B19a and B23e, at the first staging deploy, in this order: the share host's DNS and TLS; the ingress's share
  server (`DROP_SHARE_HOST`, `DROP_SHARE_READS_RATE` / `_BURST`, `drop/tls_share.conf`:
  `infra/deploy/nginx/README.md`); then the API with `SHARE_URL_TEMPLATE=https://<share host>/d/{code}` (from
  `…/drop?id={drop_id}`; since 0.13.14 staging and production refuse any other template, B19a's
  `…/drop?code={code}` included; a link shared before the API step gets a `no-store` problem+json 404). 0015
  applied between drops (it refuses, 55006, while one is LIVE or PAUSED), with drop-frontend's 0.13.7 build (§2);
  in one deploy with B26a, 0015 and 0016 both between drops, then the server (the row below) — into
  `docs/runbooks/` with the owner's runbook review (B12 criterion 3) — B19a report Follow-ups 3, B23e report §7.2,
  CHANGELOG 0.13.14's deploy order — before B19a reaches staging
  Render has no ingress or share server: links open once drop-frontend's host forwards /d/<code> to /v1/share/<code> (§2); the nginx part stays for production (B28).
- [ ] B26a, at its first staging deploy: 0016 refuses while a drop is LIVE or PAUSED, both ways (up and down), so
  apply it between drops, then deploy the server; no mixed server versions while a drop runs; never roll the server
  back below 0.13.11 while a drop past its own old stop (`startedAt + pausedTotalMs + maxDurationS`) is LIVE or
  PAUSED (cancel it first; the downgrade refuses over such a drop); into `docs/runbooks/` with the owner's runbook
  review (B12 criterion 3) — CHANGELOG 0.13.11's deploy order, concurrency-clock MINORs 1–3 — before B26a reaches
  staging
  On Render: in docs/runbooks/render-staging.md (B28). Stays open until the owner's first staging deploy.
- [ ] **B21f, at its first staging deploy:** 0020 refuses (55006) while a drop is LIVE or PAUSED, both ways.
  - Apply it between drops, then deploy the server, with no drop starting in between.
  - To undo: roll the code back first, then 0020, only between drops (concurrency-clock MINOR 1).
  - A deploy or rollback while a drop is PAUSED also leaves a half-written pair (`lastSeq` on only one of the two
    rows). B21i's `bid_hash_chain` extends nothing for it, so a pause longer than the time left can raise a false
    `error` at 02:00. The between-drops rule prevents it. If that rule ever bends, read a half pair by time, as
    rows from before B21f — B21i plan §1.4, report §6.
  - It goes into `docs/runbooks/` with the owner's runbook review (B12 criterion 3) — 0020's docstring, ADR-002's
    B21f amendment — before B21f reaches staging.
  On Render: in docs/runbooks/render-staging.md (B28). Stays open until the owner's first staging deploy.
- [ ] **B22e, at its first staging deploy:** 0021 refuses (55006) while a drop is LIVE or PAUSED or a SCHEDULED
  one starts within 5 minutes, both ways. Apply it between drops, then the API (it reads the new column). To
  undo: roll the code back first, then 0021, between drops; a downgrade that failed after dropping the index is
  finished, or the index built by hand (0021's docstring). Watch the build in `pg_stat_progress_create_index`;
  an INVALID index from a cancelled build is rebuilt by re-running the upgrade. Into `docs/runbooks/` with the
  owner's runbook review (B12 criterion 3) — CHANGELOG 0.13.29's deploy order, concurrency-clock MINOR-1, NIT 4
  — before B22e reaches staging
  On Render: in docs/runbooks/render-staging.md (B28). Stays open until the owner's first staging deploy.
- [ ] **B23c, at its first staging deploy:** set `MEDIA_HOST` first (staging refuses to start without it; §2's
  media row), then migrate 0022 outside a drop's closing window (no LIVE drop near its deadline: 0022 waits at most
  2 s for `awards`, a close meanwhile waits behind it and late bids may get 503 for those seconds; on 55P03 retry),
  then the API (a 0.13.29 API runs on the new schema). To undo: roll the code back first, then downgrade. Into
  `docs/runbooks/` with the owner's runbook review (B12 criterion 3) — CHANGELOG 0.13.30's deploy order,
  concurrency-clock MINOR 1 — before B23c reaches staging
  On Render: in docs/runbooks/render-staging.md (B28). Stays open until the owner's first staging deploy. MEDIA_HOST is render.yaml's placeholder until §2's media row is answered.
- [ ] **B20c, before it reaches staging** (dev counted at B20c's close, 29 Nov 2026: 0 breaks, 0 exclusions
  running): `SELECT count(*) FROM user_limits WHERE break_until > now()` on staging before its deploy. If it isn't
  zero, tell the owner: with safer play off those breaks stop holding joins and bids (ADR-021 §6; nudges stay
  silent, plan D2) — B20c security-privacy NIT 1, report §4 — before B20c's first staging deploy
  Trivially 0 at the first deploy (a fresh database): remove the row then (B28).
- [ ] B23e: the share previews checked by hand on staging, with the page's copy (plan D5's draft: by state,
  English, O8): WhatsApp, Telegram and Facebook Messenger each show the tags, the 720 px WebP image and the copy,
  and a tap opens the app. The preview-agent list (`app/modules/public_log/share_page.py`) is an assumption until
  then; Pinterest and Snapchat are left out on purpose (their in-app browsers carry those names), so their
  previews are generic (security-privacy NIT 7) — B23e report §7.1, plan §8 — at M6's copy review (TDD M6), after
  the B19a and B23e staging row above; before the pilot (assumed: the report names no milestone)
- [ ] The owner's call on impersonation and handle reuse: reserved names (`DROP_Support`, `Telebirr`, `Admin`,
  `Official`) refused at sign-up and rename, apart from O13's blocked words (empty for the demo, B16c D1), and
  look-alike handles (`SeIam_42` beside `Selam_42`: a skeleton column and index, a migration) — B16c
  security-privacy NIT 1; the owner at B16d's plan gate, its D1, 27 Nov 2026: before launch, with the look-alike
  check. With them, B16e's D3 (a freed handle is free for anyone at once: the owner's standing approval, 27 Nov
  2026, for the demo) and its security-privacy M2 and M3: hold a freed handle for its owner N days (a stolen session
  renames the victim and takes the old handle; a table, a migration: B16e plan D3); never re-issue a handle that is
  in an awarded drop's bid log, or freeze a winner's handle (a past drop's result shows the new handle, its log the
  old one); an audited support action to reset a handle or its 30 days (today the victim waits 30 days); optionally
  the session re-checked after the rename's user lock; and sign-up's handle rule moved after its replay, as the
  rename's now is (contract-keeper MINOR 2: a stored 200 would turn 422 once O13's blocked words exist) — B16e
  report §3, §5, §7 — before launch (sign-up's rule order before O13's blocked words are filled)
- [ ] Telebirr login (phase 2): a rename's audit row keeps the old handle in `previous`, which can be a
  telebirr-made `Name_NN` (a KYC first name) in the hash-chained log; kept, as support's only record of who held a
  handle (sign-up audits none), which M2's reset needs — B16e security-privacy N2, report §7 — on telebirr login's
  checklist, the owner's call before it is built

## 4. Follow-ups by the task that should take them

drop-frontend's contract requests (`../drop-frontend/docs/contract-requests/`) go to the task the V2 joint plan
names (Appendix B, 25 Nov 2026). 004, 007 and 016 are done and closed there.

### tools/selection.py (no task yet: the next task that changes it)

- [ ] `HTTP_STACK` leaves out `app/shared/shared_reads.py`, the shared-read cache middleware every request passes,
  while CLAUDE.md calls "`app/entrypoints/api.py` and its middlewares" a perf path: a change to `shared_reads.py`
  alone selects no perf test. Add it to `HTTP_STACK` (and check `api.py`'s other middlewares against the list), or
  narrow CLAUDE.md to the listed files: the owner picks (CLAUDE.md is theirs) — B34a plan §8 conflict 1, report §6
  — the next task that changes `tools/selection.py`, or before a task changes `shared_reads.py` without `api.py`.
  **Trigger met by B37** (8 Dec 2026: `shared_reads.py` changed, `api.py` not; its perf owed by hand, §3's B37 row;
  B37 plan D4 left the pick to the owner, since `test_b13_gate.py::test_claude_md_names_make_gate_and_its_perf_paths`
  ties every `HTTP_STACK` path to a CLAUDE.md line) — the owner's pick, before the next task that changes
  `shared_reads.py`
- [ ] A finer fallback rule for `pyproject.toml` (a `[tool.*]` table that isn't pytest's runs no slow test), if
  shared ground stays common: five of the last nine merges touched `tests/conftest.py` or `pyproject.toml`, and so
  would run every slow test — B13b report Follow-ups 5; the owner left it out of B13d (D3) and B13e (26 Nov 2026) —
  the owner's call
- [ ] Trigger links are one level (a trigger's own writes aren't followed: `trigger_links`) — B13d report
  Follow-ups 4 (inherited from B13b); its inline-conftest half done by B13e — the migration rule
- [ ] B13d `07df797`'s two NITs, left by B13e's concurrency-clock re-read: an inline `/* */` comment before a DO
  block's statement is unread; `LEFT JOIN {t}` and `WHERE … FROM {t}` fragments aren't read as SQL; none in the
  tree today — B13e report Follow-ups 3 — the table rule's SQL reading
- [ ] Method-level reach for a class: `ApiRig` is one symbol, so any `tests/_api.py` name reaches ~1,389 slow tests
  (the `api` fixture alone 404) — B13e report Follow-ups 2 — only if a gate shows a `tests/_api.py` change at
  near-full reach (B16c, B16a and B19a changed no `tests/_api.py`; B16a's 1,936 of 2,133 slow tests came from the routes
  rule: every test that logs in or makes a drop through `tests/_api.py` names an `auth`, `admin`, `users` or
  `wallet` route, B16a report "Gates"); B20c changed `tests/_api.py`'s `api_settings`: its owed gate (§3) will show
  the reach
- [ ] The walk's named gaps (the docstring's "Not seen"): `setattr` on another module (`tests/_deadlines.py`'s
  wraps, only under `DROP_MEASURE_DEADLINES=1`), names through computed strings or `getattr`, a pytest hook inside
  a conditional block; none misses a test today — B13e report Follow-ups 4 — when one does
- [ ] `known_tables` keeps a table an upgrade drops and a renamed table's old name, so
  `tests/meta/test_data_tables.py` fails loudly (never a miss) — B13f review n2 — when the first drop or rename
  lands
- [ ] `_with_constants`' scoping is looser than Python's (class attributes, comprehension names, `with/except
  … as`, `:=`, a function-level import); never narrower than main — B13f review n1 — the table rule
- [ ] `tests/_claims.py` `counts` names its tables through `*tables` and a default tuple, which the helper
  rule can't read (older than B13f) — B13f report Follow-ups — with the walk's named gaps
- [ ] `table_owners` reads "on <table>" in a string that isn't SQL (the old :128 kind) as SQL, so prose makes
  its file an owner; over-reach only — B13f report Follow-ups — the table rule's SQL reading
- [ ] `check_all` reached through fixtures isn't followed: a change to `app/modules/invariants` doesn't select the
  files that use the `pay` fixture (`tests/_payments.py`, loaded as a conftest plugin) or `_notify.invariants_clean`
  (a lazy import) — at B12c `test_b15_clock_step.py`, `test_bid_wallet_wait.py`, `test_bid_ceiling.py`,
  `test_payment_webhook.py`, `test_b09g_no_returns.py`, `test_admin_claims_api.py`, `test_claim_jobs.py`; one of them
  failed until a review caught it (B12c concurrency-clock MAJOR 1). A path rule (invariants → every file using those
  fixtures) or fixtures followed in the graph; until then a task that changes the invariants (B12d did, B12i next) adds them with
  `EXTRA=` — B12c report §6 item 3 — the next task that changes `tools/selection.py`

### B20e (held with phase 2's top-ups)

- [ ] Optional hardening: the database as a second check of ADR-021 §4's property (a per-transaction
  `set_config('drop.safer_play', …, true)` from the paid paths and a trigger refusing `BID_DEBIT` / `ENTRY_FEE_DEBIT`
  in production unless it says on). It needs a migration on `ledger_entries` and new SQL in the drop-locked
  transactions, so every perf test. It would also see a `deployment` row the migrator changes under running
  processes (B20d plan §5 risk 2). Rejected for now — ADR-021's B20d amendment, B20d plan D1, §5 risks 1–2 — the
  owner's call at B20e's plan gate, else before real money

### B21j (B21h's part B)

- [ ] 020, rest — plan Appendix B, B21c's split, B21e plan §4; the sign-in and the sign-up done in B21h part A
  (`cda591f`) — B21j (B21h's spec scope 1, 3 and 4; criteria 1 for the leave, 2 and 4): the leave
  (`lock_key_nowait` and a `KeyBusy` 503; a bid-path perf path: `make perf AB=main`, after the perf on main,
  `make perf AB=788b43c`); the top-up create (D1, the owner's); the root `x-pending` gone (B21e criterion 5 in
  full); `OWN_IN_PROGRESS_RULE` losing the leave (and the top-up if D1 = A); 020 answered in full
- [ ] The top-up's new-orders slot (`lock_key(user, "topups")`) is a predictable text in the keys' lock space (a
  crafted colliding key could tell "a top-up is being created now"; not reachable while user ids stay private):
  give it a lock space of its own — B21e concurrency-clock NIT 9, security-privacy NIT 4 (the auth half, security
  NIT 6, done in B21h: no lock added) — B21j scope 3, with D1 (held with phase 2 if the top-up is)
- [ ] `registrations.service.count_active` has been unused since B25a, and its docstring still names the funding gate:
  remove it or fix the docstring (a bid-path module, kept out of B25a) — B25a concurrency-clock NIT 3 (left), plan D8,
  report §6 item 3 — B21j (it changes `app/modules/registrations` for the leave)
- [ ] Optional, descriptions only: three long lines in the contract files, and the reminders' "as their window
  opens" (within about 5 s of a publish made inside the window; the next clause says so) — B25e contract-keeper's
  re-read on `6fe71b2`, report §4 — B21j's 0.13.41, if it edits those texts. Also optional (concurrency-clock's
  re-read, `e40a4b0`): `test_every_app_call_passes_the_lead` misses a call through an aliased import (mypy covers
  the service layer)

### B23f

- [ ] 011, rest: the delivery photo on `Winner.deliveryPhotoUrl` (the consent is served since 0.13.30, B23c) — plan
  Appendix B — request 011 then answered in full
- [ ] The delivery photo re-encoded without metadata (EXIF, XMP, ICC, GPS), served from DROP's host only,
  unpublished within a minute of a withdrawn consent (the host and never-a-proof-URL halves done in B23c) — B17
  security-privacy, 0.13.0's photo rules — B23f's scope; its plan waits on §2's media row
- [ ] B23c's review findings left for the publish, each in B23f's spec: security-privacy M3 (a SUSPENDED or CLOSED
  winner can't withdraw: publish only while ACTIVE, or clear the consent at close), M5 (no takedown:
  `public_photo_url` is set once), M6 (the source store not public, fetch hardening, a content check against the
  proofs); NITs: `deliveryStatus` tells a poller the handover time (the owner chose B knowingly), `show: false`
  shares the `claims` bucket — B23c report §4 — B23f
- [ ] `_never_a_proof` reads every recorded proof URL on each DELIVERED with `publicPhotoUrl` (one row per
  delivered claim, fine at launch size): an index or a hash column if it grows — B23c report §6 — B23f, with the
  content check
- [ ] Optional: a race test of the photo consent against the forfeit job and DELIVERED (all serialize on the drop
  row: correct by construction) — B23c concurrency-clock NIT 4 (left), report §4 — B23f, with its publish path

### B32

- [ ] `closed` carrying the winner's bids and spend, so live viewers skip the result read: not taken at B31's scope
  (B31 shares an ended drop's `/result`; the viewer's own outcome is already on the client) — drop-frontend's cost
  proposal 4, B31 spec — B32 criterion 1 (`closed`'s optional `winnerBidsUsed`, `winnerSpentSantim`; request 026);
  moved from No task yet at B30a's close

### B12a

- [ ] A drop-length metric and alert (no hard stop since B26a's 0016; pause and cancel are the only guard, CHANGELOG
  0.13.11), and the TOO_LATE rate per phase (the 0:10 "Last call"
  on slow 3G) — plan §8 — before the pilot
- [ ] `scrub_span` (`app/shared/observability.py`) copies span attributes unscrubbed, so `http.target`, `url.path`
  and OTel's `http.url` (its query unquoted) keep a typed by-code path, a `/winners?q=` search and a
  `/wallet/ledger?q=` search (B24: 1–32 letters, digits and `-`, so a typed phone number fits), and Sentry's raw
  `request.query_string` misses a percent-encoded number. Fix: `redaction.scrub` over string attributes after
  `unquote_plus`, and drop or scrub `request.query_string` — B19a security-privacy MINOR 1's optional half (report
  Follow-ups 4); B23a security-privacy MINOR 3's rest (report Follow-ups 2); B24 report Follow-ups 4 — before traces or Sentry are on in any
  hosted environment, staging included (a MAJOR then, the reviewer says; `OTEL_EXPORTER_OTLP_ENDPOINT` defaults to
  empty)
- [ ] The KYC name's copy in `prize_claims.recipient_name` is kept indefinitely (B10's behaviour, stated in the
  contract), while a typed name is NULLed with the phone 90 days after the claim ends (B23d D7);
  `users.display_name` is overwritten on a KYC refresh, so an old KYC name may live only in `prize_claims`. The
  owner's call: (a) purge the KYC copy at 90 days too (the handover evidence stays in `proof.idChecked` and
  `agentId`; a new migration: 0017's `prize_claims_name_until_purge` CHECK and the guard allow NULL only for a
  typed name), or (b) write the copy's evidence purpose and retention into TDD §8.2 — B23d security-privacy MINOR
  2 (left), report §7.2 — the owner's call before the pilot (assumed); then B12a's purge work
- [ ] The stuck-claim invariant (`app/modules/invariants/service.py`: UNCLAIMED or UNREACHABLE an hour past
  `claim_deadline`) misses claims still open past the deadline in DETAILS_CONFIRMED, CALLING or CALLBACK_REQUESTED:
  alert on them too; V14's agent UI should tell agents not to type names into notes or reasons — B23d
  security-privacy NIT 6 (pre-existing, left), report §7.5 — B12a's alerts, before the pilot (assumed); the UI hint
  with V14
- [ ] `infra/README.md`'s `live_session_check_failed` alert line describes the recheck only: say that
  `check="connect"` refuses sockets (1013) and `check="recheck"` closes none — B21g security-privacy N2, report §7
  — B12a, or the next task that changes `infra/README.md` if that comes first
- [ ] Expired inbox rows (past 90 days) wait up to an hour for `purge_old_notices` (hourly, in batches of
  1000). Reads already hide them and nothing returns them. Add the inbox purge to B12a's purge metrics (rows
  deleted, the oldest row's age), with an alert if a backlog builds — B22a security-privacy NIT 2 (left),
  report §4 — B12a's purges, before the pilot (assumed)
- [ ] The in-progress 503s are neither logged nor counted (`KeyBusy` since 0.13.22, and the join's
  `JOIN_IN_PROGRESS`): a metric by route, never carrying the key, so a client's resend storm or a stuck first request
  shows — B21e concurrency-clock NIT 6 (left), report §6 — with B12a's metrics, before the pilot
- [ ] The SMS provider is watched by warnings and one Sentry message: alert on `sms.afromessage_failed
  reason=REFUSED http_status=401` (a wrong, revoked or expired token; AfroMessage's docs say nothing on its
  lifetime; every code is voided and the OTP request answers 503), on "sms budget spent: login|notices" (Sentry,
  once per spell), and on the share of `maybe_sent` failures (notices FAILED `MAYBE_SENT`); delivery rates need
  B16f's delivery state — B16b plan §8, report §1 — B12a's alerts, before a hosted phone demo relies on real SMS
  (assumed; before the pilot at the latest)
- [ ] The API's own timing, so a next staging measurement can split the API from the players' side (B30a couldn't:
  the API runs no stall meter and logs no request time, `--no-access-log`): (1) the gateway's loop-stall meter
  (`run_loop_watch`, `app/modules/live/health.py`, already in `live`'s interface) in the API's lifespan too; (2) a
  slow-request line for a request over 1 s: the route template, the status and the ms, never an id, a query or an IP;
  (3) optionally `STALL_MS` 1 s → 0.5 s in both processes, for sub-second spells. S; the middleware is on the HTTP
  stack, so `make perf AB=main` — B30a report §2.2, §5 item 4 — with B12a's metrics, before the pilot; sooner only if
  the owner wants 4 Dec's slow reads settled (the same `api.py` middleware stack as B28b's `BodyCap`)

### B12b

- [ ] An encoded control character in the path (`%0a`, `%0d`, `%09`, e.g. after `/votes`) passes both the edge's
  refusal regex (`infra/deploy/nginx/templates/drop-public.conf.template`, the `$request_uri` checks) and the API's
  (`app/entrypoints/api.py`) to the same handler: add them to both servers' refusal lists, with an ingress test.
  Harmless today (the same route answers), but it is a change for every path — B34b security-privacy NIT 3 (left),
  report §6 — with B12b's ingress work
- [ ] The rate-limit work covers the OTP routes too (`/auth/otp/request`, `/auth/otp/verify`, `/auth/signup`,
  `/handles/check`, `/handles/suggest`), next to B16's own per-number and per-IP caps — plan §5 — take after B16
- [ ] The bid log's clock-marks read (`_CLOCK_MARKS` in `app/modules/public_log/repo.py`) reads every ENGINE start
  and ADMIN resume audit row of the drop with no `LIMIT`. Bounded today by how often admins pause a drop; cap it (or
  null the drop past a cap) if pauses ever become automatic — B38 security-privacy NIT 1 (left) — with B12b's
  read-cost work, or the next task that changes `public_log/repo.py`
  merges
- [ ] A per-admin rate limit on support's revoke (`POST /admin/users/{userId}/sessions/revoke`), as the admin user
  search has — B16d security-privacy NIT 8 — the owner's call, before any hosted admin console
- [ ] The claim's `{contactPhone, recipientName}` request hash (B23d) in `idempotency_keys` (append-only, since
  B10): an HMAC with a server secret kept outside the database, so the key table or a backup can't be matched
  against phone numbers, or by dictionary against a purged typed name. Dropping the name from the hash isn't the
  fix: a same-key request with another name would replay (rule 5) — B17 security-privacy (left, pre-existing);
  B23d security-privacy MINOR 1 (left), report §7.1 — before any phone-account winner claims in a hosted
  environment
- [ ] Hosted Postgres sets `log_error_verbosity = terse`: a CHECK failure's DETAIL prints the failing row,
  including a claim's contact phone and typed name — B23d security-privacy NIT 5 (pre-existing, left), report §7.4
  — into `docs/runbooks/` with B12b's hardening, before a hosted database takes real claims (assumed)
- [ ] CORS headers on the ingress's own answers (400, 403, 404, 413, 429): an exact `map $http_origin` from the same
  allowlist, `add_header … always` in `problem.conf`, `Vary: Origin` — B18 security-privacy M6 — before any
  deployment where the mini-app's origin differs from the API's (the contract says they lack them today)
- [ ] A CLOSED or SUSPENDED user's opted-in mask stays published (bid log, live view, `DropResult.winnerPhoneMask`
  since 0.13.9 and `Winner.winnerPhoneMask` since B23a, both through `public_identities`) though they can't log in
  to opt out. Fix: null the mask unless `status = 'ACTIVE'` on every mask read, or clear `show_masked_phone` at
  close or suspend; its test asserts `GET /winners` too — B19b security-privacy MINOR 2 (pre-existing; B19b adds one
  more place it shows), report Follow-ups 2; B23a report Follow-ups 3 — before the pilot (assumed), and before any
  code writes those statuses
- [ ] The share host's per-address zone (`DROP_SHARE_READS_RATE` / `_BURST`) counts people's 302s too, so a viral
  link behind one carrier-NAT address shares one bucket with the crawlers. Tune it with a load scenario for a
  shared link's rush, or limit only preview User-Agents at the edge (a second copy of `share_page.py`'s list) —
  B23e security-privacy NIT 6 (left; the nginx README says keep it generous) — B12b's rate-limit work, before the
  share host takes real traffic (assumed)
- [ ] The unused per-IP ticket limit since tickets need a session: `rate_limit_ticket_ip_count` / `_window_s`
  (`app/shared/config.py`), `Limits.ticket_ip` (`app/shared/ratelimit.py`) and their unit test line, removed —
  B21a report §8 — B12b's rate-limit work, or the next task that changes `ratelimit.py` or the config's rate limits
- [ ] The API's database role can write the inbox. The API and the worker share `drop_app`, so the API is also
  granted the inbox's INSERT, the OUTBID upsert and the purge's DELETE. Only the fixed statements and 0019's
  guards hold it back (a DELETE only past 90 days, read marks forward only). The fix is a worker role (INSERT,
  UPDATE, DELETE) apart from the API's role (SELECT and the read-mark UPDATE). That is role separation for
  every table the worker writes, not the inbox alone — B22a security-privacy NIT 7 (left), report §4 — B12b's
  hardening, the owner's call, before the pilot (assumed)
- [ ] Optional: a host-like recipient name (`www.example.com`, a TLD-like `.xx` tail) passes `CLAIM_NAME_RULE`
  (recorded in `tests/unit/test_claim_schemas.py::test_a_name_that_looks_like_a_host_is_allowed`): a server-only
  refusal in `ClaimIn` (`app/modules/claims/schemas.py`), no change to the contract's pattern; V14's console never
  renders the name as a link — B23d security-privacy NIT 1 (left), report §7.3; B23c left it (a new 422 on the
  claim, with false positives, outside the photo's review: its report §6) — B12b's hardening, or the next task
  that changes `ClaimIn`
- [ ] A per-user rate limit on `GET /drops/{dropId}/me` (it has none; pre-existing; B23b adds at most one indexed
  read of ≤ 10 rows, only for a registration with bids) — B23b security-privacy NIT 4 (left), report §4 — B12b's
  rate-limit work, or the next task that changes `registrations/router.py`'s `/me` route
- [ ] Read CF-Connecting-IP when the peer is in 10.0.0.0/8 (D4's residual: through a Cloudflare Worker a caller
  picks their own per-IP key; the per-number caps, the SMS budget and OTP_ALLOWED_NUMBERS still hold).
  `app/entrypoints/api.py` is a perf path — B28 plan D4, report §6 — before the pilot, or at once if the probe shows
  a different chain
- [ ] /docs and /openapi.json off outside dev (api.py hides them only in production; on staging they list the admin
  routes; pre-existing) — B28 report §6 — with the row above (same file)
- [ ] A read deadline for request bodies, framed or not (production's nginx has `client_body_timeout`; staging has
  none): a head with `Content-Length` and no bytes, or since B28b a chunked head with no chunk (now on routes without
  a body too), holds its request as long as the client likes; FastAPI's own read never had a deadline. A setting,
  the plan picks where (`BodyCap`'s pre-read, the framed path's `receive`, or the server); `api.py` is a perf path —
  B28b security-privacy m2 (deferred, reason accepted; since the admin cap rose, up to 128 KiB held per stalled
  connection on the admin service), report §6 item 2 — with the two rows above (same file), before the pilot
  (assumed); sooner if staging's API is seen held by slow clients
- [ ] Redis ACLs (criterion 3's documented ACL): the API's Redis user needs SUBSCRIBE on `drops` (B31a: each public
  API process subscribes to the relay's `drops` channel to end its shared drop copies). Without it the feed gets
  NOPERM and retries with a warning each second, and the copies fall back to N (5 s) with no other sign. Grant
  it, and add a test or a check that the API's user can subscribe — B31a concurrency-clock NIT 9, report §6 item 4
  — B12b, with its Redis ACLs
- [ ] Optional: an IP allowlist for the staging admin service (`drop-staging-admin`, B28a). Unforgeable: Render's
  inbound IP rules for web services (at Render's edge, IPv4 CIDRs, the Blueprint's `ipAllowList` on the service),
  but only on a Scale or Enterprise workspace (render.com/docs/inbound-ip-rules; not this workspace's plan).
  Otherwise a setting, off by default, checked in the admin token dependency (not the HTTP stack, so no perf path),
  answering 403 `FORBIDDEN`, only after the `CF-Connecting-IP` row above (until then a caller through a Cloudflare
  Worker picks the address). Either way a contract patch (0.13.39 says staging has no allowlist 403); the owner's
  address changes on mobile networks — B28a plan D5, report §6 item 1 — if the admin URL is misused, or before
  anyone outside the team holds a staging admin token
- [ ] Admin-call logging (staging's admin API is public since B28a): every laptop token carries the same `sub`
  (`tools/staging_admin_token.py` `STAGING_OWNER_ID`), `jti` is required but never logged, and there is no access
  log, so after a leak the owner can't tell another's admin calls from their own. Log `admin_call` (`jti`, `sub`,
  role, route template, request id) on each accepted admin request and a rate-capped `admin_token_rejected` (a
  coarse reason, never the token); optionally `jti` in `audit_log`'s data. With it, the "only through the admin
  ingress" wording in `app/modules/auth/admin.py`'s docstring and `app/shared/config.py:162` (production only since
  B28a) — B28a security-privacy m3 and n3, contract-keeper NIT 6, report §6 item 5 — before anyone outside the team
  holds a staging admin token
- [ ] The staging admin service holds two private keys it never uses (`jwt_es256.pem`, signing players' tokens, and
  `telebirr_merchant_private.pem`): secret files belong to `drop-staging-private`, and `check_key_files` requires
  all five. Per-command key lists in `tools/render_launch.py`, a verify-only user key on the admin surface in
  `build_resources`, the two private keys in a third group linked to the API and the worker only. Small: the public
  API holds both already — B28a security-privacy m4, report §6 item 6 — with the next render.yaml change that
  touches the groups or the launcher (B25e's one `MIN_START_LEAD_S` line on `drop-staging-admin` didn't take it)

### B12i (B12d's part B, and its report §6 item 1)

- [ ] `bid_hash_chain`'s placement, the rest (`app/modules/invariants/service.py`). Flag each disagreement
  between a resume's `lastSeq` and its time on its own: bid k's `accepted_at` ≤ its following pause's `pausedAt`,
  and the resume's time ≤ bid k + 1's `accepted_at`, with order checks before the first bid (the start row as bid
  0, B12d) and after the last. That also catches a bid forged to another time that still meets its bound
  (harmless to the outcome). Optionally, a warning kind for a pair whose `resumedAt` differs from `pausedAt +
  pausedMs` (D2: today it extends nothing and goes unseen unless a bid needed that resume) — B21i plan §1.3, §1.4,
  report §6; B12d criterion 2, left at its plan — B12i (criterion 1)
- [ ] A started drop has its ENGINE `drop.started` row: an invariant like `cancel_unaudited` (a drop with
  `started_at` has exactly one, and its `startedAt` = `drops.started_at`). B12d's review fix (`fc56ba8`, MINOR 1,
  NIT 3) already flags three cases outside dev and test (`_STAND_IN_ENVS`): a drop with bids and no start row, a
  second start row, and a start row off `drops.started_at`. The invariant would also cover drops without bids,
  and would remove D1's dev/test fallback (bid 1's stored `deadline_after` trusted). It needs the stand-in start
  (`tests/_bidders.start_drop`; `git grep`: 87 test files import it or call a `start_drop(`), `tools/seed.py`,
  `tools/seed_drop.py` and the tests that move drops to LIVE with `move_status` to write the row. So its gate is
  wide (nearly every slow test), and the shared dev database's ~143 drops with bids but no start row (B12d report
  §2: 176 with bids, 33 started by the engine) need a decision: re-seed, or keep the fallback for older drops.
  Detection only — B12d plan D1, concurrency-clock MINOR 1, report §6 item 1 — B12i (criterion 2; its own part
  if B12i runs L)
- [ ] Optional: an invariant (or start-up check) that `registrations_user_drop_idx` exists and is valid and ready
  at head (`pg_index.indisvalid`, `indisready`). 0021 only moves the version once the index is valid, but a later
  failed `REINDEX CONCURRENTLY` or a hand repair can leave an INVALID index that Postgres never reads, so
  `GET /me` and `GET /me/drops` silently fall back to the scans 0021 removed — B22e concurrency-clock review
  (left, report §4) — B12i, optional
- [ ] Optional: the old gate's refunds checked against its ENGINE `drop.postponed` audit row's `refunds` and
  `refundedSantim` (count and sum), on top of B12c's transaction window in `refund_without_cancel`. Left again by
  B12d (its D6): nothing has written these rows since B25a, B12c's window already bounds them, and the data shape
  is `tests/_drops.legacy_gate_postpone`'s audit row — B12c ledger-money FYI, report §4 — B12i, optional (same
  module; puts ledger-money on the panel if taken)
- [ ] `tests/integration/test_b15_clock_step.py::test_a_bid_forged_past_a_following_resume_is_flagged` (B21i's test)
  fails with an extra `spend_counter_mismatch` when run near Addis midnight: it forges bid 2's `accepted_at` ~20 min
  after the resume, which can land on the next Addis day (assumed cause: the bid's Addis day then differs from its
  `spend_counters` day). Fails the same on main: a time-of-day flake, not a B38 change. Fix in the test (freeze the database clock
  away from midnight, or forge within the same Addis day), not in the invariant — B38 concurrency-clock review (found
  on `task/B38`), the caller's note — B12i (same invariant and its tests), or the next task that touches
  `test_b15_clock_step.py`; before the owed `make gate` / `make verify` runs, which select it

### B12e (from ### B12c: the money triggers, its own migration)

- [ ] An index for `GET /winners` (its sort and `q`'s ILIKE run unindexed): a migration, `drops (closed_at DESC,
  id DESC) WHERE status IN ('AWARDED','FULFILLED','FORFEITED')`, and a trigram index on `products.name` if search
  grows; a B12 load scenario for the Winners tab rush. `drops` is a bid-transaction table, so B13d's rule runs every
  perf test — B23a security-privacy MINOR 2's rest, plan §5, report Follow-ups 1 — B12e (in its migration, paid once with
  the triggers' perf run), before the pilot. B37 added a second pass over the same rows: the stats and chips count
  (`_WINNER_GROUPS`, `app/modules/public_log/repo.py`, one per process per 10 s, 2 s limit); its `EXPLAIN` (2.0 ms
  over 223 won drops, seq scans of `registrations` and `awards`) is in B37 report §2: the index should serve it too
- [ ] An anonymous `GET /drops?status=results&kind=kit` page reads past every final product drop when kits are rare
  (the kind is tested on the joined product, B33 plan D7: no index); an unsigned cursor misses the 5 s shared copy,
  and `GET /drops` has no statement timeout. Options: copy `kind` onto `drops` at create with an index (a drops
  migration: every perf test, paid once here); or drive the kit page from `products` with a `drops (product_id,
  status, start_at)` index (B29 NIT 9's index too); or a statement timeout with a 503 (B12g's timeout, once B12h
  puts 503s in the contract) — B33 security-privacy MINOR 2 (left), report §6 — B12e, before the pilot (assumed)
- [ ] Optional: a concurrency test that applies a migration's upgrade under load and checks that the worst wait
  stays under `lock_timeout` (2 s) plus a margin: asked for 0024 under a join loop; B12e's spec does it for its migration
  under a bid loop — B25d concurrency-clock review (optional test), report §6 item 3 — B12e (`tests/concurrency/`),
  optional

### B12f (from ### B12c: cancel and admin lifecycle at launch size; after B12e)

- [ ] How long the postpone's approval holds the drop row while it writes its notices (DROP_POSTPONED and SMS rows
  in 500-row chunks in the approval's transaction, plan D2) is unmeasured. Add a `perf` test at 5,000 and 20,000
  ACTIVE registrants (the hold, and a join's wait behind it). If the hold is long, move the notices to the worker
  with a fan-out mark, as the reminder does — B25 concurrency-clock MINOR 2 (left: hardening after the features,
  the owner, 30 Nov 2026), report §4, plan §8 — B12f, before launch
- [ ] Race tests for the postpone's approval against the engine's start (the old start falls due while the
  approval holds the drop row) and against a join (`FOR SHARE` before the start): correct by construction,
  untested — B25 concurrency-clock MINOR 4 (left), report §4 — B12f (`tests/concurrency/`), before the pilot
- [ ] A SCHEDULED leg in `tests/concurrency/test_engine_failover.py::test_two_engines_one_award_per_drop`: two real
  engines start one drop once — B25a concurrency-clock NIT 4 (left), report §6 item 4 — B12f (`tests/concurrency/`),
  optional
- [ ] S4's re-measure of the cancel counts 0024's trigger: each `ENTRY_FEE_REFUND` / `DROP_CANCEL_REFUND` row now
  pays up to three index lookups (its debit, a bid fee's bid row, the drop) — B25d concurrency-clock review, report
  §6 item 3 — B12f (S4 at size)

### B12g (from ### B12c: when the database stops answering)

- [ ] `/config` under a saturated pool: each request still waits up to `DB_POOL_TIMEOUT_S` before it serves the last
  flags; a single-flight refill would spare the pool — B18 security-privacy (M4's nit). B31's `SharedReadCache`
  (`app/shared/shared_reads.py`) has a bounded single-flight to reuse (waiters wait at most `lead_bound_s`, then
  take over) — B31 report §6 — B12g, optional
- [ ] `api_engine` (`app/entrypoints/api.py`) sets no asyncpg `command_timeout` (nor a role `statement_timeout`):
  a read on a half-open connection (a failover, a network blip after `pool_pre_ping`) hangs until TCP gives up,
  minutes. Only `/winners` has a statement limit. B31's cache bounds how long other requests wait on such a read
  (`min(lead_bound_s, N)`), not the read itself. Set a `command_timeout` on the API's engine, above the slowest
  honest read, with its 503 path — B31 concurrency-clock re-read (a note, pre-existing); moved from No task yet at
  B12c's close — B12g (its statement-timeout item), before the pilot (assumed)

### B12h (from ### B12c: 503s in the contract; after B21j's contract bump)

- [ ] `/result` has no in-flight cap and runs more statements since 0.13.9: put it under
  `PUBLIC_LOG_MAX_IN_FLIGHT` or its own cap (a 503 + `Retry-After` in the contract first), and add a B12 load
  scenario for the result rush at a drop's end. Include a winner who shows the mask, and readers with a token: those
  results are never shared, so every such read reaches the database (B31 security-privacy NIT 4). The optional
  per-process cache is done (B31, merged `589980a`): whole anonymous result bodies for 30 s, never one with a mask;
  concurrent misses wait for the first — B19b security-privacy MINOR 1's follow-up, report Follow-ups 1; B31
  report §6 — B12h, before the pilot (assumed)

### B09f (parked)

- [ ] G3 loses "long exclusion": the balance waits in DROP, spendable when the exclusion ends; finance's by-hand
  payout stays for closed or suspended accounts and legal or regulator orders — ADR-016's amendment (B17a D1 = a,
  the owner, 26 Nov 2026) — at B09f's scope, when the owner unparks it
- [ ] `core.payments.in_final_phase` reads the last phase index: with Last call appended, top-ups during a joined
  drop now close only from LAST (60:00), not from FINAL (45:00). Dormant while `TOPUP_ENABLED` is off. The owner's
  call (PRD §7.2): close by kind FINAL / LAST (readable since B26b, 0.13.28: `core.schedule.phase_kinds` names every drop of 1–5
  phases, stored or by count, and `kind_at(kinds, index)` gives the phase's kind; None for 6–8 phases until B26c
  caps admin create at 5), or keep "the last phase" — B26a
  concurrency-clock MINOR 6 — at B09f's scope, before `TOPUP_ENABLED`
- [ ] `topups._assert_not_final_phase` blocks only users already in a final-phase drop; since B20a a non-member can
  top up in a final phase, join live and bid. Inert while `TOPUP_ENABLED` is off. The owner's call, with the
  `in_final_phase` row above (PRD §7.2) — B20a ledger-money MINOR 3, report §6 — at B09f's scope, before
  `TOPUP_ENABLED`

### No task yet

- [ ] **Staff and insider block before real users** (8 Dec 2026, /pm, from drop-frontend's desktop Fairness page,
  F99). PRD §"No house bidding" (DROP, its staff, contractors, suppliers and their households may not register or bid,
  "enforced by ID and device checks and audited monthly") and TDD's threat table ("Staff MSISDN/ID blocklist; monthly
  audit of winners against the staff and supplier list") are not built: no blocklist, no join refusal, no audit.
  Production refuses demo money (`TEST_CREDIT`, migration 0001), but a staff member's own account with real money
  could join. Until it lands, the Fairness page states the staff rule as policy, not as "blocked" (told drop-frontend's
  PM on 8 Dec). Scope with the owner: who keeps the list, phone-only or ID too, the join's refusal code, the monthly
  winners audit
- [ ] The default timer (the owner, 5 Dec 2026: "waiting five minutes after reset is a lot", after testing). The
  defaults reset to 5:00 for the first 20 minutes (3:00 from 20, 1:00 from 35, 0:30 from 45, 0:10 from 60), and
  players hold back until the clock is nearly out, so the room waits nearly the whole reset after each bid. The
  owner chose to try shorter resets on staging first, per drop, with no code change: admin create's `phases`, /pm's
  suggestion 2:00 from 0, 1:00 from 5 min, 0:30 from 10, 0:20 from 15, 0:10 from 20 (60/45/30/20/10 s for a quick
  team test). Changing the default for every drop is a task with drop-frontend: `core.clock.DEFAULT_PHASES` and
  `tools/gen_golden.py` (golden CSVs: the owner's word, and drop-frontend uses the same files), `GET /config`
  `defaultDrop`, the Postman body, `tools/staging_drops.py`, the rules screen's "5:00 → 3:00 → …", the practice
  drop, PRD §1.1 / §4.3, ADR-020. drop-frontend checked (5 Dec 2026): nothing in the mini-app assumes the default
  phases (the room, waiting room and Detail use each drop's own; How it works and the practice drop read
  `defaultDrop`); in the trial, watch a bid's round trip against the 0:10 Last call on 3G — the owner's decision
  after the staging trial
- [ ] A SUSPENDED or CLOSED account can't withdraw `showMaskedPhone` (`current_user` answers 403 for it), and
  `users.service.public_identities` / `bid_identity` have no status filter, so its opted-in 2-digit mask stays in
  the public log, the winners list and live views. Either hide the mask for a non-ACTIVE account in
  `public_identities` (and `bid_identity`), or let support turn it off — B22d security-privacy NIT-4 (pre-existing,
  next to the contract's "withdrawing is never gated"), report §4 — the next task that changes `public_identities`,
  before launch at the latest
- [ ] B20a's join-burst guard fails: `tests/concurrency/test_bid_perf.py::test_bid_p99_under_a_join_burst`, on its
  first run (28 Nov `make perf AB=abbbabd`, load 3.6), put bids during a 300-join burst over 1 s at p99 2,636 ms
  against its 1,000 ms guard (every bid and join 201; joins p50 1,153 ms, bids before the burst p99 53 ms). Live
  joins take the drop `FOR UPDATE` from the start time (ADR-012's amendment, the owner's "choose the best"), so a
  burst queues the bids behind it. Options, the lead's to scope with the owner: a cap on live joins in flight per
  drop (the rest 503 + `Retry-After`), a shorter join hold (the entry fee's spend after the drop lock is let go is
  not possible: rule 3), or a lower guard for a burst that large. Not at the demo's scale (dozens of joins) —
  B20a report §4, the 28 Nov block (§3) — before the pilot, the owner's option first (B20b, merged `a0a77ab`, changed
  the same join: a ticked join reads `users` once before the drop lock; B20b's perf row, §3, measures the burst on
  top of it)
- [ ] The tests read the developer's `.env`: `Settings` has `env_file=".env"` (`app/shared/config.py:106`) and
  `tests/conftest.py` only `setdefault`s four variables (its line 17, "Tests never read the developer's .env", doesn't
  hold), so a line B27's validator refuses (`TELEBIRR_PRIVATE_KEY_PATH=` / `TELEBIRR_PUBLIC_KEY_PATH=`, set but empty)
  turns `make check` red in the main checkout (worktrees have no `.env`). The owner deleted those two lines on 28 Nov
  2026, so the main checkout's `make check` runs again; the cause stays. Build `Settings` with `_env_file=None` under
  pytest (or no `env_file` when `DROP_ENV=test`), with a test that a broken `.env` in the working directory changes
  nothing — B27 follow-up (/pm, 27 Nov 2026) — the next task that changes `tests/conftest.py` or `Settings`' loading
- [ ] 014: the top-up's final status (`mayStillBePaid`) — plan Appendix B — phase 2, with telebirr top-ups
- [ ] 015: the reality-check flag — plan Appendix B — waits with safer play (P5, §3); the shape agreed in topic 4
  is kept for then
- [ ] When safer play comes back on (P5): read the restricted set once per reminder chunk and pass it to
  `service.queue` (today `inbox.nudge_recipients` and `queue` each read it; a break between the two reads gives
  DROP_STARTING with no SMS). Not reachable while it is off: no break can start (`POST /me/break` answers 409
  `FLAG_OFF`). Nudges stay silent on a break or an exclusion whatever the setting (the owner, 29 Nov 2026, B20c
  plan D2) — B22c security-privacy MINOR 2, concurrency-clock NIT 3 / security NIT 6; B20c plan §3 — with P5,
  before safer play is turned on (§3)
- [ ] No tool sets `user_limits.excluded_until` (`app/modules/limits/README.md`: ops-imposed, no endpoint sets it).
  Since B20c an exclusion is the only thing that stops a player's joins and bids while safer play is off (phase 1),
  so a request to stop a player has no path but hand SQL. The owner's call: a runbook SQL (who runs it, its audit
  row) or a two-admin route (V14, a contract change) — B20c security-privacy NIT 2 (left), report §6 — before the
  pilot (assumed: real players)
- [ ] drop-frontend's V14 admin console reads `/config` from the public address (the contract says so); serving it
  on the admin surface too would change ADR-017's "admin serves `/admin/*` only" — B18 report Follow-ups — the owner's
  call, with V14
- [ ] The admin UI's browser origin on staging (V14, once it has a host): an `ADMIN_CORS_ORIGINS` value on
  `drop-staging-admin` that the launcher's `admin` command passes as `CORS_ORIGINS` (`tools/render_launch.py`
  `surface_env` pins `""` today), checked by Settings' staging guards (https, no wildcard); a few lines and a test
  in `tests/unit/test_render_launch.py`; no contract change (CHANGELOG 0.13.39) — B28a plan D6, report §6 item 2 —
  the backend side of V14's first hosted-console task (§2's V14 row)
- [ ] Optional: an admin-side read of the server's start lead (`MIN_START_LEAD_S`: 15 minutes by default and never
  less in production, 1 minute on staging's `drop-staging-admin`), so V14's date picker can show the floor. Additive,
  not breaking; today only the `detail` text of the 422 `guardrail.start_too_soon` and publish's 409 names it, and
  B25e plan D7 kept it out of `GET /config` (the mini-app never creates drops) — B25e contract-keeper NIT 11, report
  §6 — the backend side of V14's first admin-create task, if the console wants it (§2's V14 row)
- [ ] An edge cache for production's shared reads: the reference nginx (`infra/deploy/nginx/`) has no
  `proxy_cache`, so every anonymous drop read still reaches an API process (B31's in-process copy saves the
  database read, not the request). At 10k players a drop's start and close are bursts of the same few reads: a
  `proxy_cache` keyed as B31's (no Authorization, the route's own query), honouring `s-maxage`, purged or
  short-lived on B31a's changes, would absorb them at the edge. Ops' and the owner's call with production's host;
  `tests/ingress` checks it — the owner's question "what if we have 10k users joining the live bidding?" (4 Dec
  2026, via drop-frontend's PM; their F75/F75b cut the client's reads) — with production's ingress, before launch
- [ ] Optional: `ADMIN_API_URL` as an OWNER line in render.yaml's `drop-staging` group, with `render_launch admin`
  refusing a value naming another `.onrender.com` host than its own `RENDER_EXTERNAL_URL` (as `check_live_ws_url`
  does for the gateway), so `tools/staging_drops.py` reads a checked value with no `export` in the Shell. Not taken
  in B28a: one more owner step that fails the first deploy when Render suffixes the name, and Postman still needs
  the URL typed — B28a security-privacy M1 option 2, report §6 item 8 — if the Shell's `export` trips the owner
- [ ] **B13c:** the timing scan's blind spots: `asyncio.sleep` used to let something happen (88 calls), sleep-paced
  polls, and server-side bounds (the join's 50 ms `statement_timeout`, `/winners`' 2 s `statement_timeout` (B23a),
  the 2 s `lock_timeout`, rate-limit windows, in-flight caps, the rigs' Redis timeouts) aren't scanned; start at the
  `server` entries — B13a report Follow-ups 1 (its plan called it "B13b"; that ID went to the change-scoped gate) —
  no spec yet
- [ ] The next major contract version removes the free-token fields (`useFreeToken`, `Me.freeTokens`,
  `Wallet.freeTokens`, WS `you.freeTokens`, `AdminDropReport.tokenBids` / `.tokenFaceValueSantim`, `FREE_TOKEN` in
  the enums) and the CSV's `free_tokens` rows (D3 = B) — request 018, B18a report Follow-ups — with that version;
  the `free_tokens` table and `bids.paid_with = 'FREE_TOKEN'` stay as history
- [ ] `make board` shows a branch with a draft `report.md` as "finished: the owner's merge is next":
  `tools/board.py:211` counts any `report.md`. B16's said "DRAFT" and its Gates "(filled in" before its gate (26 Nov
  2026); B16c's did too before its gate (Status `GATE_STATUS`, Gates `GATES`, 27 Nov 2026). A report whose Status
  says DRAFT or whose Gates section is still a placeholder counts as in progress — B13d's close, B13e report
  Follow-ups 5 (/pm) — `tools/board.py`, with the next task that changes it; run from a worktree, `make board`
  prints 'drop-frontend not found (set DROP_FRONTEND_DIR)', so it misses the contract requests there (assumed: it
  looks beside the working tree, not beside the main checkout that `git rev-parse --git-common-dir` names) — B23e's
  close. A task branch with no commit ahead of `main` also reads as done (it counts as merged): B31 did on 3 Dec
  2026 until its plan commit. A task whose branch has no `report.md` isn't done — B31 report §6 (the lead's drift
  note)
- [ ] Seal the sign-up token's number: AES-GCM with a key derived from the token (HKDF, no new secret), a `bytea`
  column on `signup_tokens` (a new migration), so the table holds no plain number while a token lives (≤ 15 min,
  NULL at use or void) — B16c security-privacy MINOR 2, ADR-018 "As built" (B16c), plan §3.3 — before launch
- [ ] Notices for an account with no telebirr open id (every phone sign-up): a PUSH notice (a NEW_DROP alert) is
  skipped `NO_CHANNEL`, not sent by SMS instead — B16c report Follow-ups, plan §3.7 — phase 2
- [ ] Product updates, if wanted: freeze `name` once a drop uses it (the ledger's `productName` and its labels
  are read live from `products.name`, so a rename rewrites past history lines: B24 ledger-money NIT 4); `code`
  on `AdminDropRow` (B19a contract-keeper NIT 6). The create route and the image-host allowlist are in (B29,
  `cbdc5a9`) — at drop-frontend's F11 scope (V14), the owner's call
- [ ] Sign-up's credit on a new wallet runs two redundant statements (`credit()` left as it is; not a perf path);
  the cap race in `tests/concurrency/test_admin_credit_races.py` has its `FOR UPDATE` step woken by one commit rather
  than held — B16a concurrency-clock NITs (left) — the next task that changes `signup.py`'s credit or
  `wallet.credit`
- [ ] A sign-in that commits after support's revoke's UPDATE keeps its new session (documented in 0.13.6): a plain
  verify taking the user's row (`otp._right`: `otp_numbers` → `users`, no cycle with the revoke) would close it
  for that path, not for the replays (they hold a session first); it changes B16's login path — B16d
  concurrency-clock MINOR 2's stronger fix (security m1's residual) — the owner's call; the next task that changes
  the verify (`app/modules/auth/otp.py`)
- [ ] A same-key, same-code retry of a wrong verify try is checked afresh and counted again (B16: only a success
  keeps replay state), so a client that resends after a 503 while a wrong first runs can spend 2 of its 3 tries on
  one typed code (0.13.25's verify 503 says so). Option: keep the wrong try's key and code HMACs on the number's
  row and answer the same retry its 400 uncounted. It changes the credential path's counting — B21h
  concurrency-clock NIT 4 (text only), report §6 — the owner's call; the next task that changes the verify
  (`app/modules/auth/otp.py`)
- [ ] `verify_code` reads the database clock before its `FOR UPDATE NOWAIT` row lock, while the code request and
  sign-up read it after their lock: harmless (the NOWAIT never waits), but move the read after the lock — B21h
  concurrency-clock NIT 5 (no change), report §6 — the next task that changes the verify (`app/modules/auth/otp.py`)
- [ ] Optional: the lost-answer retry's audit row (`auth.refresh_retried`) could carry the client IP: a retry from
  another network than the rotation's is the main sign of theft. Personal data (rule 11), so a privacy check first
  (`audit.write(ip=)`: what it keeps, for how long) — B16g security-privacy NIT 6, report §6 item 3 — the owner's
  call; the next task that changes `app/modules/auth/service.py`'s refresh
- [ ] Optional: a logout with the previous token inside the retry window (B16g Q2: `LOGOUT`) writes no audit row,
  only the info line (`LOGOUT_IN_RETRY_WINDOW`), so a stolen copy used inside the window to log the victim out
  leaves no row: an audit row or a warning — B16g security-privacy NIT 3, report §6 item 4 — the next task that
  changes `app/modules/auth/service.py`'s logout
- [ ] Optional: forced race tests for a retry against a logout and against support's revoke (the latter asserting
  `revoked_at >= max(issued_at)`, as B16d's tests do), ordered with `_in_order_on_the_session`
  (`tests/concurrency/test_auth_concurrency.py`); both traced correct by concurrency-clock, not tested. The same
  file's strict forced test (from before B16g) still probes `pg_locks` without the database filter — B16g
  concurrency-clock NIT 5 (partly done: the two-retries test) and NIT 6's rest, report §4, §6 item 5 — the next
  task that changes the refresh, the logout or the revoke
- [ ] Optional: `docs/v2-joint-plan.md`'s risk row "Refresh tokens in localStorage" (line 315) could add "(one
  lost-answer retry within 30 s, B16g)" after "reuse detection" — B16g contract-keeper NIT 12, report §6 item 6 —
  /pm, with drop-frontend's PM (a joint doc)
- [ ] `REFRESH_RETRY_WINDOW_S` (default 30, bounded 0..60) is in neither `render.yaml` nor render-staging.md, so the
  default applies. An operator note: a value other than 30 or 0 is a contract patch first (the contract promises
  30 s; 0, the strict rule, is "the operators' off switch", CHANGELOG 0.13.37) — B16g report §6 item 7, §8 — the
  next task that touches render-staging.md's environment notes
- [ ] `SupportDesk` (`app/modules/admin/support_router.py`) is shared by the support cases and the revoke, so
  widening one widens the other (`test_roles` would catch it); a 404 on the revoke logs nothing — B16d
  security-privacy NIT 10 — with V14's admin console and its audit review
- [ ] The rename reads every drop not ended, twice (`drops.interface.not_ended`): a read of the user's own
  registrations through the interfaces would scale better — B16e security-privacy N4, report §7 — if drops grow
  (the next task that changes `app/modules/users/rename.py`) (0021's `registrations_user_drop_idx`, B22e `ee72fc5`, serves
  that read)
- [ ] `tests/contract/test_b16e_responses_match_contract.py` checks no ms on the rename's two date fields (the
  integration test asserts exact `iso_ms` values), and C7 doesn't pin the rename's 503 — B16e contract-keeper NITs
  (left) — the next task that changes those tests
- [ ] `tools/dev.sh` passes an explicit `--host 127.0.0.1` to the API's and the gateway's uvicorn, so
  `UVICORN_HOST` in the environment can't move them off loopback (X9), pinned by a test in
  `tests/unit/test_dev_stack.py` — B27c security-privacy NIT 9 (pre-existing, left), report §4 — the next
  task that changes `tools/dev.sh`
- [ ] `tools/dev_keys._write_private` unlinks first and creates with `O_EXCL` (as `tools/dev_tls._write_key`),
  so a private key rewritten when its public half is missing can't keep a wider mode — B27c report §6
  (optional) — the next task that changes `tools/dev_keys.py`
- [ ] The dev CA's DNS constraint also permits `*.localhost` (OpenSSL accepts an `evil.localhost` leaf);
  `excluded_subtrees=[".localhost"]` would close it once Apple's stack (simulator) is checked with it —
  B27c security-privacy NIT 4 (left; the names resolve to loopback; the docs say "and names under it") —
  if a client outside dev is ever told to trust the CA
- [ ] The spend test's entry fee is set by `tests/_bidders.register` on both sides (the invariant `entry_fee_link`
  covers the real join); optionally add a case through the join route — B19b ledger-money NIT 2 (left), report
  Follow-ups 4 — the next task that changes `test_b19b_results_api.py`
- [ ] `GET|HEAD /share/{code}`'s `Vary`, `Content-Security-Policy` and `Cache-Control` are described in prose, not
  declared as response `headers` — B23e contract-keeper NIT 6 (left, optional) — the next task that changes
  `/share/{code}` in the contract
- [ ] Dev and test accept an http `SHARE_URL_TEMPLATE` (B23e D3, contract-keeper MAJOR 2): a `.env` copied before
  0.13.14 keeps `http://localhost:3000/drop?code={code}`, so `make dev`'s share links skip the share page and
  `/drops/{id}/share`'s `url` breaks the contract's `^https://` in dev. Refuse http in dev too once every
  developer's `.env` is known to be updated (the tests aren't affected: `tests/_api.py` builds
  `Settings(_env_file=None)`) — B23e report §7.4 — the next task that changes `share_url_template_for` or the
  template's check
- [ ] The share page in Amharic (and Afaan Oromo): the copy, and a rule for choosing it, since a crawler sends no
  user locale (O8: English by default) — B23e report §7.5 — the owner's call at M6's copy review (the §3 previews
  row)
- [ ] One `sample_db_clock(engine, within_s)` in `modules/live`'s interface for the gateway and the API (the API has a
  copy today; the gateway's warms up with `SELECT 1`, so its timed read pays the prepare; B30 bounded it: `bounded()`, `GATEWAY_READ_TIMEOUT_S`) —
  B18 concurrency-clock (B21a left it) — the next task that changes `app/shared/db.py`'s clock sample
- [ ] The load and chaos viewers still take spectator tickets (`tests/load/_clients.py`: `POST /v1/live/ticket`
  without a session), so S1, S2 and `make chaos` (`tests/chaos/test_chaos.py`, the same viewers) answer 401 since
  B21a: give them sessions (lobby viewers and room players) — B21a report §8, the lead's scope — with the K
  re-measure (§3), before the pilot, and before any §3 load or chaos run
- [ ] The connect cost's second half: subscribe `user:<id>` only once a socket holds a ROOM subscription (D1 = A kept
  it out of B21g) — B21a security-privacy MINOR 3, B21g D1 — after the §3 A/B (B20b and B21g), if the connect cost
  still matters: the next task that changes `Hub.admit`, before the pilot
- [ ] The gateway's recheck answers by session id (`auth.live_sessions` returns session ids). Unreachable now:
  connects decide by `(session, user)` pair, and `auth_sessions.user_id` is insert-only (`auth/repo.py`). The
  hardening is a pair-returning `live_sessions` — B21g security-privacy N1, report §7 — the next task that changes
  `app/modules/auth/sessions.py` (no spec names it today)
- [ ] Drain the gateway's idle pool at the first dead connection, so a pool of dead connections (up to 10 on staging)
  no longer keeps the probe failing about a minute (now about 8 s each: 5 s ping, 2 s close, 1 s retry) and shutdown
  no longer closes them one by one at 5 s each (a stuck gateway's restart may meet Render's 30 s SIGKILL); how is
  that task's plan — B30 concurrency-clock MINOR 2 (partly fixed in `ecc97a1`) and MINOR 4's residual, report §6.
  Not seen on staging (B30a report §4: no `live_probe_failed` in 2 h 12 min, about 1,580 probes; the 4 Dec shutdowns
  took about 0.1 s) — its own task after the demo, before the pilot (B30a plan D2), or B12g's plan if it takes the
  gateway's engine (`app/entrypoints/gateway.py`) with the API's; before the demo only if a `live_probe_failed` spell
  shows during a drop
- [ ] `LOBBY_TICK_MS` as a setting (`GATEWAY_LOBBY_TICK_MS`; a module constant now). Its trigger (the next task that
  changes the gateway's settings) fired in B30, which didn't take it: not on the stuck path (B30 plan §2). B30a found
  nothing for it to fix (no `live_loop_stalled` on 4 Dec, report §2.4) — B21a report §8 — the next task that changes
  the gateway's settings
- [ ] A loopback WebSocket self-check in the gateway's probe (open `ws://127.0.0.1:$PORT/v1/live` with no ticket,
  expect 4401 within 2 s), so `/livez` covers uvicorn's WS path and, partly, a starved loop; it can't see Render's
  proxy. S–M (~1.5–2 h: the port, a direct `websockets` client dependency, tests). Not built at B30a (report §5): no
  "101 then nothing" and no stuck spell on 4 Dec, every socket open 0.35–0.6 s after its ticket — B30 follow-up (3 Dec
  2026), B30a spec — the next occurrence (the runbook's "live room shows offline" row captures it before a restart)
- [ ] Hunt B23d's slow-run hang (B23d report §2.1: over an hour at ~5 % CPU, the dump lost through a `grep`; the
  fix half, the stack dump by default, is B13g's, merged `54deaa8`): run its 10 slow files a few times (the flag is
  now the default), then read `build/gate-slow.log` and `.1` after a hang (the test is the last `--verbosity=1` line
  before `Timeout`). A hang in collection, session start or the last teardown gets no dump — B13g report §4, §6 —
  optional, at the owner's word (a long run), before the owed full `make verify` (§3, B18's row)
- [ ] `tests/meta/test_slow_runs_dump.py` finds pytest runs by the literal word `"pytest"`: a tool that names it
  through a variable, or a Makefile `$(PYTEST)`, slips past — B13g concurrency-clock (left), report §3 — the next
  task that changes `tools/gate.py`, `tools/perf.py` or the Makefile's pytest recipes
- [ ] "57014" (`query_canceled`) in three places: `app/modules/bids/service.py` `STATEMENT_TIMEOUT_SQLSTATE`,
  `app/modules/wallet/repo.py` `QUERY_CANCELED`, `app/modules/public_log/service.py` `QUERY_CANCELED`: one constant
  next to `LOCK_TIMEOUT_SQLSTATE` in `app/shared/db.py`, the three import it — B21c concurrency-clock N2 (left),
  report §8 — the next task that changes `app/shared/db.py`
- [ ] `endedAt` for a cancel: `DropResult.endedAt`, the daily roots (`_ENDED_IN`) and the monthly report read the
  `drop.cancelled` row's own `at`. Since B21f the row also carries `cancelledAt`, the floored time. Read that
  instead, with older rows keeping `at`. This is a public, root-hashed rule and needs a contract note. My drops'
  Finished order (`app/modules/users/my_drops.py`, B22b plan D3) reads the same `at`, unhashed: switch it with the
  rest, one line — B21f plan D3, report §8.2; B22b plan D3 — the owner's call (assumed: before the pilot)
- [ ] When TDD §11.2's two-admin flag route is built (`PUT /admin/flags/{key}`; none exists, ADR-009's B18a
  amendment): switching `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` on in production while the process's safer play is
  off answers 409 `FLAG_OFF`, as a courtesy (B20d's guard holds without it) — B20d plan D3, §5 conflict 1 — the task
  that builds the route
- [ ] `awards` has no index by `winner_user_id`: `pendingClaim` (`claims.interface.pending_claim`, B22d) and Me's
  `stats.wins` / `monthWins` (`app/modules/users/me_stats.py`, B22e) scan it by winner on every `GET /me`.
  Weighed in B22e and not built (plan P5): about 100 rows at launch (assumed), one or two pages; the EXPLAIN read
  67 and 742 rows by sequential scan (`docs/tasks/B22e/explain.md`); an index puts the engine's close (a perf
  path) into a migration for no measurable gain. Build `awards (winner_user_id, closed_at)` when `awards` nears
  about 10,000 rows (`make perf AB=main`, `test_engine_close_latency`) — B22d plan D3, B22e plan P5, report §6 —
  trigger: about 10,000 awards (count them before the pilot and before launch, assumed check points)
- [ ] No perf test bounds a join's own time. 0021 adds one index entry to a free join and two to a paid one (its
  INSERT, then the non-HOT fee-link UPDATE of `entry_ledger_entry_id`): reasoned, not measured. The nearest number
  is `test_bid_p99_under_a_join_burst`'s `join_ms` (300 paid joins in 1 s; outcomes asserted, no time bound; its
  bid guard fails, the row above). Add a paid-join burst timing with its own bound (join p95, the drop-row hold),
  on a `registrations` table near launch size if it seeds cheaply, and A/B it — B22e concurrency-clock MINOR-2,
  report §5 — with the join-burst row above (same file, `tests/concurrency/test_bid_perf.py`) or B12f (optional there), before
  launch (assumed)
- [ ] `smsReminders` governs more than the reminder: a lost drop, a drop without a winner and a refund-free
  postpone or cancel also go by SMS only with it on (`core.notices.channels`, B10/B22c; written into the contract
  in 0.13.29; since 0.13.32 the admin postpone's moved SMS too (plan D13; B25 ledger-money NIT 2)). 0021's default `true` turns them on for every telebirr-made account (phase 2; none in production;
  sign-up sets the switch itself). The owner decides one switch or two (reminders vs result and cancel notices),
  and the consent copy for it — B22e security-privacy MINOR-3 (an FYI to the owner, report §6), doc conflict 2 —
  a precondition of the phase-2 telebirr login task (no ID yet), the owner's call at its plan gate
- [ ] `docs/tdd.md:394` still says `locale … DEFAULT 'am'`; `0014_phone_login.py` set `'en'` (O8). A one-word doc
  fix in the block B22e updated — B22e report §6 — the next task that edits `docs/tdd.md`'s `users` block (docs
  only: any session)
- [ ] One hourly window for every notice (B16b's budget): a T−15 reminder burst can push result and claim
  notices into the next window (the worker's backoff, 20 tries, recovers them within ~75 min). A third window or
  a priority for results, if the owner wants it — B16b security-privacy NIT 4 — the owner's call, when reminder
  volume is known
- [ ] Sentry's httpx integration likely adds `sentry-trace` and `baggage` headers (public key, environment,
  trace id; nothing personal) to every outgoing request, AfroMessage's and telebirr's included: set
  `trace_propagation_targets` to first-party hosts in `init_sentry` (`app/shared/observability.py`) if unwanted
  (unverified) — B16b security-privacy NIT 8 (older than B16b) — the next task that touches observability
- [ ] `tools/contract_drift.py` (`make openapi`) compares routes only, not field schemas: `ProofIn.id_checked`'s
  `{type: boolean}` against the contract's `const: true` passed it (B22g's NIT 7; that field fixed in B23c, `fce2cd9`). Add a field-level
  comparison of the generated request and response schemas with `contracts/openapi.yaml` (`type`, `const`,
  `enum`, `required`, bounds, `pattern`; descriptions and `x-` marks left out), with an allow-list for known
  differences (size unknown, assumed M) — B22g contract-keeper MINOR 2, report §6 — the next task that changes
  `tools/contract_drift.py`; before launch (assumed)
- [ ] Optional: `POST /me/consent`'s 422 response description doesn't name a non-exact body (`1`, `"true"` for
  `isAdult`); `info.description` covers it — B22g contract-keeper NIT 3 = security-privacy NIT 8 (left), report §4
  — the next contract patch that touches `/me/consent` (docs only)
- [ ] Optional: a structural test that `claims/service.py` reaches `repo.insert` / `repo.update` only on the way
  to `_follow`, so a future claim write can't change `Claim.status` without its CLAIM_UPDATE row (all pass it
  today; the purge writes without a status change; B23c added no claim write) — B22f security-privacy NIT-2 (left,
  the reviewer's "optionally"), report §4; B23c report §6 — the next task that adds a claim write
- [ ] Optional, if drop-frontend asks (a new contract request): receipts for a REFUNDED registration, i.e. a
  cancelled drop's `MyDropState.bids` (today `[]`, the answer is "not registered"; a report sends `dropId` and
  quotes the wallet history's per-bid `reference`). An additive patch — B23b plan D1's B, report §5, CHANGELOG
  0.13.31 ("If the report flow needs a cancelled drop's `bidId`s, ask") — the task that answers that request
- [ ] When a dispute refund of one bid is first booked (`DISPUTE_REFUND` is a ledger type with its invariant today;
  no route writes one, assumed from a grep): decide how `MyBidReceipt` shows it (today a receipt is the bid "as
  charged" and refunds are in `GET /wallet/ledger`), with the same question B12c's spec asks for My Drops and the
  spend counters — B23b ledger-money NIT 4 (its description half fixed in `06cd26a`), report §6 — the task that
  books dispute refunds
- [ ] `DISPUTE_REFUND` in the database: it can reverse any debit of the same user, for a drop in any status, behind
  only 0002's mirror check (0024 guards only `ENTRY_FEE_REFUND` and `DROP_CANCEL_REFUND`). Before its first writer
  lands, require an APPROVED two-admin dispute approval for it in the database, as 0005 does for `ADMIN_ADJUSTMENT`
  (a new migration on `ledger_entries`, a bid-transaction table: every perf test under B13d). No writer today. B11
  report item 8 left dispute refunds against running drops for later (its "trigger tying a spend refund's ref to its
  debit's" is done by 0024, B25d D2). B12c's spec asks how a dispute refund counts and whether a running drop's
  debit may be disputed — B25d ledger-money MINOR 1, report §6 item 4 — the task that books dispute refunds, before
  its first writer
- [ ] Whether a dispute refund gives limit room back: B12c's D1 keeps its spend counted, as `refund_spend` does
  today (a safer-play rule: the owner's call; FYI given at B12c). The task that books disputes changes
  `wallet.SPEND_REFUNDS` / the give-back and `spend_counter_mismatch` together
  (`tests/unit/test_b12c_invariants.py::test_the_refunds_that_free_a_spend_are_refund_spends` pins them), and books
  under its own idempotency-key namespace (B12c's tests use `dispute:`) — B12c plan D1, ledger-money FYI, report
  §5, §6 item 4 — the task that books dispute refunds
- [ ] A free entry's postpone SMS says "it isn't refunded" (the owner-approved en line in `core.notices`), which
  reads oddly when nothing was paid. Add a variant without the refund clause, or keep it — B25 ledger-money NIT 3
  (left: the owner's approved copy), report §4 — the owner, at M6's copy review (with the am draft)
- [ ] A 422's `errors[].loc` echoes a refused dict key (an unknown or over-long `specs` key), and every route
  shares it through `app/shared/errors.py`: cap or redact keys in `loc` — B29 security-privacy NIT 4 (left) —
  B12b, or the next task that changes `errors.py`
- [ ] B29's spec lists keys in a different order from the contract; an index on `drops.product_id` (also an option in ### B12e's kit page row,
  B33) if the catalogue grows (`GET /admin/products` counts drops per product) — B29 security-privacy NIT 9 (left) — when
  the catalogue passes a few thousand products
- [ ] `AdminProductCreate`'s text fields carry no `pattern` in the contract (the one-line and no-link rules live
  in the server only) — B29 contract-keeper NIT 3 (left) — with V14's console (F11)
- [ ] A phone number split across two product text fields (e.g. a key fact's value and its label) passes each
  field's digit-run rule, which reads one field at a time. True of every product text since B29: a
  catalogue-wide rule (the product's texts read together) for one future task in `app/modules/admin/schemas.py` —
  B36 security-privacy N1 (left), report §5 — the next task that changes the product text rules, before launch
  (assumed)
- [ ] The `GET /drops` cards' `product.items` carry B36's kit item members (`note`, `valueSantim`, `imageSmall`):
  one `KitItem` schema, plan D5's deliberate choice. A smaller `KitItemSummary` on the cards is a later contract
  change — B36 contract-keeper NIT 5 (left), report §5 — if the list's size matters (a load run, drop-frontend's ask)
- [ ] The seed (`tools/seed.py`) has no kit product or kit drop, so `make dev` shows the product page's B36 blocks
  (phone, TV) but no kit page with notes, values or business ideas. Adding one changes the seed summary and the tests
  that read it (`test_b27b_dev_data`, assumed) — B36 contract-keeper NIT 8 (left), report §4 — the next task that
  changes `tools/seed.py` (§3's kit drops row names a reusable seed option as its own task)
- [ ] The ingress rig's admin allowlist refuses the test process on this Mac (found in B28b, 5 Dec 2026; predates it):
  `tests/ingress/test_ingress.py::test_admin_ingress_serves_admin_only` and `test_admin_body_limit`'s "fits" line get
  nginx's 403 `FORBIDDEN` from the admin listener, with main's template as well as B28b's (conftest writes
  `allow <host_address>` from the probe's peer; Docker Desktop's address for a host connection seems to differ from
  the probe's now). The size checks still run (nginx refuses size before the allowlist). Fix the rig's address
  detection (or allow the Docker host network in the rendered `admin_sources.conf` for tests only) — B28b report §6
  item 1 — before the next `tests/ingress` run counts as green
- [ ] TDD §0 row 1 ("max cost per drop … ETB 168", l.24) and the live room line ("spent ETB x / 168", ~l.763) read as
  one figure for every drop; since the owner's V3 call (5 Dec 2026) each drop has its own `maxSpendSantim` and 168 is
  the default terms (TDD l.201 already says so) — B33 plan §6 conflict 2 — the next task that edits `docs/tdd.md`
- [ ] `MyDropRow.product` carries no `kind` or `items` (B33 plan D8: not in the confirmed shapes) — only if
  drop-frontend asks for a kit badge on Your drops
- [ ] The funding gate's old-row code: the worker's `drop.postponed` handler, the gate's SMS lines (`POSTPONED`,
  `POSTPONED_REFUND` without `startAt`, `app/core/notices.py`), and the tests that use
  `tests/_drops.legacy_gate_postpone`. The tests that use `tests/_drops.as_migrator_without` with `STATUS_GUARD` go
  with them: since 0024 only the migrator with the guard off can make an old POSTPONED row. Remove them once
  staging's old POSTPONED rows and events are gone, or keep them for history — B25a plan D5, report §6 item 2; B25d
  report §6 item 6 — before launch
- [ ] WS `postponed`'s `seq` is always 0 now: say so in the schema or give it a real seq — B25a contract-keeper NIT 7
  (left, optional) — the next contract patch that touches WS `postponed`
- [ ] ETag + 304 on the signed-in reads drop-frontend re-reads most (`GET /me`, `/wallet`, `/me/drops`,
  `/me/notifications`, `/drops/{id}/me`): worth it only if the version is known without the reads (`GET /me` runs
  five), e.g. a per-user version every writer bumps. Not taken at B31's scope (3 Dec 2026) — drop-frontend's cost
  proposal 2, B31 spec — when measurements show these reads matter after F57 and B31
- [ ] Render's edge caching for the API stays off. Turning it on (paid plans only, opt-in per service) is its own
  decision. First check how Render's edge treats `Vary: Authorization, Origin` and requests with a token (since
  0.13.35 an anonymous shared read carries `public, max-age=0, s-maxage=N`, and a token's answer `no-store`). If
  "all file types" were ever cached, a 200 with no `Cache-Control` would be kept 120 minutes by default — B31 plan
  D2, report §6 — the owner, before Render's edge caching is turned on
- [ ] "Paid before a demo" vs the owner's "for now": render.yaml's comments (the API and the gateway "→ 0.5c-512mb
  ($7/month) before a demo") and render-staging.md's "From free to paid" ("Before a demo": the API, the gateway, Key
  Value) say to upgrade before a demo; the owner said no gateway upgrade for now (3 Dec 2026). B30a's evidence: the
  free CPU didn't cause 4 Dec's slow pongs (no stall in 2 h 12 min, three drops), so paid buys no sleep (a free
  service stops after 15 idle minutes and the next visitor waits up to about a minute: three stops on 4 Dec, between
  sessions, 39 s from stop to serving; the API sleeps too) and untested headroom (K, §3), not faster pongs — B30a plan
  §10 note 1, report §5 item 6 — the owner's call before the demo; then the next task that touches render.yaml aligns
  both texts with it
- [ ] Per-request cost in `app/entrypoints/api.py`: `_route_path` and `shared_read` run twice on each request (in
  `SharedReadCache` and in `_cache_headers`). Compute them once (e.g. in the ASGI scope), and replace the
  pre-existing `_HEALTH` regex with `endswith` — B31 concurrency-clock NIT 1 (left, partly fixed), report §6 — only
  if B31's owed `make perf AB=main` (§3) shows a cost on the bid path; then the next task that changes `api.py`
- [ ] `postponedFromStartAt` in the finance report: `app/modules/reports` doesn't carry a moved drop's first start
  — B25 ledger-money NIT 4 (left), report §4; moved from ### B25c at B26c's close (B25c folded into B26c, which
  didn't touch `reports`: it doesn't read `min_registrations`) — the next task that changes the finance report
- [ ] `Phase.kind` (REST `Phase`, WS `phase` and `lobbyFields.phase`) stays nullable only for drops of 6–8 phases
  made before 0.13.36 (B26c plan D4). Query staging after B26c's deploy: `SELECT count(*) FROM drops WHERE
  jsonb_array_length(phases) > 5`, by status. The count can't grow after that deploy: create caps at 5, and publish
  refuses an old DRAFT of 6–8. If none was published, a later patch may narrow `kind` to non-null, with
  drop-frontend told — B26c plan D4, report §6 item 2 — the query: the owner, any staging session after the
  redeploy, before launch; the patch: with the next contract change to `Phase`
- [ ] Optional: a prize's end (AWARDED → FULFILLED / FORFEITED, `drops/repo.py` `_MARK_CLAIM_ENDED`, the claim
  flow) ends the drop copies too: a `drops` row (`{type, dropId}`) in the claims transaction, so the detail and the
  results list follow within about a second (today up to 5 s; `/result` 30). The claims transaction puts
  ledger-money on the panel; a contract patch takes "a prize's end" out of what stays N — B31a plan D6, report §6
  item 4 — only if drop-frontend asks (CHANGELOG 0.13.38: "yours to ask"), with the task that takes their request
- [ ] Optional: `RedisFeed(channels=…)` or a `want()` method (`app/modules/live/feed.py`), so the API's
  `want_drops` stops leaning on a feed that records a channel asked for while it is down (pinned today by
  `tests/unit/test_api_drop_feed.py`'s pre-start ask) — B31a concurrency-clock NIT 7, report §6 item 4 — the next
  task that changes `feed.py`
- [ ] Optional: `RedisFeed.stop` swallows an outer cancel (it awaits the task it cancelled); use
  `self._task.cancel(); await asyncio.wait({self._task})`. The gateway's code, now in the API's shutdown too —
  B31a concurrency-clock NIT 5, report §6 item 4 — with the row above (same file)
- [ ] Optional: the chaos test's "both gateways' subscriptions" (`tests/chaos/test_chaos.py`, `assert killed and
  killed[0] >= 2` after `CLIENT KILL TYPE pubsub`) now also counts the API's `drops` subscription (B31a), so one
  gateway's plus the API's can pass it. Count the gateways' by client name (`CLIENT SETNAME`, then `CLIENT LIST`)
  — B31a concurrency-clock NIT 8, report §6 item 4 — before §3's B12 `make chaos` run is read as proof, or the
  next task that touches `tests/chaos`
- [ ] `tests/concurrency/test_join_live_races.py::_join_paused_after_its_lock`'s stand-in `paused(conn, user_id,
  now)` (line 187) lacks the `safer_play` keyword the join passes to `assert_can_play` since B20c (`60f6058`,
  `registrations/service.py:299`), so `test_live_join_holds_the_drop_exclusively` and
  `test_pre_start_join_shares_the_drop` fail with a `TypeError` (the join never reaches its play check). Test-only:
  take `safer_play: bool = True` and pass it on — found by B12c's run (report §3, §6 item 7), pre-existing — the
  quiet slot's gate first, or the next task that touches the join or that file; seen failing again by two of B33's
  reviewers (5 Dec 2026)
- [ ] The hourly SMS budget (`app/adapters/sms/budget.py`) counts in each process's memory while Redis is down
  (`RateLimiter`, ADR-011), so N processes may send up to N× the owner's numbers for that spell; its fixed
  windows also let a burst at a window's edge reach 2× in an hour (AfroMessage's plan caps the day). If too loose
  for paid SMS: refuse notices (or every send) while Redis is down, or split the number by process — B16b plan
  D4, §8, report §6; moved from ### B12c at its close (an SMS adapter item, not one of B12d–B12h) — the owner's
  call once SMS is paid, before the pilot (assumed)
- [ ] Fair locks for polls if votes ever pass ~500 a second: Postgres row share locks aren't fair, so a steady
  stream of votes can keep an admin's close (or open's close of an ended poll) waiting past its 2 s
  `lock_timeout` (503, retry). The fix is advisory locks: `pg_advisory_xact_lock_shared` for the vote and
  `guard_poll_vote`, `pg_advisory_xact_lock` for the close and the open's ended-poll close. It needs a new migration
  (the guard is 0026's). B34b already answers an ended poll's votes before any lock — B34a concurrency-clock
  MINOR 2, report §4, §6 — if a load run or the pilot shows votes near that rate
- [ ] The vote recounts the poll (`app/modules/polls/repo.py`, a `count(*)` per option) on every 201: fine at 10,000
  votes, untested near 100,000. A perf test at that size first; then, e.g., a per-process copy of the totals at most
  1 s old plus the voter's own +1 — B34b security-privacy NIT 5 (left), report §6 — if a poll nears ~100,000 votes
  or a load run shows the vote's 503s
- [ ] `_cap` (`app/modules/polls/router.py`) passes its own empty parameter set, not the cache entry's normalised
  parameters (B34a's code; equal today, since the read takes no query) — B34b security-privacy NIT 4 (left), report
  §6 — the next task that changes the poll read or `app/shared/shared_reads.py` (B37 changed only `/winners`' key
  parameters there and didn't take it)
- [ ] `PollIdPath` is defined twice (`app/modules/polls/router.py`, `app/modules/admin/polls_router.py`): move it to
  `app/shared/schemas.py` — B34b contract-keeper NIT (left), report §4 — the next task that changes either router
- [ ] The TDD has no polls section ("poll" there means the top-up polling; the PRD says nothing either). The sources
  are `docs/tasks/B34/spec.md`, `docs/v3-joint-plan.md` Q4 and `app/modules/polls/README.md` — B34a plan §8 item 3,
  report §6 — the owner's, with the next TDD edit, both halves built (B34b merged
  `2c9ed5b`): the vote, `Me.openPollChoice` and the first 410 too
- [ ] `GET /polls/current`'s two per-process caps are a constant (`POLL_READS_MAX_IN_FLIGHT = 2` in
  `app/modules/polls/router.py`), not a setting — B34a security-privacy re-read NIT 2 (left) — if a load run or
  production shows the read's 503s
- [ ] The contract's long `info` lines that B34a didn't touch are still unwrapped (B34a rewrapped the ones it
  lengthened) — B34a contract-keeper NIT 13 (partly fixed) — the next task that rewrites the info rules
- [ ] `make board` run inside a worktree (`.claude/worktrees/<name>`) says "drop-frontend not found": `tools/board.py`
  looks for `../drop-frontend` next to the checkout. Resolve it from the main checkout (the parent of `git rev-parse
  --git-common-dir`) or set `DROP_FRONTEND_DIR` in the worktree sessions — seen at B34a's close — the next task that
  changes `tools/board.py`
- [ ] B38's property test (`tests/property/test_b38_bid_clock_props.py`) never steps the database clock back, so the
  time floor (`core.clock.bid_now`) is covered by the unit and integration tests only. Add backward steps to the
  generated histories — B38 concurrency-clock NIT 3 (left, cosmetic) — the next task that changes `app/core/bidlog.py`
