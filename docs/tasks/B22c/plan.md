# B22c — plan: the T−15 reminder, DROP_STARTING, no reminder on a break or an exclusion

**auto-approved** (chain mode, /pm, 29 Nov 2026), under the owner's standing approval (27 Nov 2026: take the
recommended answers). D1 and D2 are product rules and D3 the copy: **the owner answered all three at this gate
(29 Nov 2026), each as recommended**. The rest are plan calls taken as recommended (D4–D8).

Branch `task/B22c` from `main` 6faea24 (contract 0.13.19, migration head 0019), in its own worktree, alongside
B21c part 1 (owns `app/modules/bids/`, `app/shared/idempotency.py`; contract 0.13.20). B22c takes **0.13.21**
(written "0.13.x (B22c)" until B21c merged; set at `0fddf20`).

## 1. Scope (project-lead `scope B22c`: ready, M, no split)

- **One reminder before a drop starts** (O21): the 15-minute SMS (B10's REMINDER_15M; push rows too when push
  exists, none in phase 1) and, new, the **DROP_STARTING inbox row** in the same fan-out. Its
  `x-unimplemented-values` mark goes (the last B22c mark).
- **No reminder to a player on a break or excluded**: no SMS or push queued, none sent (checked again at send
  time), no DROP_STARTING row. B10 checked this for new-drop alerts only.
- **What becomes of B10's 1-minute push reminder** (D1).
- Backlog §4 "### B22c", both rows taken: **NIT 9** (OUTBID skips a player on a break or excluded, when the row is
  written) and **NIT 10** (RESULT_LOST names the winner by the winning bid's handle, as WINNER_ANNOUNCED does).

Not here: Me's fields and My drops (B22b), `smsReminders` on by default for accounts not made by sign-up (B22b's
x-pending), DROP_POSTPONED and reminders for a postponed drop's new start (B25), push (phase 2).

## 2. Decisions

| # | Question | Answer | Who |
|---|---|---|---|
| D1 | B10's REMINDER_1M (push only, T−1 min) | **A: stop its fan-out** (the owner, 29 Nov 2026: "Stop it"). Take it out of `core.notices`' reminder windows; keep the kind, its copy and `REMINDER_KINDS`, so a row queued before the change still renders, and is checked and skipped as any reminder. O21 says one reminder (SMS, T−15) and that chips come with push in phase 2, which decides it again. B: keep it (queues nothing in production today: `PUSH_MODE=none`, and phone accounts have no open id), so it would start unasked the day push arrives. C: a new setting for it (a knob nobody asked for) | owner |
| D2 | Does the T−15 SMS keep following `sms_reminders`? | **A: yes** (the owner, 29 Nov 2026: "Follow the switch"). O14 defines the A4 switch as exactly this ("Drop-start SMS reminders"), the contract says so at sign-up and in `Preferences.smsReminders` ("one, 15 minutes before a drop you joined"), and sending anyway would ignore an opt-out. O21's "We'll text you 15 minutes before" is the copy for a player whose switch is on: drop-frontend shows it only then. No backfill of existing users' switches (B22b turns the default on for accounts not made by sign-up). B: always send it | owner |
| D3 | The 15-minute copy says "Top up now so you're ready" (PRD §5.4) | **Drop "Top up now"** (the owner, 29 Nov 2026: "Change it"): phase 1 has no top-up (demo money, telebirr later), and O21 says the screens say what's true. en `{product} drop starts in 15 min. Open DROP to be ready.`; am `{product} DROP በ15 ደቂቃ ውስጥ ይጀምራል። ዝግጁ ለመሆን DROPን ይክፈቱ።` (the same words as the other am lines; drafts for the M6 copy review). Changes `tests/snapshots/b10_reminders_sms.json`, no golden file | owner |
| D4 | Does DROP_STARTING follow a switch? | **No.** It is the in-app channel, as B22a's rows (WINNER_ANNOUNCED, DROP_CANCELLED) are: the switches choose SMS and push. It goes to each ACTIVE registration's player, not on a break or excluded | plan |
| D5 | The break / exclusion check and `SAFER_PLAY_ENABLED` | **Checked whatever the setting**, as B10's marketing check is: a nudge withheld is the protective side, and it moves no money. *Corrected after the security review (MINOR 2):* the first text said no break can start while the setting is off; that is B20c's (not built on this base: `POST /me/break` still takes a break and joins and bids still answer `ON_BREAK`), so today a break both stops play and stops the nudges. Once B20c lands, a break running from before stops gating play (ADR-021 §6) but would still stop the nudges: B20c decides whether that stays (a BACKLOG row, report §6). Exclusions (staff only) apply either way (ADR-021 §3). See conflict C3 | plan |
| D6 | Where it is checked | **At queueing** (`queue`, for every reminder and marketing notice: one rule, `core.notices.is_nudge`), **at sending** (`_jobs` / `_skip_reason`: a break or exclusion taken after queueing stops the row, SKIPPED `OPTED_OUT` as marketing's: 0011's CHECK has no other reason and a new one would need a migration), **when each inbox row is written** (DROP_STARTING, OUTBID). Read through `limits.interface.restricted_user_ids` (a plain SELECT, no lock), unchanged | plan |
| D7 | DROP_STARTING's params | **`{startAt}`**, the drop's start as the contract's date-time string (`iso_ms`, 0019's CHECK: a string), from the drop row read in the fan-out transaction. Its ref is the drop: one per player and drop (`ON CONFLICT DO NOTHING`) | plan |
| D8 | A missed window | **Nothing**, as B10: no SMS and no DROP_STARTING row once the 15-minute window closed (T−10). The inbox row is written only with the fan-out | plan |

