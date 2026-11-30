"""B23c: the winner's photo consent and the admin's public delivery photo, on `awards` (O24; plan D2, D5, D6).

Revision ID: 0022_delivery_photo
Revises: 0021_me_stats
Create Date: 2026-11-30

0001–0021 are committed, so they are never edited (CLAUDE.md).

- **`awards.show_delivery_photo boolean NOT NULL DEFAULT false`**: the winner lets `GET /winners` show the
  delivery photo (`PUT /awards/{dropId}/photo-consent`). A constant default changes the catalogue only (no
  rewrite). It may change at any time, in either direction.
- **`awards.public_photo_url text NULL`**: the second, publishable photo the call desk records with the
  delivery (`PATCH /admin/claims/{dropId}` `publicPhotoUrl`, with DELIVERED only), never the ID check's
  (`prize_claims.proof`). Stored, not published: B23f re-encodes and publishes it. Two CHECKs: https without
  whitespace, at most 500 (`awards_public_photo_url`), and only on a FULFILLED award
  (`awards_public_photo_fulfilled`): 0011's `guard_award()` makes FULFILLED final, so a forfeited win can
  never hold a photo. Every existing row is NULL, so both pass.
- **Set once** (`guard_public_photo()`, trigger `awards_public_photo_guard`): once set, the URL never changes
  and never goes back to NULL. Its own trigger, as 0018's `users_entry_fee_ack_guard`, so 0011's
  `guard_award()` is left exactly as it is; the trigger's `WHEN` keeps every other `awards` update (the claim
  flow's status moves, the consent) off plpgsql. Hardened as every guard since 0001: owned by
  `drop_migrator`, a fixed `search_path`, not SECURITY DEFINER, no EXECUTE for PUBLIC.
- **`drop_readonly` no longer reads `public_photo_url`** (D6): table-wide SELECT on `awards` is replaced by
  SELECT on the columns it uses, as 0011 did for `prize_claims` (its `proof`, a photo of a person, is hidden
  from that role). The unused `delivery` and `proof` (0001; never written: the claim's proof is on
  `prize_claims`) are left out too, so the role fails closed if a photo is ever stored there (security review
  NIT). No code reads `awards.*` as that role; `count(*)` needs one readable column.
- The engine's close only INSERTs an award (`awards/repo.py`), which the trigger (BEFORE UPDATE) doesn't see
  and the CHECKs pass at once (both columns NULL).
- `lock_timeout` 2 s: the ALTER takes `awards` in ACCESS EXCLUSIVE mode (one statement: the columns and both
  CHECKs in one pass), which a drop's close (its INSERT) and the claim flow wait on; behind a long transaction
  the deploy fails fast (retry on 55P03) rather than queue them. **Apply it outside a drop's closing window**
  (no LIVE drop near its deadline): a close that comes in while the ALTER waits queues behind it with its drop
  row held, so late bids on that drop may answer 503 for those seconds (concurrency review MINOR 1).
- Downgrade drops the trigger, the function, the CHECKs and the columns (consents and stored URLs are lost)
  and gives `drop_readonly` the whole table back.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0022_delivery_photo"
down_revision: str | None = "0021_me_stats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


GUARD = """
    CREATE FUNCTION guard_public_photo() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      RAISE EXCEPTION 'an award''s public delivery photo never changes once set'
        USING ERRCODE = 'check_violation';
    END $$
    """

UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "ALTER TABLE awards ADD COLUMN show_delivery_photo boolean NOT NULL DEFAULT false, "
    "ADD COLUMN public_photo_url text, "
    "ADD CONSTRAINT awards_public_photo_url CHECK (public_photo_url IS NULL OR "
    "(length(public_photo_url) <= 500 AND public_photo_url ~ '^https://\\S+$')), "
    "ADD CONSTRAINT awards_public_photo_fulfilled "
    "CHECK (public_photo_url IS NULL OR fulfilment_status = 'FULFILLED')",
    GUARD,
    "REVOKE EXECUTE ON FUNCTION guard_public_photo() FROM PUBLIC",
    "CREATE TRIGGER awards_public_photo_guard BEFORE UPDATE ON awards FOR EACH ROW "
    "WHEN (OLD.public_photo_url IS NOT NULL AND NEW.public_photo_url IS DISTINCT FROM OLD.public_photo_url) "
    "EXECUTE FUNCTION guard_public_photo()",
    "REVOKE SELECT ON awards FROM drop_readonly",
    # the columns it uses: not `public_photo_url`, nor the unused `delivery` and `proof`
    "GRANT SELECT (drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline, fulfilment_status, "
    "show_delivery_photo) ON awards TO drop_readonly",
)

DOWNGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "REVOKE SELECT (drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline, fulfilment_status, "
    "show_delivery_photo) ON awards FROM drop_readonly",
    "GRANT SELECT ON awards TO drop_readonly",
    "DROP TRIGGER IF EXISTS awards_public_photo_guard ON awards",
    "DROP FUNCTION IF EXISTS guard_public_photo()",
    "ALTER TABLE awards DROP CONSTRAINT IF EXISTS awards_public_photo_fulfilled",
    "ALTER TABLE awards DROP CONSTRAINT IF EXISTS awards_public_photo_url",
    "ALTER TABLE awards DROP COLUMN IF EXISTS public_photo_url, DROP COLUMN IF EXISTS show_delivery_photo",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
