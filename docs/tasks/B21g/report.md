# B21g report — the gateway's connect-time session checks, batched

- **Base:** branch `task/B21g`, cut from main `86a8c57` (contract 0.13.17, migration head 0017) in its own
  worktree (`b21g-695d34`), alongside B20b.
- **Main merged in:** `a0a77ab`, B20b's merge (contract 0.13.18, migration 0018), as `60570b2`. It merged with no
  conflict; B20b's diff touches nothing in `live/`, `gateway` or `auth`.
- **What doesn't change:** no contract, migration, golden, setting or dependency change.
- **Perf:** the change touches a perf path (the gateway, `app/modules/live`), and its perf run is owed (§3).
- **Approval:** auto-approved under the owner's standing approval (27 Nov 2026), in chain mode.

## 1. What changed
- **`app/modules/live/sessions.py`** (new): `SessionChecks`, used by `Hub._check_user`. It batches the session
  checks as a group commit, with no timer.
  - With no read in flight, a read starts at the event loop's next pass. It carries every check waiting then.
  - Checks that arrive during a read wait for the next one, which starts when that read ends. So a lone connect
    waits no longer than before, and a storm costs one read per read time.
  - At most `BATCH_MAX` = 500 pairs per read. Only one connect read is in flight at a time, so the recheck
    always has the other `SESSION_READS` permit.
  - **Never an older answer.** A read takes its pairs when it starts and answers only the checks already
    waiting. A second socket of a session that is already in a read in flight waits for its own read.
  - **One user id per session id per read.** `auth.live_sessions` answers with session ids, so `(S, B)` read
    together with `(S, A)` would pass on A's session. The second pair waits for the next read.
  - The read is the hub's task (`Hub._spawn`). A waiter that is cancelled drops out alone.
  - **Failures.** A failed read refuses each socket in it with 1013 (`SessionCheckError`). So does a read past
    `READ_TIMEOUT_S` = 20 s, a connection that hangs (security M2). The failure is logged once as
    `live_session_check_failed`, with `check="connect"`, `sockets=<n>` and `safe_error_fields`.
  - **Shutdown.** `close()` refuses every check waiting, the batch whose read was spawned but not started (M1)
    and any later check. `batch_max` must be at least 1.
- **`app/modules/live/hub.py`**
  - `_check_user` goes through the batcher. On `SessionCheckError` it answers `CLOSE_TRY_AGAIN`, and on a
    session that isn't live, `CLOSE_TICKET`.
  - The feed is checked again after the read (concurrency NIT 4). A user channel still held by another socket
    of the same user would otherwise admit a socket while the feed is down.
  - The rest of `admit` is unchanged: the cap check and `_admitting` before any await, the user's channel, 4409.
  - `aclose` closes the batcher first. The recheck keeps its own direct call; its failure log says
    `check="recheck"`.
  - **Folded in** (BACKLOG §4: B21a concurrency-clock m5, security-privacy NIT 8): `_registered_loop` skips the
    recount when no subscription of the drop is syncing or takes `registered` (`_takes_registered`). Its
    docstring names the epoch and cache rule the skip relies on.
- **`app/modules/live/source.py`**: the comment on `SESSION_READS` now says the connects' batch takes one permit
  and the recheck the other.
- **Tests**
  - `tests/unit/live/test_session_checks.py` (new, 17 tests).
  - `tests/unit/live/test_hub_modes.py::test_no_recount_for_a_drop_of_outsiders`.
  - `tests/unit/live/fakes.py`: `FakeSource` gains:
    - a session gate of its own (`hold_sessions` / `release_sessions`);
    - each read's pairs (`session_reads`);
    - `fail_sessions`;
    - `session_users`: a session's owner, answered as `auth.live_sessions` does;
    - `count_reads`;
    - the `SESSION_READS` permits.

    A read takes a permit, then reads `live`.
  - `tests/meta/timed_in_verify.py`: one `data` entry, the 0 s read timeout test (B13a).
