# B09g — No returns to telebirr

**Depends on:** B09
**Supersedes:** B09a, TDD v1.2 §2.3, ADR-007, B09's scope and criteria 4 and 5
**Blocks:** `TOPUP_ENABLED`, frontend sync of the wallet contract
**Read first:** CLAUDE.md, TDD §2.2–2.3, ADR-009, ADR-015, ADR-016

## Goal
DROP never sends money to telebirr. Money comes in by top-up and is spent on drops.

## Decided (the user, 22 Nov 2026)
- **G1 Remove it completely:** returns leave the PRD, TDD, API, code and worker, with a new migration.
- **G2 A payment over the ETB 1,000 limit is held** as "paid, waiting" and credited automatically once the
  balance has room. Open top-ups reserve room, so this is rare.
- **G3 Exceptions are finance's, by hand:** no button and no automatic payout. Finance pays outside DROP and two
  admins record the debit. Specified in B09f, not built here.

Refunds of cancelled and postponed drops, and of disputes, still go into the DROP balance.

## Scope
- Remove the two returns routes, the refund webhook, the refund worker, the port's refund call, return
  allocation and its golden file, and the two RETURN ledger types.
- Hold, then credit (G2). Reserve room for open top-ups. Show the waiting amount in the wallet.
- The database refuses what is removed. Nothing is dropped or rewritten: old migrations stay untouched.
- From B09a, what still applies: a bad settlement row doesn't discard the day, and a downgrade can't lose
  payment data.
- A refund in telebirr's settlement report is always a finance case: DROP makes none.

## Acceptance criteria
1. No return or refund route exists. The wallet and the ledger have no return field or type.
2. No code path can ask telebirr to pay out, also for a payment over the limit.
3. The database refuses a return entry, a write to the retired tables, a refunded amount and a payout outcome.
4. A payment over the limit is PAID and waiting: no credit, shown to the user, one finance case.
5. A waiting payment is credited exactly once when there is room, also with the flag OFF, on a break or excluded,
   and never above the limit. Waiting doesn't hold the wallet's lock.
6. Open top-ups reserve room, also under concurrent creates. A retry doesn't count its own order, and the room
   comes back when the order closes or is too old to be paid.
7. Any refund telebirr reports (a settlement row, also one we can't fully read, or a signed notify) opens a case,
   and a payment it names that isn't credited yet is never credited afterwards, also under races. A bad row keeps
   the report and the other rows. (Tightened after the money review.)
8. The migration refuses to run over existing return data, and its downgrade refuses to lose payment data.
9. PRD, TDD, ADRs, contract, backlog and golden files say the same.
