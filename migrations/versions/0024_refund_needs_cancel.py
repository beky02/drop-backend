"""B25d: only a cancel refunds, in the database (the owner's O6, ADR-003's amendment; plan D1–D5).

Revision ID: 0024_refund_needs_cancel
Revises: 0023_admin_postpone
Create Date: 2026-12-03

0001–0023 are committed, so they are never edited (CLAUDE.md).

- **`require_cancelled_drop_refund()`**, trigger **`ledger_entries_refund_needs_cancel`** (`BEFORE INSERT`,
  `WHEN (NEW.type IN ('ENTRY_FEE_REFUND','DROP_CANCEL_REFUND'))`): a spend refund is booked only for a
  CANCELLED drop. The drop is found through the debit the refund reverses, as the `refund_without_cancel`
  invariant finds it:
  - `ENTRY_FEE_REFUND`: its `ENTRY_FEE_DEBIT`'s `ref_id` (the join books the drop there);
  - `DROP_CANCEL_REFUND`: the bid whose `ledger_entry_id` is its `BID_DEBIT` (UNIQUE, so indexed) and whose id
    is that debit's `ref_id`, then the bid's drop (D1: the cancel is its only writer, and the invariant has
    demanded CANCELLED for it since B07);
  - and the refund's own `ref_id` is its debit's (D2: the refund sums read the refund's `ref_id`).
  - Anything else (another status, no drop, no bid, another ref) is refused with `check_violation`. The name
    sorts after `ledger_entries_mirrored_reversal` and `ledger_entries_paid_flag` (PostgreSQL fires BEFORE
    triggers in name order), so their refusals come first, as before. **Old rows stay**: the trigger sees new
    rows only, so the old T−30 gate's `ENTRY_FEE_REFUND`s on POSTPONED drops (before B25a) are history, which
    the invariant still accepts. `DISPUTE_REFUND` (B11) is another type, untouched. Refunds stay outside the
    flags (ADR-009).
  - **No lock**: plain reads of the debit, the bid and the drop. CANCELLED is final (no transition leaves it),
    and the cancel sees its own update (it sets CANCELLED under the drop's lock before it refunds). Locking
    the drop here would break the lock order (drop → registration → wallet: the ledger insert runs under the
    wallet lock).
  - **Cost**: the bid's `BID_DEBIT` and the join's `ENTRY_FEE_DEBIT` pay the `WHEN` test only (no function
    call); a cancel pays three index lookups per refund.
- **`guard_drop_status()`** (0005) is replaced (`CREATE OR REPLACE`: its trigger, owner and grants stay;
  EXECUTE is revoked from PUBLIC again anyway) without SCHEDULED → POSTPONED (D3): nothing produces POSTPONED
  since B25a, and a drop made POSTPONED now would strand its entries (POSTPONED → CANCELLED is refused, so no
  refund could be booked for it). Otherwise 0005's function word for word. Old POSTPONED drops keep their
  status and stay final. `app/core/lifecycle.ALLOWED_TRANSITIONS` mirrors it.
- **Between drops** (as 0021–0023; D5): `lock_timeout` 2 s; 55006 `object_in_use` while a drop is LIVE or
  PAUSED or SCHEDULED to start within **30 minutes**, checked unlocked first, then again after the wait for
  `ledger_entries` in SHARE ROW EXCLUSIVE mode (what `CREATE TRIGGER` takes anyway). Every writer of the
  ledger waits on it for the milliseconds the DDL holds it: bids, joins, refunds, the webhook's top-up
  credits, sign-up demo credits, admin adjustments. Behind a long transaction the lock fails fast on 55P03:
  retry. `drops` itself is not locked (the DDL doesn't depend on it; the window keeps the old gate's
  transactions out). `CREATE OR REPLACE FUNCTION` takes no table lock (a session already holding `drops` may
  finish its transaction on the old guard). The 30 minutes cover the old gate's T−30 at the moment of the
  migration.
- **Deploy order:** B25a's code leads the engine **before** 0024 is applied, or soon after. A worker older
  than B25a on 0024 can neither gate an under-minimum drop nor **start** it (its start runs the gate first):
  both are refused, its tick fails and retries, nothing is written, and the drop stays SCHEDULED past its
  start until a B25a worker leads. On Render the pre-deploy migrates while the old worker still runs; in one
  push with B25a the new worker leads within minutes, before a drop that reached T−30 meanwhile starts. **If
  the worker's deploy fails** after its pre-deploy applied 0024 (Render keeps the old worker), mark the
  SCHEDULED drops' gate as passed at once (B25a's SQL in render-staging.md: the old gate then skips them and
  the old start starts them), again for drops made while the old worker leads, or undo 0024. Nothing reads
  0024: the API and the gateway in any order. **Rolling the worker back past B25a** needs 0024 undone first (a
  project decision: render-staging.md, rolling back), or B25a's SQL meanwhile.
- **Before applying it** (render-staging.md's 0024 note; `PRE_DEPLOY_CHECK` below, all three counts 0): no old
  POSTPONED drop with an ACTIVE registration (none should exist: the old gate refunded every entry in its own
  transaction; after 0024 no app path could refund one, since POSTPONED → CANCELLED and the refund are both
  refused), and every entry fee and bid fee naming its drop and bid (else a cancel's refund of it would be
  refused). The only repair after 0024 is the migrator, with this trigger off for one reviewed transaction (a
  project decision), as the tests write old rows.
- **Downgrade**: 55006 only while a drop is LIVE or PAUSED (dropping a guard near a start harms nothing, and a
  rollback may need it then), checked before and after the wait for `ledger_entries` in ACCESS EXCLUSIVE mode
  (what `DROP TRIGGER` takes: locked up front, never upgraded); drops the trigger and the function and puts
  0005's `guard_drop_status()` back (same template, word for word). It loses nothing: no data depends on 0024.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0024_refund_needs_cancel"
down_revision: str | None = "0023_admin_postpone"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BETWEEN_DROPS = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')
                 OR (status = 'SCHEDULED' AND start_at <= clock_timestamp() + interval '30 minutes')) THEN
        RAISE EXCEPTION 'a drop is live, paused or starts within 30 minutes: apply 0024 between drops'
          USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """
