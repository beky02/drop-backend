# B22c report — the T−15 reminder, DROP_STARTING, no nudge on a break or an exclusion

Branch `task/B22c` from main `6faea24`, with main `e1ad723` (B21c part 1, 0.13.20) merged in at `0fddf20` (contract
0.13.19 → **0.13.21**; migration head 0019, unchanged), in its own worktree alongside B21c part 1. Plan: `docs/tasks/B22c/plan.md` (auto-approved; **D1–D3
answered by the owner at the plan gate, 29 Nov 2026, each as recommended**; D4–D8 under the owner's standing
approval, 27 Nov 2026). Spec: `docs/tasks/B22c/spec.md`. Scope brief: the project-lead (`scope B22c`): ready, M,
no split, no migration, no perf path; BACKLOG §4 "### B22c" NIT 9 and NIT 10 folded in.

## 1. What changed
- **`app/core/notices.py`** (pure, tests first, 100 % covered):
  - **One reminder** (D1, the owner: "Stop it"; O21): `_REMINDER_WINDOWS` keeps REMINDER_15M only, so the
    1-minute push is never queued. Its kind, copy and `REMINDER_KINDS` stay, for phase 2's push and its chips, and
    so a row queued before the change still renders and is checked as a reminder.
  - `is_nudge(kind)`: the reminders and NEW_DROP, the notices a player on a break or excluded never gets.
  - The 15-minute copy (D3, the owner: "Change it"): en `{product} drop starts in 15 min. Open DROP to be
    ready.`; am `{product} DROP በ15 ደቂቃ ውስጥ ይጀምራል። ዝግጁ ለመሆን DROPን ይክፈቱ።` (drafts for the M6 copy review).
