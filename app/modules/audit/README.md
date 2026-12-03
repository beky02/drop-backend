# modules/audit

Hash-chained `audit_log` writer (TDD §8.2). **Task:** B03 · **Status:** done.

- `write(conn, *, actor_type, actor_id, action, entity, entity_id, data=None, ip=None) -> id`: inside the
  caller's transaction, as its **last** lock. A transaction-level advisory lock (`AUDIT_LOCK_KEY`) serialises
  writers, so the chain never forks. Never call it on the bid hot path.
- `verify_chain(conn) -> list[int]`: ids whose link or hash fails (`modules/invariants` runs it nightly).
- Hash: `core.audit_hash.audit_hash` (canonical JSON, `at` in ms). `data` is JSON without floats and must
  never hold PII (rule 11): ids, codes and santim amounts only.
- `audit_log` is append-only (grants + trigger).
- `write()` rejects `data` that `app.shared.redaction.scrub` would change (phone numbers, sensitive keys). A
  canonical UUID (exactly `str(uuid)`) is an id, never a phone number: it is checked as a stand-in (B14), because
  `MSISDN_RE` read about 1 UUID in 2 million as a number and refused it for good. Other spellings are checked as text.
- Write audit as the **last statement before commit**: the global advisory lock is held until commit.
- Known limits (security review N2/N3): the hash is unkeyed SHA-256 and the app role can INSERT directly,
  so a compromised app role could append well-formed rows; and any session can hold the advisory key and
  stall writers until `lock_timeout`. A keyed HMAC or a SECURITY DEFINER writer would close both (follow-up).
- `actors_of(conn, entity, entity_id, actions)` (B07): who did those actions to an entity, e.g. who created or
  published a drop (that admin can't approve its cancellation: ADR-013).
- B07 transitions audit as `ENGINE` (no actor id; `data.engineId` names the process) or `ADMIN` (the approving
  admin; `data.requestedBy` and `data.approvalId`). Actions: `drop.started`, `drop.closed`, `approval.requested`,
  `drop.paused`, `drop.resumed`, `drop.cancelled`; B25: `drop.rescheduled` (an admin's postpone: the drop stays
  SCHEDULED, nothing refunded). The old funding gate's `drop.funding_gate` and `drop.postponed` (a refunding end)
  are no longer written since B25a; old rows keep them (`postponed_without_gate` reads the latter).