_NO_DROP_RUNNING = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')) THEN
        RAISE EXCEPTION 'a drop is live or paused: undo 0024 between drops' USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """

# render-staging.md's check before 0024 (all three 0), as the database's owner; tested at head
PRE_DEPLOY_CHECK = """
SELECT
  (SELECT count(*) FROM registrations g JOIN drops d ON d.id = g.drop_id
    WHERE d.status = 'POSTPONED' AND g.status <> 'REFUNDED') AS stranded_entries,
  (SELECT count(*) FROM registrations g JOIN ledger_entries l ON l.id = g.entry_ledger_entry_id
    WHERE l.ref_id <> g.drop_id) AS entry_fee_ref,
  (SELECT count(*) FROM bids b JOIN ledger_entries l ON l.id = b.ledger_entry_id
    WHERE l.ref_id <> b.id) AS bid_fee_ref;
"""

REFUND_GUARD = """
    CREATE FUNCTION require_cancelled_drop_refund() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      v_ref uuid;
      v_drop uuid;
    BEGIN
      SELECT o.ref_id INTO v_ref FROM public.ledger_entries o WHERE o.id = NEW.reverses_entry_id;
      IF NEW.type = 'ENTRY_FEE_REFUND' THEN
        v_drop := v_ref;  -- an entry fee's debit names its drop
      ELSE
        SELECT b.drop_id INTO v_drop FROM public.bids b
        WHERE b.ledger_entry_id = NEW.reverses_entry_id AND b.id = v_ref;
      END IF;
      IF v_ref IS NULL OR v_ref IS DISTINCT FROM NEW.ref_id OR NOT EXISTS (
           SELECT 1 FROM public.drops d WHERE d.id = v_drop AND d.status = 'CANCELLED') THEN
        RAISE EXCEPTION '% is booked only for a cancelled drop, naming the drop or bid its debit paid for',
          NEW.type USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """

# 0005's guard with SCHEDULED's targets in the one placeholder below; nothing else differs.
_STATUS_GUARD_BODY = """
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
           (OLD.status = 'DRAFT' AND NEW.status = 'SCHEDULED')
        OR (OLD.status = 'SCHEDULED' AND NEW.status IN ({scheduled}))
        OR (OLD.status = 'LIVE' AND NEW.status IN ('PAUSED','CLOSED','AWARDED','NO_WINNER','CANCELLED'))
        OR (OLD.status = 'PAUSED' AND NEW.status IN ('LIVE','CANCELLED'))
        OR (OLD.status = 'CLOSED' AND NEW.status IN ('AWARDED','NO_WINNER'))
        OR (OLD.status = 'AWARDED' AND NEW.status IN ('FULFILLED','FORFEITED')))
      THEN
        RAISE EXCEPTION 'drop status % -> % is not a lifecycle transition', OLD.status, NEW.status
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """
_STATUS_GUARD = "CREATE OR REPLACE FUNCTION guard_drop_status() RETURNS trigger"
STATUS_GUARD = _STATUS_GUARD + _STATUS_GUARD_BODY.replace("{scheduled}", "'LIVE','CANCELLED'")
STATUS_GUARD_0005 = _STATUS_GUARD + _STATUS_GUARD_BODY.replace(
    "{scheduled}", "'LIVE','POSTPONED','CANCELLED'"
)


def _prologue(mode: str, check: str) -> tuple[str, ...]:
    """`mode`: the lock the DDL takes anyway (`CREATE TRIGGER` SHARE ROW EXCLUSIVE, `DROP TRIGGER` ACCESS
    EXCLUSIVE), taken up front so the transaction never upgrades a lock it holds."""
    return (
        "SET LOCAL lock_timeout = '2s'",
        check,  # unlocked first: by mistake mid-drop, refuse before queueing a lock bids wait on
        f"LOCK TABLE ledger_entries IN {mode} MODE",
        check,
    )


UPGRADE: tuple[str, ...] = (
    *_prologue("SHARE ROW EXCLUSIVE", _BETWEEN_DROPS),
    REFUND_GUARD,
    "REVOKE EXECUTE ON FUNCTION require_cancelled_drop_refund() FROM PUBLIC",
    "CREATE TRIGGER ledger_entries_refund_needs_cancel BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type IN ('ENTRY_FEE_REFUND','DROP_CANCEL_REFUND')) "
    "EXECUTE FUNCTION require_cancelled_drop_refund()",
    STATUS_GUARD,
    "REVOKE EXECUTE ON FUNCTION guard_drop_status() FROM PUBLIC",
)

DOWNGRADE: tuple[str, ...] = (
    *_prologue("ACCESS EXCLUSIVE", _NO_DROP_RUNNING),
    "DROP TRIGGER IF EXISTS ledger_entries_refund_needs_cancel ON ledger_entries",
    "DROP FUNCTION IF EXISTS require_cancelled_drop_refund()",
    STATUS_GUARD_0005,
    "REVOKE EXECUTE ON FUNCTION guard_drop_status() FROM PUBLIC",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
