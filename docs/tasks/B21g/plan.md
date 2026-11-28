# B21g — plan: the gateway's connect-time session checks, batched

**auto-approved** — chain mode (/pm, 28 Nov 2026). The recommended answers below are taken under **the owner's
standing approval (27 Nov 2026)**, "Yeah lets accept there recommendations". Branch `task/B21g`, cut from `main`
at `86a8c57` in worktree `b21g-695d34`, running beside B20b. No file is shared with B20b.

## 1. What changes
- **New `app/modules/live/sessions.py`: `SessionChecks`**, a group-commit batcher used by `Hub._check_user`. An
  admit adds its `(session, user)` pair and awaits its own future.
  - With no read in flight, a read starts on the loop's next pass (`call_soon`). It carries every pair waiting
    then: the admits that arrived together.
  - While a read is in flight, new pairs wait. The next read starts as soon as the current one ends.
  - There is no timer, so a lone connect waits no longer than it does today. The window is the read in flight:
    a storm costs one read per read time.
  - At most `BATCH_MAX` = 500 pairs per read (the spec's `SESSION_BATCH_MAX`). Only one connect read is in flight
    at a time.
  - The read is a hub task (`spawn` = `Hub._spawn`), not the waiter's. A waiter that is cancelled cancels only
    its own future.
  - A failed read refuses every waiter in it with `SessionCheckError` (the hub answers 1013). It logs
    `live_session_check_failed` once, with `sockets=<n>` and `safe_error_fields`. The next admit reads again.
  - `close()`, called from `Hub.aclose`, refuses every waiter, and any later check, so nothing hangs.
- **One user id per session id per read.** `auth.live_sessions` returns session ids, not pairs. A read that held
  `(S, A)` and `(S, B)` would therefore admit B on A's session. So when a batch is built, a pair whose session
  id is already in the batch with another user id waits for the next read. Two sockets of one session (the same
  pair) share a read.
- **Never an older answer.** A waiter is only answered by a read whose pairs were taken after it joined. It never
  shares the answer of a read in flight, even for the same pair, so a revoke between that read and its ticket
  redemption is still refused (4401).
- **`hub.py`**:
  - `_check_user` calls `self._sessions.live(...)`. On `SessionCheckError` it returns `CLOSE_TRY_AGAIN`; on
    False, `CLOSE_TICKET`. The rest is unchanged: the cap check and `_admitting` before any await, the user's
    channel, the per-user cap (4409).
  - `aclose` closes the batcher first.
  - The recheck keeps its own direct call (one read for every socket already). With one connect read in flight,
    the second `SESSION_READS` permit is always free for it.
- **Folded in (the lead's recommendation, BACKLOG §4 No task yet):** the `registered` recount is skipped when no
  subscription of the drop can take it. "Can take it" means a subscription is syncing (it may become ROOM) or
  takes `registered` (ROOM). B21a concurrency-clock m5 and security-privacy NIT 8.
  - The check runs in `_registered_loop` before each read.
  - Why skipping is safe: a subscription that starts syncing later reads a snapshot that began after the skip,
    and that snapshot holds the count.
- **`source.py`**: the docstring on `SESSION_READS`: connects take one permit at a time, the recheck the other.
- **Docs**:
  - `app/modules/live/README.md`: a `sessions.py` line, and `source.py`'s line.
  - ADR-014: a B21g line under B21a's amendment, on the connect cost and D37's permits.

No contract change. No migration. No new setting. No dependency.

## 2. Criteria → tests
New file `tests/unit/live/test_session_checks.py` (hub + `FakeFeed` + `FakeSource`). The recount test goes in
`tests/unit/live/test_hub_modes.py`, whose rig decides modes with the fake clock.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | One read per window | `test_a_lone_admit_is_read_at_once`, `test_admits_together_share_one_read`, `test_admits_during_a_read_share_the_next_one` (held read, 50 admits → 2 reads, the second with 50 pairs), `test_a_batch_holds_at_most_batch_max_pairs` (held read, then 510 → reads of 1, 500, 10) |
| 2 | The check holds | `test_a_revoked_or_ended_session_is_refused_in_a_batch` (mixed batch: the dead ones 4401, the rest admitted, one read), `test_a_read_in_flight_never_answers_a_later_socket` (same pair, revoked between the reads → the second socket 4401), `test_one_session_id_with_two_users_is_read_apart` (`(S, A)` and `(S, B)` → 2 reads, only A admitted); the existing `test_hub.py::test_admit_refuses_an_ended_session_and_a_full_process`; end to end `tests/integration/test_gateway_sessions.py::test_revoked_session_closed_4401` (slow) |
| 3 | Failure and caps | `test_a_failed_read_refuses_each_waiting_socket_1013` (one log line with `sockets=20`, then the next admit reads again and the 20 slots are free), `test_waiting_admits_count_toward_the_socket_cap` (the socket past the cap is refused before any read), `test_a_cancelled_admit_leaves_the_others_admitted` (cancelled while held, and while queued), `test_aclose_leaves_no_admit_waiting` |
| 4 | No new clock read in a test | the tests use `FakeSource.hold_sessions()` and `settle()` only; `python -m tools.timing_scan` exits 0 |
| 5 | Measured, owed | `make perf AB=788b43c` on `tests/concurrency/test_gateway_fanout_load.py` (connect-and-snapshot p50/p95 at 5,000 sockets, fan-out window within noise): owed, BACKLOG §3, one quiet slot after B20b and B21g both merge |
| fold-in | Recount skipped with no taker | `test_hub_modes.py::test_no_recount_for_a_drop_of_outsiders` (lobby-only → no `registered_count` read; with a syncing or ROOM subscription → the read) |

`FakeSource` gains:
- `session_reads`: the pairs of each read.
- `hold_sessions()` / `release_sessions()`: a gate of its own, so `hold()` for snapshots keeps its meaning.
- `fail_sessions`.
- `session_users`: a session's owner. A pair with another user id is not live, but its session id still comes
  back for the owner's pair, as with the real `live_sessions`.
- `count_reads`.

The fake reads `live` when a read starts, like a statement.

## 3. Gates (the owner's word: no `make gate` / `make perf` / `make verify` for now)
- `make check`, the new unit tests, and `python -m tools.timing_scan`.
- The slow re-runs, one session at a time with B20b (the run handshake), `-o faulthandler_timeout=600`, output to
  a file: `tests/integration/test_gateway_sessions.py` (the lead added it), `test_admin_sessions_revoke.py`,
  `test_live_reads.py`, `test_no_pii_in_logs.py`.
- **Owed** (BACKLOG §3, "Board changes for the merge"): `make gate`, and `make perf AB=788b43c` on
  `test_gateway_fanout_load.py` (required for the gateway, B13), best once after B20b and B21g both merge.
- Reviewers: **concurrency-clock** and **security-privacy**, after the tests and never alongside a slow run.

## 4. Backlog rows
- **Taken:**
  - The connect-cost row (§4 No task yet, "Measured 28 Nov 2026"; B21a security-privacy MINOR 3). It is ticked at
    close, with the perf owed.
  - The `registered` recount row (§4, B21a concurrency m5 / security NIT 8).
- **Left:**
  - `user:<id>` only for ROOM sockets (D1 = A).
  - `LOBBY_TICK_MS` as a setting (no config change here).
  - The load/chaos viewers on sessions.
  - One `sample_db_clock`.

## 5. Decisions (taken under the standing approval)
- **D1 = A:** `user:<id>` stays subscribed at admit. Subscribing it only once a socket holds a ROOM subscription
  changes what a socket buffers before its snapshot, which is a concurrency change of its own.
- **The window: no timer** (group commit). The owner's approval allowed a window that "adds a few ms". A timer
  would add its length to a lone connect and batch nothing more in a storm, because while one read runs, the
  next batch fills anyway.
- **Batch cap 500, one connect read in flight.** The cap bounds the statement (`id = ANY(:ids)` and
  `active_user_ids`). One read in flight leaves the recheck its own permit, so a storm never delays closing a
  revoked session. Throughput is not capped: a read of 500 takes a few ms.
- **The batcher's name:** `sessions.py` (`SessionChecks`), not the spec's `admits.py`. It checks sessions, and
  the hub's `admit` stays where admission lives.

## 6. Risks
- **Security.** Cross-user pairs in one read: closed by the one-owner-per-session rule and its test. Only a
  forged ticket could hold `(S, B)`, since the API binds `{u, s}` when it issues one. The recheck reads all
  sockets in one call and has the same shape. Because a connect can no longer admit such a pair, the recheck can
  never see one.
- **Staleness.** Joining a read in flight would miss a revoke made in between. The rule is that pairs are taken
  at read start, and only waiters already there are answered (the second criterion-2 test).
- **One slow read stalls every connect for its duration.** It is bounded by the gateway's 5 s
  `statement_timeout`. Today the 2 permits are held the same way, and each socket then queues behind ~2,500
  reads.
- **Timing (assumed, not measured).** After this change, the players' `you` reads (8 permits) and their
  user-channel SUBSCRIBEs are the rest of the connect cost. The 515 ms base was spectators with no per-socket
  read, so the two sides aren't like for like. The owed A/B gives the number. Above ~2 s p95, a §4 row follows
  for the `you` reads.
- **The A/B base `788b43c`** comes before B20b too. A run after both merge measures both: the report says so.

## 7. Doc conflicts
None. ADR-014 has two lines that this change makes stale: D37's "own 2 read permits", and B21a's amendment ("a
session read (on the 2 session permits)"). They are updated in a B21g line. That is an edit, not a conflict.
