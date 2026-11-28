# B22c report — the T−15 reminder, DROP_STARTING, no nudge on a break or an exclusion

Branch `task/B22c` from main `6faea24` (contract 0.13.19 → **0.13.21** after B21c's 0.13.20; migration head 0019,
unchanged), in its own worktree alongside B21c part 1. Plan: `docs/tasks/B22c/plan.md` (auto-approved; **D1–D3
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
- **Contract 0.13.21** (0.13.x (B22c) until B21c's 0.13.20 is on main): `Notification.type` loses its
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
