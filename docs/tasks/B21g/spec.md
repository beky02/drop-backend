# B21g — the gateway's connect-time session checks, batched into one read per window

**Status:** listed from B21a's security-privacy review (MINOR 3) and the owed-run perf A/B of 28 Nov 2026
(`make perf AB=abbbabd`, BACKLOG §4 No task yet, the connect-cost row); spec written by the project-lead
(28 Nov 2026). Not approved yet. The owner's standing approval (27 Nov 2026) takes the recommended answers.
**Depends on:** B21a (merged `4bf5bab`: every socket signed in, the session check at admit).
**Blocks:** nothing for the M2 demo (two phones); due before the pilot, with B21a's K re-measure (BACKLOG §3).
**Read first:** `app/modules/live/hub.py` (`admit`, `_check_user`, `recheck_sessions`, `Channels`),
`app/modules/live/source.py` (`DbLiveSource.live_sessions`, `SESSION_READS`), `app/modules/auth/sessions.py`
(`live_sessions`), `docs/decisions/ADR-014-live-gateway.md` (D37's line on the session permits, B21a's amendment),
`docs/tasks/B21a/report.md` (§5, §7 risk 3, §8), `tests/unit/live/fakes.py`, `tests/unit/live/test_hub.py`
(the admit tests near line 360).

## Goal
A connect storm costs a few session reads, not one per socket. Today each `admit` reads its own
`(session, user)` pair through `live_sessions` on the 2 `SESSION_READS` permits (two statements each: the
sessions, then `active_user_ids`), so 5,000 sockets queue for ~2,500 rounds: the A/B measured connect-and-snapshot
at 5,000 sockets p50 296 → 5,153 ms, p95 515 → 10,095 ms against main before B21a. The 60 s recheck already reads
every socket's pair in one call (`recheck_sessions`); connects should do the same, without weakening the check.

## Scope (M, ~1.5 h + gates; no contract change, no migration, no setting)
- A small batcher in `app/modules/live/` (a new `admits.py`, or beside the hub: the plan says which) used by
  `Hub._check_user`: an admit adds its pair and awaits its own future. At most one admit read is in flight
  (group commit): with none in flight a read starts on the next loop turn with every pair waiting; pairs that arrive
  while one is in flight go into the next read when it finishes. No timer, so a lone connect waits no longer than
  today. At most `SESSION_BATCH_MAX` pairs per read (a module constant, 500 recommended).
- The read is a hub task (`_spawn`), not the waiter's: a socket that goes away while waiting cancels only its own
  future. `aclose` settles every waiter.
- A pair is decided on its own pair, as with today's one-pair read: `live_sessions` returns session ids, so a read
  never holds one session id with two user ids (the second waits for the next read).
- The recheck keeps its own call. With one admit read in flight, the second `SESSION_READS` permit is always free
  for it: a connect storm never delays a revocation's close.
- Unchanged: the cap check and `_admitting` before any await, the user's channel `acquire`, the per-user cap
  (4409), the close codes, the log events.
- Docs: `app/modules/live/README.md` (`source.py`'s line), ADR-014 (a B21g line under B21a's amendment: the connect
  cost; D37's "own 2 read permits" line).
- Out (D1 = A): subscribing `user:<id>` only once a socket holds a ROOM subscription stays the §4 row. It changes
  what a socket buffers before its snapshot, a concurrency change of its own.

## Criteria
1. **One read per window:** N admits that arrive while a read is in flight cost one more read, not N; a lone admit
   with nothing in flight is read at once. A unit test counts `FakeSource`'s session reads and the pairs in each
   (one held read, then 50 admits: 2 reads, the second with 50 pairs), and one with more than `SESSION_BATCH_MAX`
   waiting (two reads after the held one).
2. **The check holds:** a revoked or ended session, or an inactive user, is still refused at connect with 4401 (unit
   tests on `FakeSource.live`; `tests/integration/test_gateway_sessions.py::test_revoked_session_closed_4401`). A pair
   is never answered by a read that began before it arrived (unit test: hold the read, admit a second socket, end
   its session, release: refused). `(S, A)` and `(S, B)` in one window: only the owner's is admitted.
3. **Failure and caps:** a failed batch read closes every socket waiting on it with `CLOSE_TRY_AGAIN` (1013), logs
   `live_session_check_failed` once per read (`safe_error_fields`), and the next admit reads again. While admits
   wait, `_admitting` counts them toward `GATEWAY_MAX_SOCKETS` (the socket past the cap is refused before any
   read). A waiter cancelled mid-read leaves the others admitted and `_admitting` at 0. After `aclose` no waiter
   hangs. Unit tests.
4. **No new clock read in a test** (B13a): the tests drive the batcher with `FakeSource`'s gate and `settle()`, no
   sleeps; `python -m tools.timing_scan` exits 0.
5. **Measured, owed:** `make perf AB=main` (or `AB=788b43c`) on `tests/concurrency/test_gateway_fanout_load.py`:
   the connect-and-snapshot p50/p95 at 5,000 sockets in the report, and the fan-out window within noise. Expected
   well below 10 s but not back to 515 ms (assumed, not measured): each player socket still costs its `you` read on
   the 8 `GATEWAY_READ_CONCURRENCY` permits and its user's SUBSCRIBE. The number goes in ADR-014; above ~2 s p95, a
   §4 row for the `you` reads.

## Gates
`make check`, the new unit tests, and the slow files that read sessions: `tests/integration/test_gateway_sessions.py`,
`test_admin_sessions_revoke.py`, `test_live_reads.py`, `test_no_pii_in_logs.py`. `make gate` and criterion 5's
`make perf AB=…` (the gateway, B13) are owed at the owner's word (BACKLOG §3), best in one quiet slot after B20b and
B21g both merge. No load or chaos run (the K re-measure is B21a's §3 row).

## Files
`app/modules/live/` (`hub.py`, `source.py`, a new `admits.py` if the plan keeps it apart, `README.md`),
`tests/unit/live/` (`fakes.py`: a session-read counter, the pairs per read, a gate and a failure switch on
`live_sessions`; a new `test_admits.py`), `docs/decisions/ADR-014-live-gateway.md`, `docs/tasks/B21g/`. Not B20b's
files (registrations, users, `admin/users_router.py`, `errors.py`, the contract, migration 0018, `tests/_api.py`,
`tests/_bidders.py`, `tools/seed.py`), and not `app/modules/auth` (its `live_sessions` is unchanged).

## Decisions
- **D1** — `user:<id>` only for ROOM sockets: **A** out of this task (the §4 row stays) · B in this task.
  Recommended A (taken under the standing approval).
