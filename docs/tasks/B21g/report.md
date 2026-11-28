# B21g report — the gateway's connect-time session checks, batched

Branch `task/B21g` from main `86a8c57` (contract 0.13.17, migration head 0017), in its own worktree
(`b21g-695d34`), alongside B20b. No contract, migration, golden, setting or dependency change. It touches a perf
path (the gateway, `app/modules/live`), and its perf run is owed (§3).

## 1. What changed
- **`app/modules/live/sessions.py`** (new): `SessionChecks`, used by `Hub._check_user`. It batches the session
  checks as a group commit, with no timer.
  - With no read in flight, a read starts at the event loop's next pass. It carries every check waiting then.
  - Checks that arrive during a read wait for the next one, which starts when the current read ends. So a lone
    connect waits no longer than before, and a storm costs one read per read time.
  - At most `BATCH_MAX` = 500 pairs per read. Only one connect read is in flight at a time, so the recheck
    always has the other `SESSION_READS` permit.
  - **Never an older answer.** A read takes its pairs when it starts and answers only the checks already
    waiting. A second socket of a session that is already in a read in flight waits for its own read.
  - **One user id per session id per read.** `auth.live_sessions` answers with session ids, so `(S, B)` read
    together with `(S, A)` would pass on A's session. The second pair waits for the next read.
  - The read is the hub's task (`Hub._spawn`). A waiter that is cancelled drops out alone.
  - A failed read refuses each socket in it with 1013 (`SessionCheckError`). It logs `live_session_check_failed`
    once, with `sockets=<n>` and `safe_error_fields`. `close()` runs at shutdown and refuses every check still
    waiting, and any later one.
- **`app/modules/live/hub.py`**
  - `_check_user` goes through the batcher. On `SessionCheckError` it answers `CLOSE_TRY_AGAIN`; on not live,
    `CLOSE_TICKET`. The rest of `admit` is unchanged: the cap check and `_admitting` before any await, the user's
    channel, 4409.
  - `aclose` closes the batcher first. The recheck keeps its own direct call.
  - **Folded in** (BACKLOG §4, B21a concurrency-clock m5 / security-privacy NIT 8): `_registered_loop` skips the
    recount when no subscription of the drop is syncing or takes `registered` (`_takes_registered`).
- **`app/modules/live/source.py`**: `SESSION_READS`'s comment (the connects' batch on one permit, the recheck on
  the other).
- **Tests**
  - `tests/unit/live/test_session_checks.py` (new, 13 tests).
  - `tests/unit/live/test_hub_modes.py::test_no_recount_for_a_drop_of_outsiders`.
  - `tests/unit/live/fakes.py`: `FakeSource` gains a session gate of its own (`hold_sessions` /
    `release_sessions`), each read's pairs (`session_reads`), `fail_sessions`, `session_users` (a session's owner,
    answered as `auth.live_sessions` does) and `count_reads`. It reads `live` when a read starts.
- **Docs**
  - ADR-014: a B21g amendment, and D37's and B21a's lines on the session permits.
  - `app/modules/live/README.md`: `sessions.py`, `source.py` and the recount.
  - The spec (written by the project-lead), the plan, this report.

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | One read per window | `test_a_lone_admit_is_read_at_once` (1 read of 1), `test_admits_together_share_one_read` (50 admits → 1 read of 50), `test_admits_during_a_read_share_the_next_one` (a held read, then 50 → reads of 1 and 50), `test_a_batch_holds_at_most_batch_max_pairs` (a held read, then 510 → 1, 500, 10), `test_two_sockets_of_one_session_share_a_read` — all pass |
| 2 | The check holds | `test_a_revoked_or_ended_session_is_refused_in_a_batch` (two dead in six → 4401, the four admitted, one read); `test_a_read_in_flight_never_answers_a_later_socket` (same pair, revoked during the first read → the second socket 4401); `test_one_session_id_with_two_users_is_read_apart` (`(S, A)` and `(S, B)` → reads of 2 and 1, B 4401); the existing `test_hub.py::test_admit_refuses_an_ended_session_and_a_full_process`. **Mutations:** without the one-owner rule, the cross-user test fails; with a pair cache answering from the read in flight, the read-in-flight test fails. End to end: `test_gateway_sessions.py::test_revoked_session_closed_4401` (§3) |
| 3 | Failure and caps | `test_a_failed_read_refuses_each_waiting_socket_1013` (20 → 1013, one log line with `sockets=20` and only `safe_error_fields` keys, then 20 admits read again and fit the cap of 20); `test_waiting_admits_count_toward_the_socket_cap` (5 waiting, the 6th refused 1013 before any read); `test_a_cancelled_admit_leaves_the_others_admitted` (cancelled mid-read and while queued: the others admitted, the slots given back); `test_aclose_leaves_no_admit_waiting`; `test_the_recheck_reads_on_its_own_during_a_connect_read` — all pass |
| 4 | No new clock read in a test | the tests use `FakeSource.hold_sessions()` and `settle()` only. `python -m tools.timing_scan` exits 0 and lists none of the new tests |
| 5 | Measured, owed | `make perf AB=788b43c` on `tests/concurrency/test_gateway_fanout_load.py`: **owed** (§3, §6) |
| fold | No recount for a drop of outsiders | `test_no_recount_for_a_drop_of_outsiders`: a lobby only → 0 reads; a socket syncing (asserted mid-sync, its read held) → 1; a ROOM socket → 2, and it gets the count. **Mutations:** without the skip → fails; without the "syncing" half → fails |
