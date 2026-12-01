# B25 plan — the two-admin postpone (part 1 of B25)

**auto-approved** (`/task B25 auto`, started by /pm in chain mode, 1 Dec 2026). The D-answers in §2 are the
recommended ones, taken under **the owner's standing approval (27 Nov 2026)**: "Yeah lets accept there
recommendations". The owner's own decisions (§3: the policy question, the money note, the SMS copy) are asked at
this gate and recorded word for word.

Branch `task/B25` from `main` `0ff8aea` (contract 0.13.31, migration head 0022). Contract **0.13.32** (patch, not
breaking). Migration **0023**. No golden file, no `ErrorCode`, no flag.

**Gates** (the spec says `make verify`; CLAUDE.md B13b says `make gate`, BACKLOG No task yet row: §4 conflict 5):
at the owner's word (30 Nov 2026) this task runs `make check`, its new and changed test files and the migration
tests; `make gate` and `make perf AB=main` are **owed** (perf is required: 0023 alters `drops`, a bid-transaction
table; `app/modules/lifecycle` and `app/modules/live/messages.py` change). Reviews: concurrency-clock,
ledger-money, security-privacy, contract-keeper.

## 1. What it does
`POST /admin/drops/{dropId}/postpone {startAt, reason, approvalId?}` + Idempotency-Key, roles ADMIN and OPS,
**two different admins** (ADR-013's amendment):

- **Request** (no `approvalId`): `lock_key_nowait` → replay → an unlocked peek with the DB clock: the drop is
  SCHEDULED (else 409), its start hasn't come (`now < start_at`, else 409 "the start time has passed"), the new
  start is later than the current one and meets admin create's schedule rules (else 422) → a PENDING
  `admin_approvals` row, `kind DROP_POSTPONE`, `start_at` = the requested start → 202 `AdminApproval` (`action
  postpone`, `startAt`) → stored → audit `approval.requested` (`command postpone`, `startAt`) last.
- **Approve** (with `approvalId`, under `LIFECYCLE_LOCK_TIMEOUT_MS`): `lock_key_nowait` → replay → `drops FOR
  UPDATE` → the approval `FOR UPDATE` → `now` (raw DB clock, after both locks) → `check_approval` → the body's
  `startAt` equals the request's (else 422) → (D29, if the owner says so) → the state and start rules again at
  `now` → PENDING → APPROVED, the other postpone requests SUPERSEDED → `drops.start_at` = the new start,
  `postponed_from_start_at = coalesce(postponed_from_start_at, start_at)`, `funding_checked_at = coalesce(…, now)`
  (§3 Q3) → outbox `postponed` on the drop's topic → the registrants' DROP_POSTPONED inbox rows and SMS rows → 200
  `AdminDropRow` → stored → audit `drop.rescheduled` last (the approving admin; requester, approval, both reasons,
  `previousStartAt`, `startAt`, `postponedFromStartAt`, `registrations`).
- **No money moves**: no ledger row, no wallet, registrations stay ACTIVE, `bids_used`/`spent_santim` untouched;
  no flag gates it.
- **The drop stays SCHEDULED**; joins stay open (`core.schedule.join_open` unchanged: SCHEDULED from
  `registration_opens_at`; the old POSTPONED still answers JOIN_CLOSED). The engine needs no change: an armed timer
  for the old start finds the start not due under the lock and re-arms at `next_due` = the new start. The
  genesis hash is computed at the start from the stored `start_at` (`lifecycle._genesis`), so it is the start
  the drop actually starts at.
- **The new start's reminder**: `notice_fanouts` keyed per start (0023), so a drop postponed after its T−15
  fan-out gets one again 15 minutes before the new start, with its own SMS and DROP_STARTING rows (D4).

## 2. Decisions (recommended answers, the owner's standing approval)
| # | Question | Answer |
|---|---|---|
| D1 | The split | **B25 (this)**: the postpone, 0023 (`admin_approvals`, `drops`, `notice_fanouts`), contract 0.13.32, WS `postponed`, `postponedFromStartAt` in `DropSummary`/`AdminDropRow`/`MyDropRow`, DROP_POSTPONED (inbox + SMS) and the new start's reminder (the project-lead's B25b, kept in: one migration, ~45 min). **B25a** (spec written): the engine's T−30 gate and its refunds removed (engine, perf, money path). **B25c** (spec written): admin create refuses `minRegistrations`, with V14, after B25a; B26c's plan may fold it (same file, same lockstep patch). |
| D2 | Where the notices are written | **In the approval's transaction** (B22f's precedent for CLAIM_UPDATE/DEMO_CREDIT; cancel books every refund under the same drop lock): once per approval by construction, no fan-out mark, no outbox event for the worker. The drop row is held while the rows go in, in `INSERT_CHUNK`/`FANOUT_CHUNK` (500) inserts; only joins wait on a SCHEDULED drop (their `FOR SHARE`), and a postpone is rare. **No `drop.postponed` on the `drops` topic**: the worker treats that event as the gate's refund notice and marks `(drop, POSTPONED)` (risk 1). |
| D3 | The refs | DROP_POSTPONED inbox row and the postpone SMS: **the approval id** (one per postpone: `UNIQUE (user, type, ref)` / `(user, kind, channel, ref)` would drop a second postpone's rows if it were the drop). The reminder: **the drop** while it was never moved (unchanged), else `uuid5(REMINDER_NS, "<drop>:<start ms>")` (the claims' `_ROUND_NS` precedent): deterministic, so a retried fan-out is idempotent. |
| D4 | The reminder per start | `notice_fanouts.start_at` (reminder kinds only, a CHECK), backfilled from `drops.start_at` (no drop was ever moved before 0023), and the PK `(drop_id, kind)` replaced by `UNIQUE NULLS NOT DISTINCT (drop_id, kind, start_at)` (PostgreSQL 16). |
| D5 | The approval kind | `DROP_POSTPONE`, command `postpone` (`KIND_OF_COMMAND`). |
| D6 | The audit action | `drop.rescheduled` (ADMIN), not the gate's `drop.postponed` (ENGINE, a refunding end) until B25a. |
| D7 | `postponedFromStartAt` | **Required** on `DropSummary` (so `DropDetail`) and `AdminDropRow`, always sent, null unless moved (B23b's precedent: a built field becomes required; additive). `MyDropRow` already requires it. |
| D8 | WS `postponed` fields | `startAt` and `postponedFromStartAt` **optional**: present when an admin moved the start, absent on the gate's `postponed` until B25a. |
| D9 | A sub-millisecond `startAt` | Truncated to the millisecond, as admin create (`from_ms(to_ms(…))`), on the request and the approval alike, then compared. |
| D10 | A DB guard on `drops.start_at` moves | **No trigger on `start_at`**: ten test files and the load scenario move a SCHEDULED drop's `start_at` back in SQL to make it due. Instead: `admin_approvals.start_at` joins 0005's unchanged columns (the approver's start is bound in the database), `CHECK (postponed_from_start_at < start_at)`, and `postponed_from_start_at` set once then frozen (a `BEFORE UPDATE OF` trigger, as 0015's `drops_code_frozen`, not on the bid path). |
| D11 | The clock | The raw DB clock after both locks, **not `bid_now`** (a SCHEDULED drop has no floor; `bid_now` would hide `now < start_at`). |
| D12 | The schedule rules | Admin create's (`validate_schedule`): `START_NOT_IN_FUTURE`, `START_TOO_SOON` (30 min), the registration rules (always hold when the start only moves later), plus `START_NOT_LATER` (`guardrail.start_not_later`); no cap (the owner, §3.1 Q1). Pure, in `core.schedule.validate_postpone`. Whether the 30 minutes stay is B25a's call. |
| D13 | The postpone SMS | Notice kind `POSTPONED` (0011's CHECK has it), params `{product, refundSantim: 0, startAt}`: `startAt` selects the new copy (§3 Q4); the gate's rows keep theirs. Channels by the user's settings (`core.notices.channels`, a 0 refund: `reminders_enabled` push, `sms_reminders` SMS), not a nudge (a break doesn't stop it). Expires at the new start, at most 2 days on. |
| D14 | `test_gateway_live.py::test_snapshot_by_status[POSTPONED]` (No task yet row) | Left for B25a (B25 doesn't edit that file; the gate goes there). |

## 3. The owner's decisions (asked at this gate; answers word for word in §3.1)
- **Q1, the policy (B18 security-privacy, ADR-013's amendment, B17a D3):** postpone has no cap on how often or
  how far ahead and entries are never refunded; with neither, two admins can postpone a drop again and again while
  its entry fees stay held. **Recommended:** a cap on how far: the new start at most **30 days after the drop's
  first start** (`postponedFromStartAt`, or the start if never moved), any number of postpones inside it (a 422
  `guardrail.start_too_far`); beyond that, cancel (which refunds everything). No refund window (a new money path,
  its own task).
- **Q2, D29's creator rule:** **Recommended: no** (any second admin may approve). PRD §8 names cancel only; the
  two-admin rule and the cap already bound a postpone.
- **Q3, money (no ETB moves; the bridge until B25a):** **Recommended:** a drop an admin postponed skips the T−30
  funding gate at its new start (`funding_checked_at` set by the postpone), so "nothing is refunded" holds from
  0.13.32; every other drop keeps the gate and its refunds until B25a removes them (B25a is the money-path change:
  the gate's refunds go).
- **Q4, the postpone SMS (O28: the owner approves the money lines):** **Recommended draft** — en: "{product} drop
  moved to {when} (Addis time). Your entry carries over to the new time; it isn't refunded." am (a draft for the
  M6 copy review, as every SMS line): "{product} DROP ወደ {when} (በአዲስ አበባ ሰዓት) ተዛውሯል። የመግቢያ ክፍያዎ ለአዲሱ ሰዓት
  ይቆያል፤ ተመላሽ አይደረግም።"
- Confirmed, not re-asked: WS `postponed` no longer ending the drop was declared breaking in 0.13.0.

### 3.1 Answers (word for word)
The owner, in this session, 1 Dec 2026 (the question card's answers as given):
- Q1 "B25 policy: admin postpone has no limit, so two admins could keep moving a drop while players' entry fees
  stay held. Cap it?" → **"No cap"**. So: no cap on how often or how far, no refund window (contract 0.13.0 as
  it reads); ADR-013's amendment and ADR-020 record the owner's answer. Not the recommendation: the 30-day cap and
  `guardrail.start_too_far` are not built.
- Q2 "Should cancel's creator rule (D29) apply to postpone, so the admin who created a drop can request but not
  approve its postpone?" → **"No, any 2nd admin (Recommended)"**.
- Q3 "Money: no ETB moves in a postpone. Until B25a removes the T−30 funding gate for every drop, should a drop an
  admin postponed skip that gate (so it can't be refunded at its new start)?" → **"Postponed drops skip it
  (Recommended)"**.
- Q4 "Approve the postpone SMS (a money line, O28)? en: "{product} drop moved to {when} (Addis time). Your entry
  carries over to the new time; it isn't refunded." The Amharic draft goes to the M6 copy review." → **"Approve
  the draft (Recommended)"**.

## 4. Doc conflicts (listed, not picked silently)
1. `docs/tdd.md` §0 row 1 ("non-refundable unless the drop is cancelled or postponed") and §3.2 (the gate →
   POSTPONED, refunds, "join again"; `:510` "no money has moved" disagrees with `:184`) vs O6, ADR-020 and
   ADR-013's amendment (postpone stays SCHEDULED, nothing refunded). **Recommendation:** ADR-020 wins (the owner's
   O6, 25 Nov 2026; it says it replaces those sections until B25/B26 amend them). This task adds ADR-013's and
   ADR-020's "As built (B25)" notes; the TDD v1.4 rows and ADR-003's amendment go to B25a, with the gate.
2. PRD §9's funding gate vs O6: B25a.
3. Joins after a postpone: the contract ("also once it is live, until 0:00") vs the joint plan §A ("until its new
   start"). Not a conflict in effect: the joint plan predates ADR-019's live join (B20a), which applies to every
   drop; the contract is current.
4. "The schedule rules of admin create apply" includes the 30-minute rules, which `:2536`/`:4182` drop with the
   gate: they hold for B25; B25a decides.
5. The spec's Gates line (`make verify`) vs CLAUDE.md B13b (`make gate`): `make gate`, owed (above).
6. Code docs saying a postponed drop "is a new drop" (`core/lifecycle.py:6`, `drops/README.md:54`) and the SMS
   copy "Join again for the new time" (`core/notices.py:162`, `:182`): the docs this task touches are updated; the
   gate's copy stays until B25a (it is still true of the gate's postpone).

## 5. Acceptance criteria → tests
| Criterion | Test(s) |
|---|---|
| Pure rules: later than the current start, the schedule rules, the 30-min boundary, no cap (far starts pass) | `tests/unit/core/test_schedule.py::test_validate_postpone_*` |
| Request → 202 PENDING `AdminApproval` with `action postpone`, `startAt`; nothing changes; listed in `pendingApprovals` with `startAt` | `tests/integration/test_admin_postpone_api.py::test_request_then_approve_moves_the_start` |
| Approve → 200, SCHEDULED, new `startAt`, `postponedFromStartAt`; a second postpone keeps the first start | `…::test_request_then_approve_moves_the_start`, `…::test_second_postpone_keeps_the_first_start` |
| Own request → 409 NEEDS_APPROVAL; another `startAt` → 422; expired/used/superseded → 409; one pending per admin | `…::test_approval_rules` |
| Not SCHEDULED / start passed → 409; earlier or too-soon start → 422 (request and approval); a start a year on passes (no cap); reason with personal data → 422; role → 403; unknown drop → 404 | `…::test_refusals` |
| Idempotent replay of the 202 and the 200 | `…::test_replay_returns_the_stored_answer` |
| No money moves: ledger, wallets, registrations unchanged | `…::test_no_money_moves` |
| DROP_POSTPONED inbox rows `{startAt, previousStartAt}` to every ACTIVE registrant; SMS by settings with the new copy; a second postpone gets its own | `…::test_registrants_are_told` |
| WS `postponed` on the drop's topic with `startAt`, `postponedFromStartAt`; no `drop.postponed` event; audit rows | `…::test_outbox_and_audit` |
| Joins stay open after the postpone; the old POSTPONED answers JOIN_CLOSED | `…::test_joins_stay_open` |
| The engine re-arms at the new start; the gate skips a postponed drop (Q3); the genesis uses the stored start | `…::test_engine_after_postpone` |
| `postponedFromStartAt` on `DropSummary`/`DropDetail`, `AdminDropRow`, `MyDropRow` | `…::test_views_carry_the_first_start` |
| The new start's reminder: one more fan-out, its own SMS and DROP_STARTING rows, no duplicate on a re-run | `tests/integration/test_reminders.py::test_postponed_drop_gets_a_reminder_for_its_new_start` |
| 0023: kind CHECK, `start_at` bound by the guard, the drops CHECK and freeze, the fan-out key, backfill, down/up | `tests/integration/test_b25_migration.py`, `tests/integration/test_migrations.py` |
| `lock_key_nowait` first on the request and the approval (KeyBusy 503) | `tests/concurrency/test_key_in_progress.py` cases `admin-postpone-request`, `admin-postpone-approve` |
| The SMS copy and channels | `tests/unit/core/test_notices.py::test_postpone_copy_*` |
| The WS fields pass the gateway's allowlist and the schema | `tests/unit/live/…` (messages), `tests/contract/test_b08_ws_messages_match_schema.py` |
| Contract marks and responses | `tests/contract/test_b17_v2_contract.py` (C13, C15, C16, C18, C26), the admin responses check, `make openapi` |

## 6. Files
- **Contract:** `contracts/openapi.yaml`, `contracts/ws-events.schema.json`, `contracts/CHANGELOG.md` (0.13.32).
- **Migration:** `migrations/versions/0023_admin_postpone.py`.
- **Code:** `app/core/schedule.py`, `app/core/notices.py`; `app/modules/approvals/{repo,service,interface}.py`;
  `app/modules/drops/{repo,service,interface,schemas}.py`; `app/modules/lifecycle/{service,interface}.py`;
  `app/modules/admin/{router,schemas}.py`; `app/modules/notifications/{service,inbox,repo,interface}.py`;
  `app/modules/users/my_drops.py`; `app/modules/live/messages.py`; module READMEs.
- **Docs:** ADR-013 and ADR-020 "As built (B25)"; `docs/tasks/B25a/spec.md`, `docs/tasks/B25c/spec.md`.
- **Tests:** above.

## 7. Backlog rows taken (BACKLOG §4 "### B25")
1543 (the two-admin flow), 1545 (0023), 1548 (the approver's reason, the re-check, the requested start only),
1551 (`pendingApprovals`' description), 1560 (stays SCHEDULED, joins open), 1562 (the inbox row), 1571 (the new
start's reminder), 1575 (`lock_key_nowait`, two key cases); 1556 (the owner's call, §3). Left: 1554 (B25c/B26c),
B12c 1684 (B25a or B12c), 1929–1934 (phase 2), 1885–1893 (B25a).

## 8. Risks
- The fan-out holds the drop row (D2): measured nowhere yet; B12's load scenarios don't postpone. A follow-up row
  if a launch drop's registrant count makes it long.
- Until B25a, WS `postponed` has two meanings (D8) and an unmoved drop is still gated: the CHANGELOG says so.
- ACCESS EXCLUSIVE on `drops` and `notice_fanouts` during 0023: between drops (`_BETWEEN_DROPS`, `lock_timeout`).
- Deploy order: migrate, then the code (the new code reads `postponed_from_start_at`).
