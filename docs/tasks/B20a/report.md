# B20a report — join while live: the lock, the early refusal, `joinOpen`, `maxBids`

Branch `task/B20a` from main `abe303e` (contract 0.13.11 → **0.13.13**, after B24's 0.13.12;
migration head 0016, no migration), in its own worktree alongside B24. Plan: `docs/tasks/B20a/plan.md` (auto-approved; **the owner, 28 Nov 2026: "choose the
best i do not know"** → D1 = (a) with the start time as the switch, the long runs owed).

## 1. What changed
- **`app/core/schedule.py`:** `join_open(status, opens_at, deadline_at, now)` (SCHEDULED from opens, also past the
  start; LIVE before the deadline; else closed) and `join_exclusive(status, start_at, now)` (LIVE, or SCHEDULED
  from `start_at`). `registration_open` removed (its one caller was the join). Unit and property tests; no golden
  CSV.
- **The join** (`modules/registrations`): owns its transactions, at most 3 tries; replay → ALREADY_JOINED (an
  unlocked read, before every 409) → the peek (FLAG_OFF, then JOIN_CLOSED, no lock) → the drop lock
  (**`FOR SHARE` before the start time, `FOR UPDATE` from it**) → the decision time (exclusive: `bid_now` with
  the last bid, and the user's row `FOR KEY SHARE NOWAIT`, one statement) → `join_open` again (decides) → the play
  gate → INSERT `RETURNING registered_at` → the entry fee (exclusive: wallet `NOWAIT`, no savepoint) → outbox
  `registered` → store. An exclusive try that meets a busy wallet or user row rolls back, pauses 20/50 ms, asks
  `may_retry` (the join limit), then 503 + `Retry-After`. A shared join keeps B09c's 50 ms wallet wait.
- **`modules/drops`:** the peek reads `deadline_at` and `entry_fee_santim`; `lock_for_registration(…,
  exclusive=False)` (B16e's rename keeps the share lock); `DropView.join_open(now)`; `joinOpen` on summaries and
  detail (the DB clock once per request); admin create passes its clock.
- **`maxBids`** (the ladder's length): `MyDropState`, WS `snapshot`, both `you` builders, the gateway's field list.
- **Contract 0.13.13:** B20a's marks removed (`joinOpen`, the three `maxBids`, `registrationClosesAt`'s and WS
  `registered`'s pending, the join's and the bid's B20a halves); the rest moved to **B20b** (body,
  ENTRY_FEE_ACK_REQUIRED, `entryFeeAcknowledged`) and **B20c** (limits/break 409, "no limit checks while safer
  play is off"); the 409 order reads EXCLUDED | ON_BREAK; the live join's 503 text. Answers request 019.
- **Docs:** CLAUDE.md rule 3 (join: `FOR SHARE` before the drop's start time), ADR-012's amendment, ADR-019's "As
  built", TDD §5.5, PRD §1.1 (Joining), §4.1 rule 1, §4.4's join line, the registrations, drops and core READMEs.
  Specs for B20a, B20b and B20c; B20's spec notes the split.

## 2. Criteria ↔ evidence
_(filled in below)_
