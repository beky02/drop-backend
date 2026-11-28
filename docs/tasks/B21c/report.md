# B21c report — the bid decision ceiling (part 1), and a same-key repeat during the first

Branch `task/B21c` from main `a1ac244` (contract 0.13.18 → **0.13.20**, after B22a's 0.13.19, taken in with main's
merge `7bbe802`; migration head 0019 from B22a, no migration here), in its own worktree alongside B22a. Plan:
`docs/tasks/B21c/plan.md` (auto-approved; every plan answer the recommended one, under **the owner's standing approval
(27 Nov 2026)**, the split included). Spec: `docs/tasks/B21c/spec.md`. Scope: the project-lead's pick in /pm's first
message (part 1, M, no migration, no golden change). Part 2 is **B21e** (`docs/tasks/B21e/spec.md`, written here).

## 1. What changed
- **The ceiling** (`app/modules/bids/service.py`, `router.py`, `repo.py`): `service.Ceiling` (a `perf_counter()`
  value: when the server takes the bid up + `bid_decision_ceiling_ms`, 3000) comes from the route's first dependency
  (`router._ceiling`, solved before `ConsentedUserDep`: the session check's pool wait and the rate limits count).
  `place_bid(..., ceiling=)` is a required keyword (as B09l's `may_retry`); `None` for tests calling the service.
  Inside each try's transaction, once the connection is checked out, the time left (`left_ms()`) becomes the
  `statement_timeout` of every later statement, set by its first query (`repo.find`'s bounded form adds
  `set_config('statement_timeout', '<left>ms', true)` to the replay lookup): **no extra round trip** (13 statements
  for an accepted bid, as before). A 57014 is a 503 `INTERNAL` + `Retry-After: 1` (it was a 500: the shared handler
  maps only 55P03), timing `BUSY` / `CEILING`.
- **A strict decision point**, in-process and free: no try starts with under 10 ms left (`MIN_TRY_MS`), a bid that
  gets the drop row past its ceiling lets it go at once, no COMMIT begins once the ceiling has passed (the
  transaction rolls back: nothing stored), a rejection is not recorded after it (checked before its transaction,
  after its checkout and before its COMMIT), and a busy wallet's retry isn't tried when its pause would end past it
  (before the B09l retry gate, so no rate-limit hit is spent). The rejection's transaction keeps the 2 s
  `lock_timeout` (`7dbc791`). A 55P03 inside the bid stays the shared handler's 503, now with a `BUSY` /
  `LOCK_TIMEOUT` timing; a 57014 with no ceiling (an outside cancel) is the same 503, labelled `CANCELED`.
- **A same-key repeat during the first**: unchanged code (B06 D1: the UNIQUE key); now pinned both ways by tests.
- **The fold-in**: `app/modules/bids/labels.py` deleted, `BidLabel` / `bid_labels` out of `interface.py`, the
  README's B09 line gone; `git grep -n "bid_labels\|BidLabel"` outside `docs/tasks` finds nothing.
- **Contract 0.13.20** (`contracts/openapi.yaml`, CHANGELOG with Frontend notes): the bid's B21c `x-pending` and
  `Config.bid`'s removed; the bid's 503 names the ceiling; the bid's description says when the ceiling starts and
  that under load the answer can come after it; `decisionCeilingMs`'s description; the root `x-pending` (020, every
  keyed route) and the top-up 503's in-progress clause retagged **B21e**, and the conventions' "Until B21c" → "Until
  B21e"; 020's bid question answered ("no"). A patch, not breaking: no field, status or code changes.
- **Docs**: the bids README ("The decision ceiling", with its limits), the service and router docstrings; B21e's
  spec.
- **Tests**: new `tests/concurrency/test_bid_ceiling.py`; `test_bid_round_trips.py` counts the bounded path;
  `test_bid_perf.py`'s bids get production's 3 s ceiling (so `make perf AB=main` times the bounded path);
  `ceiling=None` at the other direct callers; `test_b17_v2_contract.py` C28 and `test_no_b21c_mark_left`.

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | Held past the ceiling → 503 + `Retry-After`, no row for it, wallet unchanged, invariants green (forced on the drop row before and inside the transaction) | `test_bid_ceiling.py::test_bid_waiting_for_the_drop_row_past_the_ceiling_is_503` (the drop row held before the bid's transaction; `CEILING` under the 2 s `lock_timeout`, never got the row), `::test_bid_held_inside_its_transaction_past_the_ceiling_is_503` (holds the drop row, waits on its registration row; afterwards the same key is decided afresh, 201), `::test_no_try_starts_after_the_ceiling` (time before a transaction counts: the second try never asks for the drop); each compares every row a bid writes (attempts, bids, ledger, outbox, spend counters, wallet balance and version, registration, drop) before and after; the rig checks the books (`violations() == []`) at teardown. Where it starts: `tests/unit/test_bid_ceiling_rules.py::test_the_ceiling_is_the_routes_first_dependency` (before the session's check) |
| 2 | A same-key repeat during the first: the first's decision when it commits; a fresh decision when it timed out | `::test_same_key_repeat_during_the_first_gets_its_decision` (both seen waiting; both 201 with the first's body; one bid, one debit, one attempt), `::test_same_key_repeat_after_the_first_timed_out_is_decided_afresh` (the first 503 while the row is still held; the repeat 201; one bid, one attempt) |
| 3 | A bid that isn't held is unaffected | `tests/integration/test_bid_round_trips.py::test_accepted_bid_statement_count` (with a ceiling: still 13 statements, one carrying the timeout, in the replay lookup); **`make perf AB=main` owed** (§5) |
| 4 | `bid_labels` / `BidLabel` gone, no caller | `git grep` (nothing outside `docs/tasks`); `lint-imports` 6 kept, 0 broken; `make check` green |
| 6 | No B21/B21a/B21b/B21c mark left | `tests/contract/test_b17_v2_contract.py::test_no_b21c_mark_left`, C28's rows; `tools.contract_drift`: "contract drift: OK", marks per task with no B21c row (B21e 1) |