## 3. Design

**`app/core/notices.py`** (pure, tests first)
- `_REMINDER_WINDOWS` holds REMINDER_15M only (D1 A); `due_reminders` returns it in `[start−15m, start−10m)`;
  `reminder_expires_ms` refuses REMINDER_1M (no window). `REMINDER_KINDS` keeps both (send-time checks).
- `is_nudge(kind)`: reminders and new-drop alerts, the notices never sent to a player on a break or excluded.
- D3's copy.

**`app/modules/notifications/service.py`**
- `queue`: `restricted_user_ids` for the users of every nudge (not only marketing); a restricted user's nudge is
  not queued. Marketing keeps its consent check and cap.
- `_reminder`: after `mark_fanout` and the SCHEDULED check, the ACTIVE registrants minus the restricted ones
  (one read at the tick's DB clock `now`); their notices queued; then, **last** (B22a's MINOR-2: `createdAt`
  just before the commit), `inbox.starting_rows` for them, REMINDER_15M only. Same transaction as the fan-out
  mark: once per drop, rolled back together.
- `_jobs` / `_skip_reason`: `restricted` for nudge rows (reminders and marketing), SKIPPED `OPTED_OUT`.
- NIT 10, `_result`: the RESULT_LOST handle is the winning bid's (`inbox_repo.bid_handle`), read once and passed
  to `inbox.result_rows`; `users.interface.handles_of` is no longer imported here.

**`app/modules/notifications/inbox.py`**
- `starting_rows(conn, drop_id, start_at=…, players=…)`: DROP_STARTING `{startAt}` rows via `repo.insert`
  (user order, chunks of 500, `ON CONFLICT DO NOTHING`).
- `result_rows` takes the handle (NIT 10) instead of reading it.
- NIT 9, `_outbid_drop`: the outbid users minus `restricted_user_ids(conn, users, db_now_ms(conn))`, the
  database clock read inside the pass's transaction (no `datetime.now()`). The progress row still advances past
  those bids: a player back from a break gets the next OUTBID, not the old ones.

