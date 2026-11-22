# B09e — Contract 0.7.0 made true, and payment sheets

> **Reduced by [B09g](../B09g/spec.md) (22 Nov 2026, contract 0.8.0):** C2-2 (open top-ups reserve room now), C2-3's
> refusals, C2-5, C2-6 and C2-10 are gone with returns. The rest stands, now on contract 0.8.0.

> **Ran 22 Nov 2026, partly met:** criteria 1 and 2 are met. The review found 3 and 4 not met, so the notes stay
> (5). See [the report](report.md). The rest is listed in [B09h](../B09h/spec.md).

**Depends on:** B09 (can run first if the frontend needs the wallet contract)
**Blocks:** syncing contract 0.7.0 to drop-frontend, and `TOPUP_ENABLED`
**Read first:** CLAUDE.md, `contracts/openapi.yaml`, `contracts/CHANGELOG.md`, ADR-009, ADR-015, `docs/tasks/B09/review-2.md`

## Goal
A contract the frontend can build from without being misled, a test that notices schema drift, and a decided rule
for stored payment sheets.

## Decision for the user: R9
**Decided A (the user, 22 Nov 2026), with the edit to CLAUDE.md rule 5.**

A replayed 201 hands out its stored sheet again with the flag OFF, on a break, when excluded, or 30 days later
(rule 5 against rule 9 and R5-A; B09 plan D31).
- **A (recommended):** the replay keeps its status and order, but `telebirrPayload` is null unless the sheet is
  payable and allowed now. This is a one-line exception to CLAUDE.md rule 5, for that field only, and needs the
  user's approval of that edit.
- **B:** keep the word-for-word replay and only correct the wording.

## Scope
- **Stored sheets (S2-7, M2-L1, C2-1):** as R9 decides, in code, contract and changelog.
- **Late payments (M2-L7, S2-7):** a case when a payment's time is after `payableUntil`. The credit stays (R5).
- **Frontend guidance:**
  - C2-2: open orders don't reserve room, so reopen the pending order's sheet instead of creating another.
  - C2-3: a refused top-up can leave `refundableSantim` 0 ("contact support"), and FAILED can be partly paid.
    Mark every item the frontend must handle **Frontend**. Key binding and the dropped "within 24 h" go under
    Breaking.
  - C2-10: returns and reversals send no live event either.
  - C2-11: compare `payableUntil` on server time. An A4b top-up is also at most `topupRoomSantim`.
- **False or narrow sentences:**
  - C2-5: what fills the cap (per part, also a FAILED part whose reversal waits).
  - C2-6: under 100 it is 422, not `INSUFFICIENT_FUNDS`.
  - C2-7: "never limited", "3 copies" and "another amount is flagged" for webhooks.
  - C2-8: the bid 503's causes.
  - C2-9: the bound key doesn't apply to bids.
  - C2-12: what an admin can do after 409 `BALANCE_CAP`.
- **Schema drift (C2-4):** compare generated schemas with the contract (required, types, nullability, enums,
  bounds, parameters, security, `Retry-After`) and validate a full ledger page. A draft that works is in
  `docs/tasks/B09/probes/contract_schema.py.txt`.
- Remove the "not ready for frontend sync" notes from openapi.yaml and the changelog, and bump as the rules say.

## Acceptance criteria
1. R9 behaves as decided for flag OFF, break, exclusion, final phase, cap and expiry, and the contract says so.
2. A payment after `payableUntil` opens one case and is still credited.
3. Every C2 item above is corrected. A `contract-keeper` pass finds no false sentence about the wallet,
   webhooks or the bid 503.
4. The schema test fails for each of: a field no longer required, a loosened type, nullability or enum, a changed
   bound, a removed parameter, changed security, an undeclared `Retry-After`.
5. The golden CSVs are unchanged and the sync notes are gone.

## How this task runs (agreed 22 Nov 2026, after B09's two review rounds)
- **Decision first:** R9 is asked in this task's plan, alone, before any code that depends on it.
- **Failing test first**, starting from `docs/tasks/B09/probes/contract_schema.py.txt`. It must fail on the behaviour, not on a missing name.
- **One reviewer, one pass:** `contract-keeper`, on this task's diff. Anything new it finds becomes a listed task, not
  another round. If it shows that a criterion below isn't met, that is reported to the user.
- **Time limit: 1 h.** At the limit, stop and report, done or not.
- Small commits that each pass. Migrations 0006 and 0007 are never edited: new schema takes the next free number.
  B09's six fixes share files, so they run one at a time.