- **Docs**
  - ADR-014: a B21g amendment, and D37's and B21a's lines on the session permits.
  - `app/modules/live/README.md`: `sessions.py`, `source.py` and the recount.
  - The spec (written by the project-lead), the plan, this report.

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | One read per window | `test_a_lone_admit_is_read_at_once` (1 read of 1), `test_admits_together_share_one_read` (50 admits → 1 read of 50), `test_admits_during_a_read_share_the_next_one` (a held read, then 50 → reads of 1 and 50), `test_a_batch_holds_at_most_batch_max_pairs` (a held read, then 510 → 1, 500, 10), `test_two_sockets_of_one_session_share_a_read` — all pass |
| 2 | The check holds | `test_a_revoked_or_ended_session_is_refused_in_a_batch` (two dead in six → 4401, the four admitted, one read); `test_a_read_in_flight_never_answers_a_later_socket` (same pair, revoked during the first read → the second socket 4401); `test_one_session_id_with_two_users_is_read_apart` (`(S, A)` and `(S, B)` → reads of 2 and 1, B 4401); the existing `test_hub.py::test_admit_refuses_an_ended_session_and_a_full_process`. **Mutations:** without the one-owner rule, the cross-user test fails; with a pair cache answering from the read in flight, the read-in-flight test fails. End to end: `test_gateway_sessions.py::test_revoked_session_closed_4401` passes (§3) |
| 3 | Failure and caps | `test_a_failed_read_refuses_each_waiting_socket_1013`: 20 → 1013, one log line with `check="connect"`, `sockets=20` and only `safe_error_fields` keys; then 20 admits read again and fit the cap of 20. `test_waiting_admits_count_toward_the_socket_cap`: 5 waiting, the 6th refused 1013 before any read. `test_a_cancelled_admit_leaves_the_others_admitted`: one cancelled mid-read and one while queued; the others are admitted and the slots given back. `test_aclose_leaves_no_admit_waiting`. `test_aclose_before_a_scheduled_read_starts_leaves_no_admit_waiting` (M1; fails without the fix). `test_a_read_past_its_timeout_refuses_its_batch_1013` (M2). `test_the_feed_lost_during_the_read_refuses_the_socket` (NIT 4; fails without the fix). `test_the_recheck_reads_on_its_own_during_a_connect_read`: the recheck's read starts on the second permit while a connect read holds the first. `test_batch_max_must_be_at_least_one`. All pass |
| 4 | No new clock read in a test | The tests use `FakeSource.hold_sessions()` and `settle()`. The one deadline is a 0 s read timeout, already past when the held read starts, listed as `data` in `timed_in_verify.py`. `python -m tools.timing_scan` exits 0 |
| 5 | Measured, owed | `make perf AB=788b43c` on `tests/concurrency/test_gateway_fanout_load.py`: **owed** (§3, §7) |
| fold | No recount for a drop of outsiders | `test_no_recount_for_a_drop_of_outsiders`: a lobby only → 0 reads, and a later player's snapshot carries the skipped count; a socket syncing (asserted mid-sync, its read held) → 1 read; a ROOM socket → 2, and it gets the count. **Mutations:** without the skip it fails; without the "syncing" half it fails |

## 3. Runs (at the owner's word: no `make gate` / `make perf` / `make verify` for now)
The Mac was on battery for every run (49 % at the start), on a 92 % full disk with 37 GiB free.