## 3. Runs
At the owner's word (27 Nov 2026): `make check` and the new and changed test files; `make gate` and `make perf
AB=main` owed (§5). Slow runs one at a time with B22a (it had merged before the first one; told "starting" and
"ended"). On AC power, load 4–11 (other sessions' work): no timing was judged from these runs.
- **`make check`** (`9abb9c8`): 3,883 passed, 1 skipped, 2,600 deselected, 5 xfailed in 87 s; ruff, mypy (changed
  files), import-linter (6 kept, 0 broken) clean.
- **Static steps the gate adds** (`8171d4a`): `ruff format --check .` (896 files), `mypy app tools tests
  migrations/env.py` (615 files, no issues), bandit (clean), `make golden` (no diff), `python -m tools.contract_drift`
  ("contract drift: OK"; marks per task: B21e 1, no B21c), `python -m tools.timing_scan` (exit 0, nothing unlisted).
- **Fast contract tests** after main's merge (`7bbe802`): `tests/contract` all passed.
- **Slow, batch 1** (`7bbe802`): `test_bid_ceiling.py`, `test_bid_round_trips.py`, `test_bid_concurrency.py`,
  `test_bid_wallet_wait.py` (not its perf tests), `test_bids_api.py`, `test_b15_clock_step.py`: one failure,
  `test_bid_concurrency.py::test_same_key_after_being_outbid_still_one_bid`: its `repo.find` double didn't take the
  new keyword (a 500 from the `TypeError`) → fixed in `8171d4a` (the double passes it through).
- **Slow, batch 2** (`8171d4a`, the same six files): **93 passed** in 84 s. `test_bid_ceiling.py`'s five: 1.3 s,
  2.5 s, 3.6 s, 0.5 s, 1.2 s; the round-trip count 0.2 s.
- **After the review fixes** (`42d7fbc`): `make check` 3,948 passed, 1 skipped, 3 xfailed; ruff, mypy, import-linter
  clean; `tests/contract/test_b17_v2_contract.py` + `test_contract_valid.py` passed; `tools.contract_drift` OK.
  **Slow, batch 3** (`42d7fbc`): the six files above plus `test_b09d_flood.py` (its slow tests) and
  `test_bid_vs_closer.py` (HTTP bids under the 3 s ceiling, concurrency-clock N4): **97 passed** in 119 s, load ~11.
  Then `788e0b0` (a unit test: the ceiling is the route's first dependency, 2 passed) and `2ecf4c8` (a docstring):
  no behaviour change; on `2ecf4c8` `make check` 3,950 passed, 1 skipped, 3 xfailed, and `timing_scan` exit 0.
- **`make gate DRY=1`** (`7bbe802`, what the owed gate selects): see §5.

## 4. Reviews
The plan's panel, read-only, no slow runs (concurrency-clock on `7dbc791`, contract-keeper on the staged merge of
`7bbe802`); every finding fixed in `42d7fbc` unless said. **No BLOCKER or MAJOR open.** ledger-money (in the spec's
list) was not run: /pm's brief named concurrency-clock and contract-keeper; its point (nothing stored or charged on a
timeout) is criterion 1's tests, which compare every row a bid writes and check the books, and concurrency-clock
checked it ("nothing can be stored or charged on any of the new 503s").
- **concurrency-clock** — 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT. Lock order, transaction scope, rule 2, PostgreSQL 16's
  per-statement `statement_timeout` (armed per Execute; `set_config(…, true)` reverted on every exit; COMMIT after
  the commit record can't be cancelled), its interplay with `lock_timeout`, the wallet's own timeout juggling, the
  same-key repeat, the busy-wallet loop and the tests' forcing checked clean; it agreed with `7dbc791` (a per-value
  `SET LOCAL` is a new prepared statement per connection).
  - M1 a 409 recorded after the ceiling (the check before the checkout, the insert's 2 s wait) → **fixed**: checked
    again after the checkout and before COMMIT (the record rolls back); the docstring no longer says the wait always
    ends in a replay.
  - M2 the ceiling started after authentication (its pool checkout uncounted) → **fixed**: the route's first
    dependency (`router._ceiling`, solved before `ConsentedUserDep`).
  - M3 the timeout is per statement: any slow statement can push the 503 out → **fixed** (README limits), with its
    optional part: a bid that gets the drop row past its ceiling lets it go at once.
  - N1 a 57014 with no ceiling labelled `CEILING` → **fixed** (`CANCELED`); N3 a retry with ~1 ms left → **fixed**
    (`MIN_TRY_MS` 10 ms, at a try's start and before a pause); N5 a test comment → **fixed**. N2 "57014" in a third
    place → **left** (§8; it belongs in `app/shared/db.py`, outside this change's reach); N4 the 3 s ceiling now
    applies to every HTTP bid in the tests → **left** (§8: watch it in the owed loaded `make verify`; the flood and
    closer files passed in batch 3).
- **contract-keeper** — 0 BLOCKER, 1 MAJOR, 2 MINOR, 5 NIT. Drift OK; the marks removed and retagged match
  `tools.contract_marks` word for word; the bid's code agrees with its 503 (Retry-After, `busy_allowed()`); a patch,
  nothing breaking.
  - **MAJOR M1** the top-up's 503 still said "still in progress: B21c" (prose, no mark) → **fixed**: "B21e, D1", a
    CHANGELOG line, and `test_no_b21c_mark_left` checks that text.
  - m1 "of arriving" stronger than the code (auth before the ceiling; a 201's COMMIT or a 409's record can end after
    it; pool waits up to 2 s) → **fixed**: the ceiling starts before the session's check, and the contract and
    CHANGELOG say "of the server taking it up" and that under load the answer can come after the ceiling, usually
    within about 2 s; m2 the rejection's check before its checkout → **fixed** (with concurrency-clock M1).
  - n1 020's bid question answered with a plain "no" → **fixed**; n2 "decided afresh, or gets the key's stored
    decision" → **fixed**; n3 "Not breaking." → **fixed**; n4 "first statement" → "first query (the key lookup)" →
    **fixed**; n5 the hard-coded "Decided within 3 s" → **fixed** ("within `bid.decisionCeilingMs` (3 s)").

## 5. Gates not run, owed
At the owner's word (27 Nov 2026: no `make gate` / `make perf` / `make verify` for now):
- **`make perf AB=main`** — required (the bid path, B13; criterion 3 wants its numbers): the 19 perf tests
  `make gate DRY=1` names (`test_bid_perf.py`'s three, the bid and join wallet-wait tights, `test_b09d_flood.py`'s
  two, `test_engine_close_latency.py`'s two, `test_gateway_fanout_load.py`, `test_wallet_wait.py`'s two,
  `test_b09b_reconcile.py`'s two). Run alone, after the owed quiet slot.
- **`make gate`** — the selection (`make gate DRY=1` on `7bbe802`): 18 changed paths; slow tests 81 of 165 files,
  1,181 of 2,640 tests; then the perf step above.

## 6. Board changes for the merge
The project-lead's close (mode `close B21c`), returned as text: /pm applies it after the merge (`<M>` = B21c's
merge commit). It edited no file. Totals: BACKLOG +7 rows (§1 +1; §2 +1, the 0.13.20 sync; §3 +2; §4 +1 under No
task yet and 2 moved into a new `### B21e`), 2 rows ticked and removed at once (B21c's rows 2 and 3), plus B21g's
ticked `registered`-recount row removed. No new task from the close (B21e's spec was written here).

**BACKLOG §1.** Append after the B22a row:
```
- [ ] **B21c** — reviews: concurrency-clock on `7dbc791`, contract-keeper on the staged merge of `7bbe802`:
  concurrency-clock 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT; contract-keeper 0, 1 MAJOR, 2 MINOR, 5 NIT; ledger-money (in
  the spec's panel) not run (/pm's brief; criterion 1's tests compare every row a bid writes and check the books).
  Fix `42d7fbc` (concurrency MINOR 1–3, NITs 1, 3, 5; contract MAJOR 1, MINOR 1–2, NITs 1–5). What it changed in
  behaviour: the ceiling starts in the route's first dependency, before the session check (its pool wait counts); a
  rejection is checked against the ceiling again after its checkout and before COMMIT (rolled back past it); a bid
  that gets the drop row past its ceiling lets it go at once; no try or pause with under 10 ms left (`MIN_TRY_MS`);
  a 57014 with no ceiling is labelled `CANCELED`; the top-up's 503 names B21e (D1). No reviewer re-read the fix. On
  `42d7fbc`: slow batch 3 (the six bid files, `test_b09d_flood.py`, `test_bid_vs_closer.py`) 97 passed; on `2ecf4c8`
  `make check` 3,950 passed. Merged `<M>`; `make gate` and perf owed (§3). No BLOCKER or MAJOR open. Left:
  concurrency NIT 2 (§4 No task yet), NIT 4 (§3, the owed full `make verify`)
```
Two pointer edits in §1: the B24 row's `contract NITs \`app/modules/bids/README.md:86\` (§4 B21c)` → `(done in
B21c, \`<M>\`)`; the B20b row's `(pre-existing, §4 B21c)` → `(pre-existing, §4 B21e)`.

**BACKLOG §2.** Add after the 0.13.19 sync row:
```
- [ ] drop-frontend syncs contract 0.13.20 (B21c, merged `<M>`, after B22a's 0.13.19; B22c takes 0.13.21). No
  field, status, `ErrorCode` or golden change:
  - A bid is decided within `bid.decisionCeilingMs` (3000) of the server taking it up, or answers 503 `INTERNAL` +
    `Retry-After` with nothing charged or stored; a resend with the same Idempotency-Key is always safe. Under load
    the answer can come after the ceiling (usually within about 2 s): keep "Still checking your bid…" until it does.
  - A same-key repeat while the first runs waits for the first's decision: 020's bid question answered "no".
    Request 020 stays `accepted` (its other routes are B21e's).
  - Marks table: the bid's B21c pending and `Config.bid`'s go (B20c's pending on the bid stays); the contract's
    B21c row becomes B21e.
  - Deploy: the API alone (no migration).
  - Told by <who>, <date> — B21c report §6, CHANGELOG 0.13.20 — before V5's "Still checking" ships (M2)
```

**BACKLOG §3.** (a) After the B22a gate row:
```
- [ ] B21c (merged `<M>`): `make gate` and `make perf AB=main` owed at the owner's word (27 Nov 2026: no `make
  gate` / `make perf` / `make verify` for now). `make gate DRY=1` on `7bbe802`: 18 changed paths, 81 of 165 slow
  files, 1,181 of 2,640 slow tests, 19 perf tests. Gate: `make gate DIFF=<M>^1..<M>`, or inside the combined range
  `make gate DIFF=c6e974d..<M>`, which covers B21d's, B20b's, B21g's and B22a's gate rows too. Perf, required (the
  bid path, B13; spec criterion 3): the 19 perf tests; quote `test_bid_tx_p95_under_5ms_at_200_per_s` and
  `test_bid_http_p95_reported`, within the noise of main (`test_bid_perf.py`'s bids now carry production's 3 s
  ceiling, so the A/B times the bounded path). Either the B20b + B21g row's `make perf AB=788b43c` run on main after
  `<M>` (neutral closes all three) or `make perf AB=<M>^1` (B21c alone). Ran instead: `make check` 3,950 passed on
  `2ecf4c8`; the bid slow files 97 passed on `42d7fbc` (load 4–11: no timing judged). AC power, `make dev` stopped,
  alone, after the gate rows above and never beside them — B21c report §3, §5 — before the demo (assumed, as B20b's)
```
(b) At the end of the B20b + B21g perf row's text, before its "— B20b report §5 …" source:
```
  Run on main after B21c's merge (`<M>`), it also measures B21c's bid-path change (its row below): neutral closes
  B21c's perf too; otherwise `make perf AB=<M>^1` isolates it.
```
(c) After the B21a/B13a margins row:
```
- [ ] B21c: in the owed full `make verify` (B18's row, loaded), watch
  `test_bid_concurrency.py::test_many_bidders_one_drop_seq_contiguous`, `test_b09d_flood.py` and `test_bid_soak.py`:
  every HTTP bid in the tests now carries the server-side 3 s ceiling (outside `tools/timing_scan`), and these queue
  many in-process bids on one drop from the route's first dependency. A 503 with a `BUSY` / `CEILING` timing there is
  the ceiling, not a lost bid: give that rig a larger `bid_decision_ceiling_ms` (assumed fix) — B21c
  concurrency-clock N4 (left), report §8 — with the owed full `make verify`, before the demo
```

**BACKLOG §4.** Delete the whole `### B21c` section (rows 2 and 3 done by B21c; rows 1 and 4 move). Insert between
`### B20c` and `### B21f`:
```
### B21e

- [ ] 020: the in-progress rule for a repeated key, written for every keyed route — plan Appendix B, B21c's split
  (part 2) — B21e scope 1–3, criteria 1, 2, 5
- [ ] A ticked live join's `store()` (its Idempotency-Key row, under the drop lock) can wait up to the 2 s
  `lock_timeout` when the client reuses the join's key on a concurrent `POST /me/consent` or `/me/preferences`:
  those write the key under `lock_user` (`app/modules/users/router.py:78`, `:108`), not `lock_key`
  (`app/shared/idempotency.py:98`), then wait for the audit lock, so the drop's bids queue behind the join. Take
  `lock_key` first there, as the join does before any row lock (`registrations/service.py:211`) — B20b
  concurrency-clock (pre-existing since B20a's live join, left), report §4 — B21e criterion 3
```
(line numbers as in the row today; B22a rewrote `users/router.py`, so B21e's plan re-reads them). Under
`### No task yet`, add:
```
- [ ] "57014" (`query_canceled`) in three places: `app/modules/bids/service.py` `STATEMENT_TIMEOUT_SQLSTATE`,
  `app/modules/wallet/repo.py` `QUERY_CANCELED`, `app/modules/public_log/service.py` `QUERY_CANCELED`: one constant
  next to `LOCK_TIMEOUT_SQLSTATE` in `app/shared/db.py`, the three import it — B21c concurrency-clock N2 (left),
  report §8 — the next task that changes `app/shared/db.py` (B21e, if its try-lock's 503 lands there)
```
Remove the ticked row `- [x] The \`registered\` recount runs for a drop whose local sockets are all outsiders … —
**B21g** (\`Hub._takes_registered\`, merged \`9fd3bc7\`)` (B21g is merged).

**README "## Next up".** Replace the whole section with:
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 29 Nov 2026, main `<M>` (contract 0.13.20, migration head 0019; B22c takes 0.13.21, B21f the migration
0020). M1 left: B16b (the sender ID). M2: B20c (B26b with V14). M3: B22b, B22c, B25 (V14); B23b, B23c.

- **In flight:** [B22c](B22c/report.md) — finished, your merge next (0.13.21 over B21c's 0.13.20). [B21c](B21c/report.md)
  merged `<M>` (the bid decision ceiling; gate and perf owed).
- **Next:** [B21f](B21f/spec.md) — one stored time floor after a resume, the cancel on it (M, ~1.5–2 h + gates;
  0020 on `drops`, perf). A clock MAJOR from B21b's concurrency-clock review, first in the order.
- **Then:** [B20c](B20c/spec.md) — safer play off, the production guard (perf); [B22b](B22b/spec.md) — Me, My drops,
  request 021 (perf); [B23b](B23b/spec.md) — my bid receipts.
- **Alongside, own session:** [B21e](B21e/spec.md) — 020's 503 on every keyed route: no migration, no perf path, no
  contract beside B21f's; risk low (the admin lifecycle route vs B21f's `lifecycle/service.py`). Its plan waits on D1.
- **Your asks:** merge `task/B22c`; B21e's D1 (the top-up's in-progress answer, payments; A recommended); one quiet
  slot: `make gate DIFF=c6e974d..<M>`, then `make perf AB=788b43c` on main; restart `make dev` (0019); PRD wording; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: B21d/B20b/B21g/B22a/B21c's gate, B20b + B21g + B21c's perf, the full verify (B21a's
  margins, B21c's N4), rule 11's and the PRD's wording, B27/B27b's `make dev`; staging: deploys, 0017; pilot: B18's A/B, B21a's knee, KYC; launch: B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.20 (0.13.18 first: un-ticked accounts can't join; 0.13.20
  with V5's "Still checking"); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.
```

**The lead's pick:** NEXT **B21f** (one stored time floor after a resume, and the cancel on it; M, ~1.5–2 h + gates;
migration 0020 on `drops`, every perf test, B13d): first in Next up's order, and a clock MAJOR. THEN B20c, B22b.
ALONGSIDE B21e (no shared file, migration or contract version with B21f; its plan gate needs D1).

**Asks for the owner (the lead's):** merge `task/B21c`, then `task/B22c` (0.13.21 follows 0.13.20); B21e's D1 (A
recommended; payments, so not under the standing approval); one quiet slot: `make gate DIFF=c6e974d..<M>`, then
`make perf AB=788b43c` on main (closes five gate rows and three perf rows; if perf isn't neutral, `make perf
AB=<M>^1` isolates B21c); tell drop-frontend about 0.13.20 (unblocks V5's "Still checking").

**Drift the lead noted:** the quiet-slot range `c6e974d..9fd3bc7` in /pm's brief is older than BACKLOG's
(`c6e974d..6cd6c49`, with B22a); after the merge `c6e974d..<M>` covers B21c too. B21f's spec says migration "0019,
or the next free number": 0019 is B22a's, so B21f takes 0020. B21e's spec pointer to BACKLOG §4 `### B21c` now
reads `### B21e` (fixed in the spec here).

## 7. Decisions, deviations, risks
- Plan answers P1–P6 taken as recommended (the owner's standing approval, 27 Nov 2026); the split as /pm proposed.
  D1 (the top-up route) not decided: B21e's, the owner's.
- **Deviations from the plan:** P1, the ceiling starts in the route's first dependency, not the handler's first line
  (reviews: authentication's pool wait counts now); P6 dropped (`7dbc791`: `tx()` writes `lock_timeout` into the SQL
  text, so a per-value bound is a new prepared statement per connection); added after review: a check right after
  the drop lock, one before the rejection's COMMIT, and `MIN_TRY_MS`.
- **Limits** (README "The decision ceiling"): a second lock wait inside the locked part (only a key reused on another
  drop at the same moment) has a timer of its own `left`, so that 503 can come after the ceiling; a decision (201 or
  409) never does. A pool checkout is bounded by `DB_POOL_TIMEOUT_S`, not cut mid-wait; the time left is read after
  it. Authentication runs before the handler and isn't counted. The CHANGELOG says so for the frontend.
- B13a: the new tests read no clock and set no test-side deadline; the ceilings are server-side bounds they give
  (D2 = A). Two race a server-side bound with a wide margin (a first try, or a repeat seen waiting, against 1 s:
  tens of ms under load). `python -m tools.timing_scan`: exit 0, nothing unlisted.

## 8. Follow-ups
In the project-lead's close (§6): N2 as a BACKLOG §4 "No task yet" row, N4 as a §3 watch on the owed full
`make verify`, B21e as its own §4 section:
- **"57014" in three places** (`app/modules/bids/service.py` `STATEMENT_TIMEOUT_SQLSTATE`, `wallet/repo.py`
  `QUERY_CANCELED`, `public_log/service.py` `QUERY_CANCELED`): one constant next to `LOCK_TIMEOUT_SQLSTATE` in
  `app/shared/db.py`, the next time that file is touched — B21c concurrency-clock N2 (left).
- **The 3 s ceiling in the tests**: every HTTP bid now has it (a server-side bound, outside the timing scan); tests
  that queue many in-process bids on one drop race it from the route's first dependency: watch
  `test_bid_concurrency.py::test_many_bidders_one_drop_seq_contiguous`, `test_b09d_flood.py`, `test_bid_soak.py` in
  the owed loaded `make verify` — B21c concurrency-clock N4 (left).
- **B21e** (spec written): 020's in-progress rule on every keyed route, BACKLOG §4's `lock_user` vs `lock_key` row,
  D1 (the top-up) the owner's.
