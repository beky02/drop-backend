# B38 plan — each bid's clock in the bid log

**auto-approved** (`/task B38 auto` from /pm's session, 9 Dec 2026, on the owner's "Merge B37, start B38"). The
recommended answers below are pre-approved under the standing rule: no money moves, no golden file, no breaking
change, no protection removed, no long run.

Scope brief: project-lead, mode scope (9 Dec): READY TO PLAN yes, size M (~2 h + tests), no split, **option (a), no
migration** (head stays 0028), contract 0.13.46 → **0.13.47** (patch, additive). No backlog row taken.

## 1. The shape (contract 0.13.47)

`PublicBid` gains two **required** members (always sent, the B37 precedent), on `GET /drops/{dropId}/bids` (the
players' log while LIVE/PAUSED and the public one), the only place `PublicBid` is served:

- **`resetS`** (`integer ≥ 1 | null`): the clock right after this bid, in whole seconds, rounded up:
  `ceil((deadline_after − accepted_at) / 1000)`, from the bid's own row. It is the phase's reset whenever the reset
  set the deadline, which is almost every bid. When the earlier deadline was later (`core.clock.new_deadline`'s
  `max(current, now + reset)`: a bid soon after a step down to a shorter reset, or soon after a resume that left more
  time than the reset), the bid didn't move the deadline and `resetS` is the clock as it stood, rounded up (D1).
  Null only for a row whose `deadline_after` isn't after its `accepted_at`, which the bid path never writes.
- **`clockLeftMs`** (`integer ≥ 0 | null`): the time left on the deadline in force when the bid was accepted, in
  ms: `in_force − accepted_at`, where `in_force` is:
  - the **largest `deadlineAt` of the drop's `drop.resumed` audit rows with `lastSeq = seq − 1`**, if any (a pause
    with its resume between bid seq−1 and bid seq; a resume never shortens the clock, so the largest is the last);
  - otherwise **bid seq−1's `deadline_after`**;
  - for bid 1, otherwise **the first deadline the engine set**: the `deadlineAt` of the drop's ENGINE
    `drop.started` audit row (`started_at + reset(0)`: a late start is counted).

  No "add the pause" arithmetic: every term is a stored value the server set at the time, so the result is exact.
  `log.csv`, the hash inputs, `tools/verify_hash_chain.py` and the golden files don't change.