| Run | Commit | Result |
|---|---|---|
| `make check` | `8ada418` (the change) | green: 3,876 passed, 1 skipped, 5 xfailed (97 s) |
| `make check` | `60570b2` (main merged) | green: 3,878 passed |
| `make check` | `a1544d2` (review fixes) | green: **3,882 passed**, 1 skipped, 5 xfailed (76 s); ruff, mypy on the changed files, import-linter 6 kept |
| `python -m tools.timing_scan` | the last commit | exit 0 |
| `tests/unit/live`, `tests/property/test_hub_props.py`, `tests/unit/test_gateway_ws.py` × 5 | `8ada418` | 263 passed each time; no flake from the `call_soon` ordering |
| The four slow files, `-o faulthandler_timeout=600` | `8ada418` | 57 passed (85 s, load 3.6) |
| The four slow files | `60570b2` | 57 passed (81 s, load 8.0, the reviewers running) |
| The four slow files | `a1544d2` (review fixes) | **57 passed** (85 s, at load 31.8 from another process; nothing failed under it) |
| `test_gateway_live.py`, `test_gateway_feed.py`, `test_live_ticket_api.py` (the gate selects them; they admit real sockets) | `a1544d2` | 45 passed, **1 failed**: `test_snapshot_by_status[POSTPONED]` (`registeredCount` 1, wanted 0; load 7–12 from another session). Alone, three times: all 7 statuses pass each time. **Not B21g** (§7): a test race between the engine and the bidder helper |

The four slow files are `tests/integration/test_gateway_sessions.py` (the real gateway's 4401 for a revoked
session at connect), `test_admin_sessions_revoke.py`, `test_live_reads.py` and `test_no_pii_in_logs.py`.

**Not run (owed, BACKLOG §3):**
- `make gate`;
- `make perf AB=788b43c` on `test_gateway_fanout_load.py` and the join paths. It is required for the gateway
  (B13). It is the one owed run for both B20b and B21g, as /pm asked;
- `make verify`.

## 4. Reviews
**concurrency-clock** (0 BLOCKER, 0 MAJOR, 1 MINOR, 5 NIT). It ran a fuzz of 300 seeds × 200 waiters (random
cancels, failures, `batch_max` 1–6): no hang, at most one read in flight, no read with one session id for two
users, no unhandled exception.
- MINOR 1 (an admit hangs when `aclose` runs after a read was spawned but before its first step): **fixed**, with
  a test.