**Contract** (`contracts/openapi.yaml`, patch **0.13.21**, CHANGELOG): `Notification.type`'s
`x-unimplemented-values` loses `DROP_STARTING: B22c`; the type's description says who gets DROP_STARTING and
when; `params.startAt` gets its description (DROP_STARTING: the drop's start; DROP_POSTPONED: the new start).
Frontend notes: V9 renders DROP_STARTING; "We'll text you 15 minutes before" only while `smsReminders` is on; no
1-minute reminder (D1).

**No migration**: 0019's type CHECK lists DROP_STARTING and its param keys include `startAt` (a string); 0011's
kinds keep REMINDER_1M. Head stays 0019.

**Docs**: the notifications README, TDD §2.4 (B10's line: one reminder now; a B22c line), `app/core/notices.py`'s
docstring. PRD §5.4 is the owner's: its rows are listed in C1–C2, not edited.

## 4. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | One SMS 15 minutes before, to each ACTIVE registrant with `sms_reminders` on (D2), at exactly the window's opening, never twice, none for a missed window, a suspended account or a refunded registration | `tests/integration/test_reminders.py::test_reminders_at_the_right_times_snapshot` (updated: no REMINDER_1M, 3 fan-outs), `::test_late_window_skipped`, `::test_opt_out_after_fan_out_is_respected`, `::test_postponed_drop_no_reminders` |
| 2 | The reminder fires on the real DB clock | `test_reminders.py::test_reminders_on_the_db_clock` (moved from the 1-minute to the 15-minute window; same bound, its `timed_in_verify` entry reworded) |
| 3 | No 1-minute reminder (D1 A) | `tests/unit/core/test_notices.py::test_due_reminders_boundaries` (T−60 s … T−1 ms: none), `::test_reminders_expire_when_their_window_closes`; criterion 1's snapshot |
| 4 | DROP_STARTING `{startAt}` to each ACTIVE player at T−15, in the fan-out's transaction, once; none to an outsider, a refunded registration, or for a missed window or a drop no longer SCHEDULED; follows no switch (D4) | `tests/integration/test_inbox_notices.py::test_drop_starting_goes_to_the_players_at_t15`, `::test_drop_starting_once_and_not_for_a_missed_window` |
| 5 | Served as the contract says | `tests/integration/test_inbox_api.py::test_inbox_matches_the_contract` (a DROP_STARTING row added), `make openapi` (no B22c mark left) |
| 6 | No reminder to a player on a break or excluded: no SMS or push row queued, no DROP_STARTING row | `test_inbox_notices.py::test_no_reminder_on_a_break_or_an_exclusion` |
| 7 | A break or exclusion taken after the reminder was queued stops it at send time (SKIPPED `OPTED_OUT`) | `test_reminders.py::test_a_break_after_the_fan_out_stops_the_reminder` |
| 8 | NIT 9: no OUTBID row for a player on a break or excluded; the pass moves on | `test_inbox_notices.py::test_no_outbid_on_a_break_or_an_exclusion` |
| 9 | NIT 10: RESULT_LOST names the winning bid's handle, not a later rename | `tests/integration/test_notifications.py::test_result_lost_names_the_winning_bids_handle` |
| 10 | `is_nudge`: reminders and new-drop alerts only; app/core at 100 % | `test_notices.py::test_nudges_are_reminders_and_alerts`, `::test_constants_follow_the_docs` |
| 11 | D3's copy | `test_notices.py::test_render_en_copy`, the SMS snapshot |

## 5. Gates and reviews

- **Testing at the owner's word** (memory, 27 Nov 2026): `make check`, then the new and changed test files
  (`-o faulthandler_timeout=600`, output to a file). Slow runs one session at a time with B21c (the run
  handshake). **`make gate` is owed** (BACKLOG §3, in the report's board changes).
- **Perf:** no perf path (notifications, `core/notices` and the inbox job aren't on CLAUDE.md's list);
  `app/modules/limits` is not edited (the bid path imports it). No new wall-clock deadline in a test (criterion
  2's test exists, its entry is reworded); no load/chaos.
- **Reviewers:** security-privacy (who gets a reminder, rule 11 in rows and logs) — must; contract-keeper (the
  0.13.21 patch, the mark); concurrency-clock (the windows on the DB clock, the inbox write and the restricted read
  inside the fan-out transaction, the OUTBID pass's clock). No ledger-money: no money path.

## 6. Doc conflicts (listed, not resolved silently)

- **C1.** PRD §5.4's table (15 min: push + SMS; 1 min: push), its join line ("We'll remind you 15 min and 1 min
  before") and TDD §2.4's B10 line vs the joint plan's **O21** (one SMS at T−15; chips with push in phase 2). O21
  is the owner's later decision (25 Nov 2026); D1 asks the owner what it means for REMINDER_1M. TDD §2.4 is
  updated to the answer; the PRD is left to its owner.
- **C2.** PRD §5.4 calls the 15-minute SMS "opt-in"; O14 says "on by default". 0001 defaults `sms_reminders` to
  false; sign-up sets it from its switch (on in the app by default), and B22b turns the default on for the other
  accounts. D2 asks whether the SMS keeps following the switch.
- **C3.** ADR-021 §6: while safer play is off, a running break "stops being honoured" (no `ON_BREAK` for joins
  and bids; built by B20c, not yet on main), and the B22 spec says reminders are suppressed during a break
  "(matters again once breaks return)". D5 checks breaks for nudges whatever the setting: a withheld nudge is the
  protective side, as B10's marketing check already does. Recorded, not a contradiction of ADR-021 (which is about
  joins and bids); B20c decides whether it stays once its own change lands (report §6).

## 7. Risks

- **Postpone (B25):** a drop postponed after its T−15 fan-out (it stays SCHEDULED with a new start) gets no
  second reminder and no second DROP_STARTING: the fan-out key is `(drop, kind)`, the inbox key `(user, type,
  drop)`. B25's to handle (its §4 row at close).
- **Real SMS:** none leaves production until B16b (AfroMessage); tests use the sink.
- **The OUTBID pass reads `user_limits`** once per drop and pass (a plain SELECT on at most `OUTBID_BATCH` users):
  no lock, off the bid path.
