# B20b — The entry-fee tick: acknowledged once per account

**Status:** split from B20 at its plan gate (28 Nov 2026, the owner's standing approval); after B20a. Proposed;
its plan gate is to come.
**Depends on:** B20a
**Read first:** `docs/tasks/B20/spec.md`, `docs/tasks/B20a/report.md`, ADR-003 (its amendment for the tick: joint
plan §7), ADR-019 §2, `contracts/openapi.yaml` (every `x-task: B20b` mark and B20b `x-pending`), `app/modules/users`,
`app/modules/registrations`

## Goal
Before an account's first paid entry, the user acknowledges once that entry fees aren't refundable, and the
server stores and enforces it.

## Scope
- **Migration 0017** (or the next free number: 0017 goes to whichever of B23d and B20b merges first, BACKLOG §4
  B23d): `users.entry_fee_ack_at timestamptz NULL`, set once (a guard: it never goes back to NULL and never
  changes once set).
- `POST /drops/{dropId}/registrations` takes the optional body `{acknowledgeNonRefundable: true}` (the contract's
  `requestBody`, today `x-task: B20b`); the request hash covers it (a key reused with and without the body is the
  same request or not: the plan decides, and says so in the contract).
- 409 `ENTRY_FEE_ACK_REQUIRED` until the account acknowledged once, in the check order after EXCLUDED / ON_BREAK
  and before INSUFFICIENT_FUNDS (ADR-019 §2). A free-entry drop's join: the plan decides whether the tick is asked
  (the contract says "an account acknowledges that once").
- `Me.entryFeeAcknowledged`.
- ADR-003's amendment; PRD §4.4's tick line (the owner's).

## Gates
`make gate` (perf if the change reaches the bid path's perf tests: the join's added read); ledger-money and
contract-keeper reviews; security-privacy if the body is logged anywhere.