- NIT 1 (`batch_max` < 1 strands everyone): **fixed**.
- NIT 2 (the recount skip's invariant named precisely; a test that a skipped count reaches a later player):
  **fixed**.
- NIT 3 (`sockets=` counted cancelled waiters): **fixed**.
- NIT 4 (the feed not checked again after the read; older than B21g): **fixed**, with a test.
- NIT 5 (if the A/B shows the session read dominating, raise `BATCH_MAX`; never a second read in flight): a
  note for the A/B (§7).

**security-privacy** (0 BLOCKER, 0 MAJOR, 2 MINOR, 4 NIT). The protection holds: no path admits a socket that
one read per socket would refuse.
- M1: as concurrency MINOR 1, **fixed**.
- M2 (a hung connection held every connect, and the 5 s `statement_timeout` bounds only the server): **fixed**,
  with `READ_TIMEOUT_S` = 20 s. That is above a new connection's 10 s and two 5 s statements. It fails closed.
- N1 (the recheck also answers by session id): no change.
  - Unreachable now: no connect admits such a pair, and `auth_sessions.user_id` is never updated (`auth/repo.py`
    only inserts it).
  - Hardening it would mean a pair-returning `live_sessions` in `app/modules/auth`, outside this task (§7).
- N2 (one event name for the connect and the recheck failures): **fixed** with `check="connect"|"recheck"`.
  `infra/README.md`'s alert line still describes the recheck only (§7).
- N3 (the recheck's permit was argued, not tested): **fixed**. The fake has the permits now.
- N4: as concurrency NIT 1, **fixed**.

No BLOCKER or MAJOR is open.

## 5. Decisions (the owner's standing approval, 27 Nov 2026)
- **D1 = A.** `user:<id>` stays subscribed at admit (the §4 row stays).
- **The window: no timer.** It is a group commit; a timer would add its length to a lone connect and batch
  nothing more in a storm.
- **Batch cap 500 and one connect read in flight.** The recheck keeps its own permit.
- **The read timeout is 20 s.** This came out of the review, not the plan.
- **The batcher's name is `sessions.py`,** not the spec's `admits.py`.

## 6. Deviations
- The spec's file is `admits.py`; this one is `sessions.py` (plan §5).
- Not in the plan, taken from the reviews:
  - the read timeout;
  - the feed check after the read;
  - the `check=` log field;
  - the one-line entry in `tests/meta/timed_in_verify.py`. That file is shared with every task but is not
    B20b's or B22a's.

## 7. Follow-ups
- **`test_gateway_live.py::test_snapshot_by_status[POSTPONED]` races the engine.** It failed once under load and
  passes alone; it is not caused by B21g. The cause, from the code:
  - The test creates the drop 29 min before its start (`_scheduled(start_in=29 min, min_registrations=2)`), so
    the engine's funding gate (T−30) is due at once.
  - `tests/_bidders.make_bidders` then inserts the registration directly in SQL (`_bidders.py:176`), with no
    join and so no status check.
  - When the engine postpones first (its refund runs in the same transaction as POSTPONED, finding nobody), the
    helper's INSERT lands an ACTIVE row on a POSTPONED drop. The snapshot and `GET /drops/{id}` then both say 1.
  - The fix (test only): create the drop outside the gate window (`start_in` > 30 min), add the bidder, then
    move `start_at` inside it. Alternatively, wait for the gate's `drop.postponed` audit row and assert the
    refund there.
  - B20b's helpers now tick each account first (one more statement), which may widen the window.
  - For the next task that changes `tests/integration/test_gateway_live.py` or `tests/_bidders.py`; seen
    28 Nov 2026.
- **Perf (owed, §3).** After the A/B:
  - If the connect p95 at 5,000 sockets stays above ~2 s, add a §4 row for the players' `you` reads (8
    `GATEWAY_READ_CONCURRENCY` permits, one per socket).
  - If the session read still dominates, raise `BATCH_MAX` (concurrency NIT 5).
  - The A/B also measures B20b; its base `788b43c` predates both.
- **`infra/README.md`'s `live_session_check_failed` alert** should say that `check="connect"` refuses sockets
  (1013) and `check="recheck"` closes none (security N2). This is a doc line, for the next task that changes
  `infra/README.md`.
- **The recheck's cross-user shape (security N1)** is unreachable while connects decide by pair. It could only
  be hardened with a pair-returning `auth.live_sessions`, a hardening for the next task that changes
  `app/modules/auth/sessions.py`.

## 8. Board changes for the merge (for /pm: README's Next up and BACKLOG)
Checked by the project-lead (close, 28 Nov 2026) against main `2a3cdfd`'s BACKLOG. `<merge>` is B21g's merge commit.

- **§1, new row:** **B21g** — reviews on `8ada418` (launched before main `a0a77ab` was merged in as `60570b2`
  during them; that merge touches no file they reviewed): concurrency-clock 0 BLOCKER, 0 MAJOR, 1 MINOR, 5 NIT;
  security-privacy 0, 0, 2 MINOR, 4 NIT; ledger-money and contract-keeper not on the panel (plan: no money path, no
  contract). Fixes `a1544d2`: concurrency MINOR 1 (= security M1), NITs 1–4; security M2 (`READ_TIMEOUT_S` 20 s),
  N2–N4. No reviewer re-read the fixes. On `a1544d2`: `make check` 3,882 passed, the four slow files 57 passed,
  `timing_scan` exit 0. No BLOCKER or MAJOR open. Left: concurrency NIT 5 (the §3 A/B), security N1 (§4 No task yet).
- **§3, B20b's perf row:** it already plans one `make perf AB=788b43c` after B21g's merge. Make it the row of both,
  "B20b and B21g", rather than a second row. B21g's half: the gateway and `app/modules/live` (B13; `make gate
  DRY=1` reaches all 19 perf tests). Quote `test_gateway_fanout_load.py`'s connect-and-snapshot p50/p95 at 5,000
  sockets (before B21a 296/515 ms, after it 5,153/10,095 ms) and record them in ADR-014's B21g amendment. Then:
  - if the connect p95 stays above ~2 s, add a §4 row for the players' `you` reads at connect (8
    `GATEWAY_READ_CONCURRENCY` permits, one per socket; spec criterion 5);
  - if the session read still dominates, raise `BATCH_MAX`, never a second read in flight (concurrency NIT 5).
  The row stays due before the demo (B20b's point).
- **§3, new row:** B21g (merged `<merge>`): `make gate` owed at the owner's word. `make gate DRY=1` on `a1544d2`
  (the report's edit uncommitted): 12 changed paths, 11 of 160 slow files, 249 of 2,564 slow tests, 19 perf tests.
  - Run so far: 3 of those 11 slow files (`test_gateway_sessions.py`, `test_admin_sessions_revoke.py`,
    `test_no_pii_in_logs.py`), and `test_live_reads.py`, which the gate doesn't select (§3).
  - Not run: `test_b08_responses_match_contract.py`, `tests/ingress/test_ingress.py`, `test_config_api.py`,
    `test_gateway_feed.py`, `test_gateway_live.py`, `test_live_ticket_api.py`, `tests/meta/test_b13_gate.py`,
    `test_gates_catch_violations.py`.
  - One run covers B21d's and B20b's gate rows too: `make gate DIFF=c6e974d..<merge>`. B20b's range alone selects
    154 of 160 slow files. A replayed range refuses its perf step, so the A/B above stays its own run, after this
    gate and never beside it. B21g alone: `make gate DIFF=<merge>^1..<merge>`.
  - Due before the demo, as B20b's row.
- **§4 No task yet, the "Measured 28 Nov 2026" connect-cost row:** it has two halves.
  - Tick the first, batching the admits' session checks (`- [x] … **B21g**`, `live/sessions.py`).
  - Keep the second open as its own row, since D1 = A kept it out of B21g: subscribe `user:<id>` only once a socket
    holds a ROOM subscription (B21a security-privacy MINOR 3, B21g D1 = A). It is for after the §3 A/B, if the
    connect cost still matters: the next task that changes `Hub.admit`, before the pilot.
- **§4 No task yet, the `registered` recount row** (B21a concurrency m5, security NIT 8): tick it, done in B21g
  (`Hub._takes_registered`). B21a's and B21b's §1 rows, whose "Left" names it, need no edit.
- **§4 B12a, new row** (B12a's spec reads `infra/README.md`, the alerts): the `live_session_check_failed` alert line
  says that `check="connect"` refuses sockets (1013) and `check="recheck"` closes none. B21g security N2, report §7.
  It goes to B12a, or to the next task that changes `infra/README.md` if that comes first.
- **§4 No task yet, new row:** the recheck answers by session id (`auth.live_sessions` returns session ids).
  - It is unreachable now: connects decide by pair, and `auth_sessions.user_id` is insert-only (`auth/repo.py`).
  - The hardening is a pair-returning `live_sessions`. B21g security N1, report §7. The next task that changes
    `app/modules/auth/sessions.py`; no spec names that file today.
- **§4 No task yet, new row:** `test_gateway_live.py::test_snapshot_by_status[POSTPONED]` races the engine.
  - The drop is created inside its funding-gate window, and `make_bidders` inserts the registration in SQL, so
    it can land after the gate postponed and refunded nobody: `registeredCount` 1, wanted 0.
  - Seen once under load on `a1544d2` (28 Nov 2026); it passes alone. Report §7.
  - The next task that changes `test_gateway_live.py` or `tests/_bidders.py`, or before the owed `make gate`
    if it fails there.
- **Unchanged:** `LOBBY_TICK_MS` as a setting (B21g adds no gateway setting).
- **No new spec:** no BLOCKER or MAJOR is left, and every finding is fixed or in a row above.
- **README's Next up:** B21g moves to merged, and B22a is in flight in its own session. Next is
  [B21c](../B21c/spec.md) part 1, the bid decision ceiling, after the owed quiet slot. In that slot, `make gate
  DIFF=c6e974d..<merge>` runs first, then `make perf AB=788b43c`. B21c's own `make perf AB=main` comes after both.
  B22a and B21c both bump the contract, so the second to merge renumbers (0.13.19 / 0.13.20).
