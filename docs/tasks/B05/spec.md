# B05 — Drops read API, admin create/publish, join with entry fee

**Depends on:** B02 B03 B04  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Admins can create and publish drops within guardrails; users can browse and join (paying the entry fee).

## Scope
- `modules/drops`: `GET /drops?status=`, `GET /drops/{id}` (DropDetail incl. ladder, phases, maxSpend, registrationClosesAt), `GET /drops/{id}/share`, `GET /drops/{id}/me`.
- `modules/admin`: `POST /admin/drops` (validates with `core.fees.validate_ladder` → 422 `LADDER_INVALID` with reason), `GET /admin/drops`, `POST /admin/drops/{id}/publish`. Admin auth: separate JWT audience + role claim; 2FA/IP allowlist documented, enforced at proxy.
- `modules/registrations`: `POST/DELETE /drops/{id}/registrations` implementing TDD §5.5 exactly (FOR SHARE on drop, idempotent, entry debit via wallet interface, counters via limits interface, outbox `registered`). Problem extras: `shortfallSantim`, `breakUntil`.
- Flag: if `entry_fee_santim > 0` and `PAID_BIDDING_ENABLED` is off → `FLAG_OFF`.
- Play gate: join calls `limits.assert_can_play` (409 `EXCLUDED` first, then `ON_BREAK` with `breakUntil`) in its transaction. Join takes **no lock on `user_limits`** (B04 decision 4): the lock order stays as in CLAUDE.md. A limit lowered while a join is in flight applies to the next charge.
- New write routes use `ConsentedUserDep` (`tests/meta/test_write_routes_gated.py` enforces it).

## Acceptance criteria
1. Guardrail cases from `ladder_validation_cases.csv` produce the same accept/reject via the admin API.
2. Join with balance 6 ETB and fee 10 ETB → 409 `INSUFFICIENT_FUNDS`, `shortfallSantim=400`; nothing written.
3. Same Idempotency-Key twice → one ledger entry, second call returns the same body.
4. Join after `start_at` (or when engine holds the start lock) → `JOIN_CLOSED`.
5. Leave with paid entry → `CANNOT_LEAVE_PAID`; leave with free entry → 204.
6. Entry fee counts toward daily limit (`limits_cases.csv: entry_counts`).
