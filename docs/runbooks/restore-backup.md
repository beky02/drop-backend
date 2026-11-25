# Restore a backup (and the quarterly drill)

TDD §8.2: point-in-time recovery, daily snapshots kept **in-country** (Proc. 1321/2024), and a restore drill every
quarter. Production data never leaves production; a restore for a drill goes to an isolated environment that only
the people doing the drill reach, and is deleted afterwards.

## Two rules before anything else
1. **Published history is never rewritten.** Every drop's bid log is public, and every day's root hash is
   published at 00:05 Addis (TDD §8.1). A database restored to a point before a published root, or before a
   closed drop's final hash, contradicts what the public already holds. So a production restore goes to the
   **latest** point recovery reaches, never to "before the bad thing", and bad data is corrected forward (new
   rows, a reviewed migration, two admins), never by going back.
2. **Restore next to production, never over it.** Restore into a new cluster, check it (below), then switch the
   service address to it (as in [postgres-failover.md](postgres-failover.md)), with every process stopped or
   unready meanwhile.

## Restore (production lost its database)
1. Stop the API, the gateways, the engines and the worker (or make them unready). A drop that was LIVE keeps
   its deadline; nobody can bid while the database is gone.
2. Restore the latest base backup and replay the WAL to the end (PITR, recovery target: the latest).
3. Check before anyone uses it:
   ```sql
   SELECT env FROM deployment;                  -- production (the processes refuse any other)
   SELECT max(accepted_at) FROM bids;           -- how far it reaches
   SELECT max(day) FROM daily_roots;            -- the last published root is there
   ```
   Then `make invariants` against it (as `drop_readonly`), and verify the public logs the way anyone can:
   `python tools/verify_hash_chain.py log.csv --terms drop.json --final <published final hash>` for the drops
   that ran in the last days (the CSV from `GET /v1/public/drops/{dropId}/log.csv`), and
   `python tools/verify_daily_root.py` on the last published days. Use the **migrator** role for any dump:
   `drop_readonly` can't read the personal columns of `payment_events` and `support_cases` (`infra/README.md`).
4. Compare with what was published: every root published up to the loss must match the restored one. If the
   restore lost committed data (the WAL didn't reach the end), stop: bids users were told were accepted may be
   missing. That is an incident for the founder and the regulator, not for the on-call: write down the gap
   (from the last `accepted_at` restored to the loss) and decide on the affected drops (pause, cancel with
   refunds) with two admins.
5. Point the service address at the restored cluster, start the processes, watch the engine sweep overdue drops
   (`closed_at = deadline_at`).

## The quarterly drill
1. Restore the latest snapshot plus WAL into the isolated environment (`DROP_ENV` there must match the
   restored `deployment.env`, or every process refuses it: use it read-only, without starting them).
2. Time it: from "start" to "invariants pass" (write it in the drill note: it is the recovery time).
3. Run steps 3 and 4 above on it. A failing invariant or verifier is a finding: open a task.
4. Delete the restored copy; note who did the drill and when.

## Confirm
- The drill note has the recovery time and a clean `make invariants`.
- After a real restore: one engine leads, every gateway is ready, the latest published root still verifies.