- **`app/modules/notifications/service.py`**:
  - `queue`: `restricted_user_ids` for the users of every nudge (B10 read it for marketing only). A restricted
    user's reminder or alert is not queued; marketing keeps its consent check, quiet hours and cap.
  - `_reminder` (the 15-minute fan-out, one transaction per drop): after `mark_fanout` and the SCHEDULED check,
    the ACTIVE registrants minus those on a break or excluded (at the tick's DB clock); their SMS/push rows by
    their switches (D2, the owner: "Follow the switch"); then, **last** (B22a's MINOR-2), the DROP_STARTING rows.
  - Send time (`_jobs`, `_skip_reason`): the break/exclusion recheck for every nudge row (SKIPPED `OPTED_OUT`, as
    marketing's: 0011's CHECK has no other reason; a new one would need a migration).
  - NIT 10 (`_result`): RESULT_LOST's `winnerHandle` is the winning bid's (`inbox_repo.bid_handle`), read once
    and passed to `inbox.result_rows`; `users.interface.handles_of` no longer imported here.
- **`app/modules/notifications/inbox.py`**: `starting_rows` (DROP_STARTING `{startAt}`, the drop's start as the
  contract's date-time string via `iso_ms`; ref = the drop, so one per player and drop; `inbox_repo.insert`, user
  order, chunks of 500, `ON CONFLICT DO NOTHING`); `result_rows` takes the handle; NIT 9 in `_outbid_drop`: the
  outbid users minus `restricted_user_ids` at `db_now_ms(conn)` inside the pass's transaction (the progress still
  moves past those bids).
- **`app/modules/limits`**: unchanged (`restricted_user_ids` called as it is; the bid path imports limits).
- **Contract 0.13.21** (above B21c's 0.13.20): `Notification.type` loses its
  `DROP_STARTING: B22c` value mark; DROP_STARTING's description says who gets it and when; `params.startAt` is
  described. CHANGELOG entry with Frontend notes (DROP_STARTING written; one reminder, the SMS, only with
  `smsReminders` on; no 1-minute reminder). Additive.
- **Docs**: TDD §2.4 (B10's line: one reminder; a B22c line); the notifications README; `core.notices`, `service`
  and `inbox` docstrings. PRD §5.4 not edited (plan §6 C1, C2).
- **Tests**: `tests/unit/core/test_notices.py`; `tests/integration/test_reminders.py`,
  `test_inbox_notices.py`, `test_inbox_api.py`, `test_notifications.py`; `tests/_notify.py` (`restrict`,
  `unrestrict`); `tests/contract/test_b17_v2_contract.py` (C39: DROP_STARTING built); `tests/meta/timed_in_verify.py`
  (`unrestrict`; the moved DB-clock test reworded); `tests/snapshots/b10_reminders_*.json` (regenerated).

## 2. Criteria ↔ evidence
Plan §4's criteria.
| # | Criterion | Evidence |
|---|---|---|
| 1 | One SMS at T−15 to ACTIVE registrants with `sms_reminders` on; exactly at the window's opening; never twice; none for a missed window, a suspended account, a refunded registration | `tests/integration/test_reminders.py::test_reminders_at_the_right_times_snapshot` (only REMINDER_15M rows, 3 fan-outs, the snapshot), `::test_late_window_skipped`, `::test_opt_out_after_fan_out_is_respected`, `::test_postponed_drop_no_reminders` |
| 2 | On the real DB clock | `test_reminders.py::test_reminders_on_the_db_clock` (the 15-minute window now) |
| 3 | No 1-minute reminder | `tests/unit/core/test_notices.py::test_due_reminders_boundaries`, `::test_reminders_expire_when_their_window_closes`; criterion 1, criterion 2's last assert |
| 4 | DROP_STARTING `{startAt}` to each ACTIVE player at T−15, once, whatever their switches; none to an outsider, a refunded registration, for a missed window or a drop no longer SCHEDULED | `tests/integration/test_inbox_notices.py::test_drop_starting_goes_to_the_players_at_t15` (also through `GET /me/notifications`), `::test_drop_starting_once_and_not_for_a_missed_window` |
| 5 | Served as the contract says | `tests/integration/test_inbox_api.py::test_inbox_matches_the_contract` (a DROP_STARTING row); `tests/contract/test_b17_v2_contract.py` C39; `make openapi`: "contract drift: OK", no B22c mark |
| 6 | No SMS/push queued and no DROP_STARTING for a player on a break or excluded (safer play off) | `test_inbox_notices.py::test_no_reminder_on_a_break_or_an_exclusion` |
| 7 | A break or exclusion after queueing stops the reminder at send time | `test_reminders.py::test_a_break_after_the_fan_out_stops_the_reminder` |
| 8 | NIT 9: no OUTBID on a break or exclusion; progress moves on; the next OUTBID after the break | `test_inbox_notices.py::test_no_outbid_on_a_break_or_an_exclusion` |
| 9 | NIT 10: RESULT_LOST names the winning bid's handle | `tests/integration/test_notifications.py::test_result_lost_names_the_winning_bids_handle` |
| 10 | `is_nudge`; app/core 100 % | `test_notices.py::test_nudges_are_reminders_and_alerts`; `make check` |
| 11 | D3's copy | `test_notices.py::test_render_en_copy` (en and am); the SMS snapshot |
| — | One drop's failing fan-out doesn't stop the others; it rolls back alone and the next tick redoes it | `test_reminders.py::test_a_failing_drop_does_not_stop_the_others` |
| — | A suspended account gets no DROP_STARTING (as no SMS) | `test_inbox_notices.py::test_drop_starting_goes_to_the_players_at_t15` |

## 3. Runs
At the owner's word (27 Nov 2026): `make check` and the changed test files only; `make gate` is owed (§5). On AC
power. Logs in the session's scratchpad.
- **`make check`**: the first run, before `fd86e99`, had 2 failures, both fixed in that commit (C39's item list
  still expected the DROP_STARTING mark; `tests/_notify.py::unrestrict` needed its `timed_in_verify` entry). On
  `fd86e99`: 3,947 passed, 1 skipped, 3 xfailed. On `4d7a04b` (the review fixes): 3,947 passed, 1 skipped, 3
  xfailed. On `0fddf20` (main merged in, 0.13.21): 3,950 passed, 1 skipped, 3 xfailed. Each with ruff, ruff
  format, mypy (changed files) and import-linter (6 kept).
- **`make openapi`** on `0fddf20`: "contract drift: OK"; marks per task: B20c 6, B21e 1, B22b 15, B23b 2, B23c 4,
  B25 15, B26b 6 (no B22c). `python -m tools.contract_marks`: no B22c line.
- **`tests/contract`** on the review fixes: passed (1 skipped, 3 xfailed).
- **The four changed slow files** (`tests/integration/test_reminders.py`, `test_inbox_notices.py`,
  `test_inbox_api.py`, `test_notifications.py`), `-o faulthandler_timeout=600`, after B21c's go (the run
  handshake; "go" from B21c, which then ran nothing):
  - on `14949bf`: 73 passed, 2 failed, both my new tests' expectations, not the code: in
    `test_no_outbid_on_a_break_or_an_exclusion` c's OUTBID at seq 4 is answered by c's bid at 5 in the same pass
    (B22a's rule: no row), and in `test_drop_starting_goes_to_the_players_at_t15` `make_bidders` users start with
    `sms_reminders` off (0001's default). Fixed in `450fbfb`;
  - on `450fbfb`: **75 passed**, 0 failed; on `0fddf20` (main merged in): **75 passed**, 0 failed. B13a:
    `test_reminders_on_the_db_clock` saw the reminder 46 ms, then 50 ms after it was due (bound 1 s).
- **Snapshots:** `tests/snapshots/b10_reminders_sms.json` (D3's copy) and `b10_reminders_push.json` (no 1-minute
  pushes) regenerated with `DROP_UPDATE_SNAPSHOTS=1` and read (`450fbfb`): the 6 SMS carry D3's copy (en and
  am); the push file keeps the 6 T−15 pushes with the new copy and loses the 6 T−1 pushes. Nothing else changed.
- **`make gate DRY=1`** on `4d7a04b` (the project-lead): 17 changed paths, 35 of 164 slow files, 299 of 2,642 slow
  tests; "perf: no perf path changed". Not run.
- **Perf:** no perf path (notifications, `core/notices`, the inbox job; `app/modules/limits` not edited).

## 4. Reviews
On `fd86e99`; fixed in `4d7a04b`. ledger-money not on the panel (no money path). No reviewer re-read the fix.
- **security-privacy:** 0 BLOCKER, 0 MAJOR, 2 MINOR, 6 NIT.
  - MINOR 1, fixed: a suspended or closed account with an ACTIVE registration got DROP_STARTING and OUTBID (the
    SMS skips it). Now `inbox.nudge_recipients` keeps ACTIVE accounts not on a break or excluded, 500 users per
    read, for both; a suspended player added to criterion 4's test. B22a's result rows (PRIZE_WAITING,
    WINNER_ANNOUNCED, DROP_CANCELLED) are outcomes, not nudges, and stay as B22a built them.
  - MINOR 2, premise fixed, decision left: plan D5 said no break can start while safer play is off; that is
    B20c's, not built here (`POST /me/break` still works, joins and bids still answer `ON_BREAK`). D5 and the test
    helper's docstring corrected. Once B20c lands, an older break would still withhold the nudges from a player
    who can bid: B20c decides (§6, §4 B20c).
  - NIT 3, 4 fixed (OUTBID's and DROP_STARTING's contract text); NIT 5 fixed (DROP_STARTING has no send step,
    written in the README and `inbox.py`); NIT 7 fixed (a break wins over `NO_CHANNEL`); NIT 6 = concurrency NIT 3
    (below); NIT 8 = the renumbering (§5).
- **contract-keeper:** 0 BLOCKER, 1 MAJOR, 3 MINOR, 3 NIT.
  - MAJOR 1, fixed: a player who joins after the T−15 fan-out gets no SMS and no DROP_STARTING; read literally,
    "We'll text you 15 minutes before" would promise a text that never comes. The contract says "to each player
    registered when the drop's reminder goes out"; the CHANGELOG tells the app to show the line only while
    `smsReminders` is on and `startAt` is more than 15 minutes away.
  - MINOR 2 (OUTBID on a break, now in the contract and the frontend notes), MINOR 3 ("between 15 and 10 minutes
    before the start, never later"; write the time from `params.startAt`), MINOR 4 ("Contract requests answered:
    none."), NIT 5 ("No B22c mark is left."), NIT 6 (both switches named), NIT 7 (`test_no_b22_mark_left` covers
    B22c and `startAt`'s description): fixed.
  - At the renumbering: the heading exactly `## 0.13.21 — <date>`, above B21c's 0.13.20; `info.version` 0.13.21;
    nothing else (§5).
- **concurrency-clock:** 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT. Double ticks, rollback together, no lock taken, the
  tick's `now` (early only: the protective side), the cancel race, the send-time recheck and the OUTBID pass's
  progress all hold.
  - MINOR 1, fixed (B10's code, made likelier by B22c's longer transaction): `fan_out_reminders` had no per-drop
    isolation, so a drop failing every tick blocked every later drop until their windows closed. Each drop now
    runs in its own try (logged with its id and error type), as `outbid_pass` and `handle_drop_events` do; new
    test.
  - NIT 2, fixed: `_reminder` checks the window and `expires` on the drop row read in its transaction, then marks
    (a start moved since the scan, B25, is honoured).
  - NIT 3 (= security NIT 6), accepted and left: the break/exclusion set is read in `nudge_recipients` and again in
    `queue`'s generic check; a break committed between them gives DROP_STARTING and no SMS (the protective side).
    `nudge_recipients` is chunked now. §4 B20c row.
  - NIT 4, owed: re-measure `test_reminders_on_the_db_clock` (§3 row). NIT 5, left: `restricted_user_ids`' docstring
    and the limits README (the bid path imports limits; §4 B20c row).

## 5. Gates not run, owed
- **`make gate`** (the owner's word, 27 Nov 2026: `make check` and the changed files only). `make gate DIFF=<B22c
  merge>^1..<B22c merge>`, AC power, `make dev` stopped. It also reaches `tests/concurrency/test_inbox_races.py` and
  `test_claim_concurrency.py`, not run here.
- **B13a re-measure** of `test_reminders_on_the_db_clock` with `DROP_MEASURE_DEADLINES=1` at the next full
  `make verify`.
- **Contract 0.13.21:** set at `0fddf20` after B21c's merge (`info.version` 0.13.21; heading `## 0.13.21 —
  2026-11-29` above 0.13.20). Nothing else changed at the renumbering.
- No perf, load or chaos run is due (no perf path).

## 6. Board changes for the merge
For /pm, from the project-lead's read-only close (29 Nov 2026). This branch changes neither `docs/tasks/README.md`
nor `BACKLOG.md`. Apply on top of main after B21c's merge and close (B21c merges first, 0.13.20). `<B22c merge>` is
the merge commit.

**Merge message:** `Merge task/B22c: one reminder (the T−15 SMS, following smsReminders; no 1-minute push), the
DROP_STARTING inbox row {startAt}, no reminder, alert, DROP_STARTING or OUTBID on a break or an exclusion,
RESULT_LOST by the winning bid's handle; contract 0.13.21 (make gate owed at the owner's word; no perf path, no
migration)`

**BACKLOG §1, append after the B22a row (after B21c's, if its close adds one):**
- [ ] **B22c** — reviews on `fd86e99`: contract-keeper 0 BLOCKER, 1 MAJOR, 3 MINOR, 3 NIT; security-privacy 0, 0,
  2 MINOR, 6 NIT; concurrency-clock 0, 0, 1 MINOR, 4 NIT; ledger-money not on the panel (plan §5: no money path).
  Fix `4d7a04b`: contract MAJOR 1 (a late joiner gets no SMS and no DROP_STARTING, now in the contract and
  CHANGELOG), MINORs 2–4, NITs 5–7; security MINOR 1 (inbox nudges to ACTIVE accounts only), MINOR 2's premise
  (plan D5 corrected), NITs 3, 4, 5, 7; concurrency MINOR 1 (each drop's fan-out isolated), NIT 2 (the window
  checked on the in-transaction row). In behaviour: a suspended or closed account gets no DROP_STARTING or OUTBID.
  No reviewer re-read the fix. `make check` 3,950 and the four changed slow files 75 passed on `0fddf20`; merged
  `<B22c merge>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open. Left: security MINOR 2 and concurrency NIT
  3 = security NIT 6 (§4 B20c), concurrency NIT 4 (§3), NIT 5 (§4 B20c)

**BACKLOG §1, edit:** the B22a row's tail "NITs 9 and 10 (§4 B22c; NIT 10 is pre-existing)" → "NITs 9 and 10 (done
by B22c, `<B22c merge>`)".

**BACKLOG §2, append after B21c's 0.13.20 row (else after the 0.13.19 row):**
- [ ] drop-frontend syncs contract 0.13.21 (B22c, merged `<B22c merge>`, after B21c's 0.13.20). Additive:
  - DROP_STARTING is written: one per player registered at the T−15 fan-out (about 5 s late; after a worker restart
    up to 10 min before, never later), `params {startAt}`. Write the time from it. It follows no switch. None for a
    later joiner, a player on a break or excluded, or a suspended or closed account.
  - One reminder, the SMS at T−15, only with `smsReminders` on. Show "We'll text you 15 minutes before" only while
    it is on and `startAt` is more than 15 min away. No 1-minute reminder (push and the chips: phase 2).
  - No OUTBID, reminder or DROP_STARTING on a break or an exclusion; back from a break, the next OUTBID only.
  - Marks table: the `Notification.type` DROP_STARTING row (B22c) goes; no B22c mark is left. No request answered.
  - Deploy: any order; a 0.13.20 worker writes no DROP_STARTING.
  Told by /pm, <date> — B22c report, CHANGELOG 0.13.21 — before the bell shows DROP_STARTING or the join screen
  promises the SMS (assumed)

**BACKLOG §3, append after the B22a gate row:**
- [ ] B22c (merged `<B22c merge>`): `make gate` owed at the owner's word (`make check` and the changed test files
  only). `make gate DRY=1` on `4d7a04b`: 17 changed paths, 35 of 164 slow files, 299 of 2,642 slow tests (the
  notifications and inbox files, `tests/concurrency/test_inbox_races.py`, `test_claim_concurrency.py`, the contract
  files reaching `notifications.interface`), "perf: no perf path changed" (`app/modules/limits` not edited). Ran
  instead: `make check`, `test_reminders.py`, `test_inbox_notices.py`, `test_inbox_api.py`, `test_notifications.py`
  (report §3). B22c alone: `make gate DIFF=<B22c merge>^1..<B22c merge>`, AC power, `make dev` stopped, never beside
  a perf run — B22c report §3 — before the demo, as B22a's row

**BACKLOG §3, append after the B20a re-measure row:**
- [ ] B22c, B13a: re-measure `tests/integration/test_reminders.py::test_reminders_on_the_db_clock` (moved from the
  1-minute to the 15-minute window; its `timed_in_verify.py` entry keeps B10's 50.6 ms worst, not re-measured):
  `DROP_MEASURE_DEADLINES=1` at the owed full `make verify` (B18's row), then `python -m tools.timing_scan
  --measured` — concurrency-clock NIT 4 — with that verify, before the demo

**BACKLOG §3, edits:**
- The CLAUDE.md wording row: after "(plan §4 conflict 3, TDD v1.2 §0) — before the demo (assumed)" add ". B22c's,
  the owner's: PRD §5.4's reminder rows (15 min push + SMS "opt-in", 1 min push, "Top up now" in the copy) and its
  join line "We'll remind you 15 min and 1 min before" against O21 and D1–D3 as built (one SMS at T−15 following
  `smsReminders`, no 1-minute push, "Open DROP to be ready"; TDD §2.4 updated) — B22c plan §6 C1, C2 — before the
  demo (assumed)".
- The OTP SMS text row: after "(`app/core/otp.py`)" add ", and B22c's 15-minute reminder in Amharic
  (`app/core/notices.py`, plan D3's draft)"; at its end add "or a non-English reminder SMS".

No perf, load or chaos row.

**BACKLOG §4:**
- Delete `### B22c` and both its rows (done by **B22c**, merged `<B22c merge>`: NIT 9 report criterion 8, NIT 10
  criterion 9).
- `### B20c`, append:
  - [ ] Nudges and breaks with safer play off: B22c withholds the T−15 reminder (queued and sent), DROP_STARTING and
    OUTBID from a player on a break or excluded whatever `SAFER_PLAY_ENABLED` says (plan D5). Once B20c stops
    honouring breaks for joins and bids while it is off, an older break still silences them mid-drop for a player
    who can bid. Decide whether nudges keep following breaks while it is off (exclusions apply either way, ADR-021
    §3). If the check changes, read the set once per reminder chunk and pass it to `service.queue` (today
    `inbox.nudge_recipients` and `queue` each read it; a break between them: DROP_STARTING, no SMS) — B22c
    security-privacy MINOR 2 (left), plan D5, C3; concurrency-clock NIT 3 / security NIT 6 (accepted) — B20c's plan
    gate
  - [ ] `restricted_user_ids`' docstring (`app/modules/limits/service.py:323`) and `app/modules/limits/README.md:25`
    say "free-token grant; B10 marketing"; since B22c it also serves the reminders, DROP_STARTING and OUTBID. Reword
    both (B22c left them: limits is imported by the bid path) — B22c concurrency-clock NIT 5 — B20c (it changes
    `app/modules/limits`), or the next task that does
- `### B25`, append:
  - [ ] A drop postponed after its T−15 fan-out (it stays SCHEDULED with a new `startAt`) gets no second reminder and
    no second DROP_STARTING: the fan-out is keyed `notice_fanouts (drop, kind)`, the inbox row `(user, type, ref =
    drop)`. B25's plan decides how the new start gets its reminder (or says why not), with a test — B22c plan §7 —
    B25's plan

**README "## Next up", replace with** (if B21c is still in flight when this is applied, keep its In flight line):

    ## Next up

    Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
    order, add a line under "Owner's notes" and the agent follows it.

    Updated 29 Nov 2026, main `<B22c merge>` (contract 0.13.21, migration head 0019; B21f's is 0020). M1 left: B16b
    (the sender ID). M2: B20c (B26b with V14). M3: B22b, B25 (V14); B23b, B23c.

    - **In flight:** none
    - **Next:** [B21f](B21f/spec.md) — one stored time floor for bids, pauses and resumes; the cancel on it (M, ~1.5–2 h
      + gates; 0020 on `drops`, perf; D1–D2 at the plan gate). The clock bug from B21b's review, next in the order.
    - **Then:** [B20c](B20c/spec.md) — the production guard (perf; with B22c's nudge and limits rows);
      [B22b](B22b/spec.md) — Me, My drops, request 021 (perf); [B23b](B23b/spec.md) — my bid receipts.
    - **Alongside, own session:** none — B21f takes 0020 and the perf slot; B20c and B22b are perf tasks that may add
      a migration (assumed: the TEST_CREDIT guard; `smsReminders` on for older accounts).
    - **Your asks:** one quiet slot: `make gate DIFF=c6e974d..6cd6c49`, `make perf AB=788b43c`, B21c's A/B if still owed,
      B22c's gate; the PRD's wording (B22a's notice table, B22c's §5.4 reminders); join burst; KYC; `.env`.
    - **Owed before launch:** §3 — demo: B21d/B20b/B21g/B22a/B22c's gate, B20b + B21g's perf, rule 11's and the PRD's
      wording, the B21a/B20a/B22c margins, B27/B27b's `make dev`; staging: deploys, 0017; pilot: B18's A/B, B21a's
      knee, KYC; launch: B12.
    - **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.21 (0.13.18 first; 0.13.15, 0.13.17 with V5; 0.13.19 the
      bell; 0.13.21 DROP_STARTING); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.

**Drift for /pm:**
- README's Next up names B22c as Next, B21c as in flight, and "B22c's gate: the 1-minute push" as an ask (answered
  by D1). The replacement above fixes all three.
- B22a's §1 row points NITs 9 and 10 to §4 B22c; the edit above fixes it.
- B21f spec criterion 3 reads "0019, or the next free number". 0019 is B22a's, so B21f's migration is 0020. That is
  for B21f's plan; the spec isn't edited here.
- `make board` run in this worktree says "drop-frontend not found". Read contract requests from main's checkout,
  or set `DROP_FRONTEND_DIR`.

**NEXT:** B21f — one stored time floor (bids, pauses, resumes) and the cancel on it · M (~1.5–2 h + gates; 0020 on
`drops`, a perf A/B) · why: first in Next up's Then ("after B21c"), a clock bug from B21b's review · start: /task B21f
**THEN:** 1. B20c — the guard before real money; it takes B22c's two rows. 2. B22b — Me, My drops, drop-frontend's
request 021.

## 7. Follow-ups
1. B20c: whether nudges keep following a break while safer play is off, once B20c stops breaks gating play (§6
   §4 B20c).
2. B25: a drop postponed after its T−15 fan-out gets no second reminder or DROP_STARTING (§6 §4 B25).
3. The PRD's §5.4 reminder rows and join line against O21 and D1–D3 (the owner's doc; §6 §3 edit).
4. drop-frontend's 0.13.21 sync (§6 §2).
