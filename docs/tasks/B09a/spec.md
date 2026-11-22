# B09a — Refund safety: never reverse what telebirr paid

> **Superseded by [B09g](../B09g/spec.md) (22 Nov 2026): DROP makes no refunds at telebirr, so there is nothing to
> reverse. Don't run this task.** Its criterion 6 and the downgrade of criterion 7 moved to B09g.

**Depends on:** B09
**Blocks:** `TOPUP_ENABLED`
**Read first:** CLAUDE.md, TDD §2.3 and §4, ADR-007, ADR-015, `docs/tasks/B09/review-2.md`, `app/modules/topups/README.md`

## Goal
B09 criterion 5 made true. A refund telebirr has paid is never also credited back, and a refund that certainly
failed always is.

## The bug
R1 says "no signed word of success has ever arrived from any source". The code only counts a success that was
parsed completely and then applied under the wallet lock (`refunds.py`: `success_seen`, `_reverse`; `notify.py`).
Reproduced at f1f63be: 5,000 refunded at telebirr and 5,000 back in the balance, invariants clean.

## Decision for the user: R11
A final FAILED notify can land while the first refund call is still out. Today we reverse at once, and if that call
then answers success the user is paid twice (with an alert).
- **A (recommended):** hold such a notify until the call has answered or its lease has ended (about a minute at
  most), then decide. This narrows R1.
- **B:** keep R1 and rely on the alert.

## Scope
- **Durable success (M2-H1, M2-H2, S2-2):** a signed success is recorded in the transaction that stores its
  evidence, before any wallet or refund lock, from a notify, a sync answer and each settlement row, whatever else
  is malformed, as long as the refund id and the success are readable. The outcome rule, `_reverse`, the DB guards
  and the invariants read it. A sweep applies successes that weren't applied, whatever the refund's status.
- **Stored answers (M2-M1, M2-M2):** a stored answer is always due to be applied (applying is not sending), and
  is applied before any newer message. `waiting_since` and a paid report don't strand it.
- **Never silent (S2-8, M2-L2):** a later success alerts even if an earlier case exists for that refund. A second
  success with another refund number opens `REFUND_CONFLICT`.
- **Settlement (M2-L5):** the signed report is stored first, then parsed per row. A bad row gets a case and
  doesn't discard the day.
- **Guards (M2-L3):** SENT → FAILED needs stored evidence saying FAILED, a final code and no success on record.
  `topup_orders.refunds_blocked_at` can't be cleared by the app until B09f.
- **Downgrade (M2-M3):** a new migration whose downgrade refuses while payment rows exist, so 0007 and 0006 can't
  lose "reported paid", returns in flight, second settlement movements or evidence.
- R11 as decided.

## Acceptance criteria
1. A success is stored while the wallet is busy, then a final FAILED arrives → no reversal, for a notify, a sync
   answer, a settlement row and a reversal that was waiting for room.
2. A signed success with no `notifyTime`, a bad amount or an over-long refund number blocks a later reversal.
3. A stored final answer is applied after a crash or a busy wallet, also when a "processing" notify or a
   settlement report got there first.
4. A stored window or unknown refusal followed by `NOT_PAID` → REVIEW, never reversed. A stored success is never
   overwritten.
5. A later success always alerts. A second refund number opens a case.
6. One bad settlement row keeps the report and the other rows.
7. The DB refuses FAILED without its evidence, and clearing a refund block. The downgrade refuses with data.
8. B09 criterion 5 still holds for a certain failure, and a conservation property test with contradictory and
   lost-apply messages finds no paid-and-reversed refund.
9. R11 behaves as decided.

## How this task runs (agreed 22 Nov 2026, after B09's two review rounds)
- **Decision first:** R11 is asked in this task's plan, alone, before any code that depends on it.
- **Failing test first**, starting from `docs/tasks/B09/probes/money.py.txt` and `test_n2_*` in `security.py.txt` there. It must fail on the behaviour, not on a missing name.
- **One reviewer, one pass:** `ledger-money`, on this task's diff. Anything new it finds becomes a listed task, not
  another round. If it shows that a criterion below isn't met, that is reported to the user.
- **Time limit: 2 h.** At the limit, stop and report, done or not.
- Small commits that each pass. Migrations 0006 and 0007 are never edited: new schema takes the next free number.
  B09's six fixes share files, so they run one at a time.
