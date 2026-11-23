# B09h — What B09e's review left: contract wording and the schema test

**Status:** listed from B09e's one `contract-keeper` pass (22 Nov 2026, at d6da346). Approved with the plan's D1–D4 = A. **Done 23 Nov 2026, all criteria met** ([report](report.md)). Not merged.
**Depends on:** B09e
**Blocks:** syncing the contract to drop-frontend, and `TOPUP_ENABLED` (as B09e did)
**Read first:** CLAUDE.md, `docs/tasks/B09e/report.md`, `contracts/openapi.yaml`, `contracts/CHANGELOG.md`

## Goal
B09e's criteria 3, 4 and 5 met: no false sentence, a schema test without the holes below, and the sync notes gone.
No behaviour changes: the server is right in every case below, and the text or the test is wrong.

## Findings
"Reproduced" means the implementing session reran it at d6da346 after the review.

| Id | Where | Wrong now | True | Checked |
|---|---|---|---|---|
| K1 | openapi, `POST /wallet/topups`, Crediting | asked until about 24 h old, then only after a settlement check | also after an old, future-dated or undated notify at any age, and after a failed query until telebirr answers | reproduced (notify); read (failed query) |
| K1, added | the same sentence | asked until about 24 h old | asking **stops early** after a payment that can't be applied (another amount, a used trade number): the review's proposed wording misses this | reproduced (amount) |
| K2 | openapi `payableUntil`; changelog 0.9.0 | a late payment is flagged | only if the message that made it PAID has a time: `paidAt`, or a fresh notify's `notifyTime` | reproduced |
| K3 | changelog 0.9.0, webhook item | an old notify's amount isn't judged | it is, if the order is already PAID | reproduced |
| K4 | openapi, `POST /wallet/topups`, Cap | 20 minutes is "5 minutes longer than it can be paid" | 5 minutes after `payableUntil`: it may still be paid (Q2b) | reproduced |
| K5 | openapi `TopupOrder.status`; changelog 0.7.0 | a payment that can't be applied keeps its status until finance settles it | a later valid notify or answer can still make it PAID | reproduced |
| K6 | changelog 0.7.0 | `dropId` null, the top-up 409s and 502/503 have no **Frontend** mark | the frontend must handle each | read |
| K7 | `tests/contract/test_b09e_schema.py` | seven wrong edits pass | see below | reproduced, all seven |

### K7: edits the schema test must also catch
1. `Problem.code` no longer required.
2. `Problem.status` loosened.
3. The webhook's request body changed (for example, closed to extra fields).
4. `RetryAfter` given a maximum (a top-up's wait can be hours).
5. A `maxProperties` or `minProperties` bound.
6. A composition keyword (`oneOf`, `allOf`, `not`) on a field. `Problem.errors.loc` has a legitimate `oneOf`.
7. A request body added to a GET.

### Imprecise, not counted by the review (read)
- Admin cancel: "no route or tool makes room" should say no **admin** route or tool. The user's own join or bid does.
- Changelog 0.7.0: "not at all over the limit" means the rate limit. An oversized body is stored in part.
- Changelog 0.7.0: "all its causes: 0.9.0", where openapi says "the causes include".
- The key is bound once an order is recorded: a 429 from the order limits passes the checks and binds nothing.
- A used trade number is flagged only when the message would make the order PAID.

## Acceptance criteria
1. K1–K6 and the five imprecise sentences are corrected in openapi.yaml and the changelog.
2. Each of K7's seven edits is a case of `test_drift_is_caught`, failing before the fix.
3. The three "don't sync" notes in the changelog and the one in openapi.yaml are gone, and a test says so
   (`test_no_sync_note`).
4. The golden CSVs are unchanged. `make verify` is green.

## How this task runs
- Wording and tests only. A change under `app/` means stop and ask (asked: the five version strings, plan D1-A).
- Whether it needs another reviewer pass is the user's call: B09e allowed one, and it is used (asked: one pass,
  plan D4-A).
