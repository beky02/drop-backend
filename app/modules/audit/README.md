# modules/audit

Hash-chained `audit_log` writer (TDD §8.2). **Task:** B03 · **Status:** done.

- `write(conn, *, actor_type, actor_id, action, entity, entity_id, data=None, ip=None) -> id`: inside the
  caller's transaction, as its **last** lock. A transaction-level advisory lock (`AUDIT_LOCK_KEY`) serialises
  writers, so the chain never forks. Never call it on the bid hot path.
- `verify_chain(conn) -> list[int]`: ids whose link or hash fails (`modules/invariants` runs it nightly).
- Hash: `core.audit_hash.audit_hash` (canonical JSON, `at` in ms). `data` is JSON without floats and must
  never hold PII (rule 11): ids, codes and santim amounts only.
- `audit_log` is append-only (grants + trigger).
