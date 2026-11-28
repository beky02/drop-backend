# B23d — The claim's typed recipient name

**Status:** split from B23 by the project-lead (27 Nov 2026, the owner's standing approval); done, merged into main 4a08492 (28 Nov 2026).
**Depends on:** B23a
**Read first:** `docs/tasks/B23/spec.md`, `docs/v2-joint-plan.md` §3.2 O16, Appendix A7, `contracts/openapi.yaml`
(`POST /awards/{dropId}/claim` `recipientName`, `NAME_REQUIRED`, `NAME_LOCKED`, `Claim.nameEditable`,
`detailsEditable`, `confirmedAt`: `x-task: B23d`), `app/modules/claims`, `app/shared/redaction.py`, CLAUDE.md rule 11

## Goal
A winner who signed up by phone (no KYC name) can claim their prize with a typed name (O16).

## Scope
- `recipientName` typed at the claim for accounts without a KYC name (3–60 letters, Ethiopic or Latin, spaces
  . ' -), editable until DELIVERY_AGREED; 422 `NAME_REQUIRED` / `NAME_LOCKED`; re-POST until DELIVERY_AGREED, then
  409 `INVALID_STATE`.
- `Claim.recipientName` nullable while UNCLAIMED, `nameEditable`, `detailsEditable`, `confirmedAt`.
- BACKLOG §4: `recipient_name` in the log redaction's keys (never logged or audited, deleted with the phone).

## Gates
`make gate` (B13b). Reviewers: security-privacy, contract-keeper.