**Null, never a guess** (`clockLeftMs`), for exactly these rows (D2):
1. every bid of a drop with a `drop.resumed` row whose `lastSeq` or `deadlineAt` can't be read: resume rows written
   before B21f (29 Nov 2026) have no `lastSeq`, and matching them by time is not exact (a clock step back before
   B21f could misorder times). None on staging, which started on 1 Dec. A `drop.resumed` row not written by the
   admin command (its `actor_type` isn't ADMIN) counts as unreadable too: fail closed, never skipped (review);
2. bid 1 of a drop with no readable ENGINE `drop.started` row and no resume with `lastSeq = 0` (a test's stand-in
   start or a dev seed; every engine start writes one, since B07), or with two such rows;
3. a bid whose previous bid isn't there and with no resume in that gap (a broken chain: `bid_hash_chain` flags it
   nightly; a resume's deadline is exact without it);
4. a result below 0 (records that disagree: `new_deadline` refuses a bid at or after its deadline, so it can't
   happen for a bid this server accepted). Not clamped to 0: a clamp would be a guess.

## 2. Acceptance → tests

| Acceptance criterion | Test(s) |
|---|---|
| `resetS` matches the phase in force in each phase, and the LAST phase's 10 s | `tests/unit/test_b38_bid_clock.py::test_reset_is_the_phase_reset_in_each_phase`, `::test_reset_when_the_earlier_deadline_stands`; property `tests/property/test_b38_bid_clock_props.py::test_derived_clocks_match_the_engine`; integration `test_b38_bid_clocks_api.py::test_clocks_across_phases_pauses_and_the_floor` (bids 1–4, 10) |
| `clockLeftMs` right for bid 1, bid n, back-to-back bids | unit `::test_clock_left_first_bid_from_the_start`, `::test_clock_left_bid_n_and_back_to_back`; integration `test_b38_bid_clocks_api.py::test_clocks_across_phases_pauses_and_the_floor` (bids 1–3) |
| … after a pause and resume (the pause isn't time used) | unit `::test_clock_left_after_a_resume`, `::test_two_pauses_in_one_gap_take_the_last`, `::test_a_pause_before_the_first_bid`; property (random pauses); integration `test_b38_bid_clocks_api.py::test_clocks_across_phases_pauses_and_the_floor` (bid 5) |
| … at the very edge (the time floor, B15): 0 or small, never negative | unit `::test_clock_left_at_the_floor_edge`; property (bids up to 1 ms before the deadline); integration `test_b38_bid_clocks_api.py::test_clocks_across_phases_pauses_and_the_floor` (bid 6 on the floor after a step back, bid 7 1 ms before its deadline) |
| Null only where §1 says, tested | unit `::test_null_without_a_start_row`, `::test_null_for_a_drop_with_an_old_resume_row`, `::test_null_without_the_previous_bid`, `::test_null_below_zero`, `::test_reset_null_for_a_broken_row`, `::test_read_resumes_*`; integration `::test_stand_in_start_gives_null_for_bid_one` |
| The log's existing tests, its CSV and the hash chain unchanged | `test_public_log_api.py` as is, except `test_bids_paged_by_after_seq`'s key set (two new keys); `test_csv_equals_paged_json`, `test_verifier_*` unchanged; `make golden` clean |
| Contract + CHANGELOG, `make openapi` clean | live bodies validated against `PublicBid` by `check()` in the integration file and by `tests/contract/test_b11_responses_match_contract.py`; `make openapi` |
| Privacy: no admin id, reason or note leaves the audit read | the SQL selects `data->>'lastSeq'`, `data->>'deadlineAt'` only; integration `test_b38_bid_clocks_api.py::test_clocks_across_phases_pauses_and_the_floor` (the admins' reason, note and ids never in the body) |

## 3. Files

- `contracts/openapi.yaml` (`PublicBid`, the endpoint's description), `contracts/CHANGELOG.md` (0.13.47), `info.version`.
- **New `app/core/bidlog.py`** (pure, tests first, 100 %): `ResumeMark`, `read_resumes`, `read_start_deadline`,
  `reset_s`, `clock_left_ms`. Not in `core/clock.py`, so the gate's perf selection doesn't reach the bid path.
- `app/modules/public_log/repo.py`: the page queries add `deadline_after` and the previous bid's (`LEFT JOIN bids p
  ON p.drop_id = b.drop_id AND p.seq = b.seq − 1`, `UNIQUE (drop_id, seq)`); one audit read per page
  (`audit_log_entity_idx`).
- `app/modules/public_log/service.py` (`bids_page`), `app/modules/public_log/README.md`.
- Tests: the unit, property and integration files above (contract validation in the integration file and B11's); `tests/_fake_clock.py` (B15's `FakeClock` moved
  out of `test_b15_clock_step.py` so both files use it; b15 imports it, nothing else changes there).

No migration, no flag, no WS event, no `ErrorCode`, no golden, no dependency.

## 4. Decisions (recommended answers, pre-approved)

- **D1 `resetS`** = `ceil((deadline_after − accepted_at)/1000)`, the clock right after the bid (the lead's B). It is
  029's formula. It equals `Phase.resetS` whenever the reset won, and the frontend's "0:03 → 0:10" stays true when
  it didn't. Rejected: the phase's reset only (then "4:58 → 3:00" would show the clock going down when it didn't
  move); a third field (029 asked for two).
- **D2 `clockLeftMs`** integer|null with the four null cases of §1. Rejected: matching pre-B21f resumes by time
  (not exact); clamping at 0.
- **D3** both members required (always sent), nullable. `resetS` nullable too, for case 4 of its own (a row the bid
  path can't write), so a broken row never fails the whole page with a 500.
- **D4 where the audit read lives:** in `public_log/repo.py`, as its `_CANCELLED_AT` read already does (same module,
  same table, same index). The lead suggested a reader in `audit/interface.py`; the precedent wins, and the SQL picks
  out the two fields so no admin id, reason or note leaves the database.
- **D5 bid 1's start deadline** from the ENGINE `drop.started` row (the value the engine set), not recomputed from
  `drops.started_at` + phases (which would give a stand-in start a made-up value).

## 5. Differences from drop-frontend's request 029 (CHANGELOG and the report say them)

1. `clockLeftMs` is `integer | null` (029: integer). Null cases in §1; none for a drop on staging today.
2. `resetS` is `integer | null`, and its meaning is pinned: the clock right after the bid, rounded up, which is the
   phase's reset except when the bid didn't move the deadline. The clock after a bid is
   `max(clockLeftMs, resetS·1000)` to the second. 029's "as the engine decided it": the bid's own transaction
   decides it, not the engine.
3. Both members are required (029 didn't say).

## 6. Doc conflicts (listed, resolved by the lead's reading of the code; none needs the owner)

1. **Spec scope 1 vs `core.clock.new_deadline`:** "deadline_after − accepted_at in whole seconds … exact" holds only
   when the reset wins; with `max(current, now + reset)` it isn't whole seconds and isn't the reset. → D1.
2. **Spec scope 2 "moved by any pause":** a resume sets `now + max(left at the pause, reset)`
   (`core.clock.resume_deadline`), not the old deadline plus the pause. The resume's audit `deadlineAt` is the value
   in force. → §1.
3. **029 `clockLeftMs: integer` vs the spec's integer|null:** the spec's (null where it can't be exact). → §5.

## 7. Gates, panel, risks

- **Run:** the task's tests (unit, property, contract, the new integration file, `test_public_log_api.py`,
  `test_b15_clock_step.py` after the fixture move) and `make check`. **Owed (BACKLOG §3):** `make gate`. **Perf:**
  not required (no perf path; no migration).
- **B13a:** the integration file freezes the database clock (B15's `FakeClock`): exact values, no wall-clock bound.
- **Panel:** concurrency-clock (the deadline in force across start, bids, resumes; the floor; `lastSeq`),
  contract-keeper (0.13.47, nullability, the 029 differences), security-privacy light (a public read of
  `audit_log`). No ledger-money: nothing moves.
- **Risks:** a page now reads the drop's start/resume audit rows (a handful per drop, indexed) and joins each bid
  to its previous one (unique index): small. The players' log while LIVE is read often; the read is still one
  snapshot, no lock.
