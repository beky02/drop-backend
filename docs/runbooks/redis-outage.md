# Redis outage

Redis carries the live fan-out (outbox relay → gateways), the WebSocket tickets, the rate-limit windows and the
worker's job queue. It decides nothing: bids, joins, starts and closes need Postgres only (TDD §1.1), so a Redis
outage makes the live screens go quiet, never changes a result.

Exercised by `make chaos`:
- `test_c4_redis_restart`: Redis gone for 15 s (past the gateways' 2 s grace) and back **empty**, as a restart
  without persistence leaves it. Bids went on, every drop closed on time in the database, the gateways closed
  their sockets with 1013, the viewers came back once tickets worked again (tickets answered 503 meanwhile), and
  every viewer ended with every bid and the close. A drop that closed during the outage reached every one of its
  viewers within 10 s after Redis was back.
- `test_c5_redis_pubsub_cut`: Redis cut the gateways' subscriptions while one gateway was stalled; each found
  its feed gone, resynced its sockets, and no viewer was left behind.

## What happens
| Part | While Redis is down | When it is back |
|---|---|---|
| Bids, joins, closes, starts | go on (Postgres only) | — |
| Rate limits | each API process limits **on its own** for 1 s at a time (`REDIS_OP_TIMEOUT_MS`, 100 ms): N processes allow up to N× a limit | Redis windows again (a restart empties them) |
| Outbox relay | events wait in the `outbox` table (`relay_redis_unavailable`, once) | the backlog is published in order; clients dedupe on `seq` |
| Gateways | back within `GATEWAY_FEED_GRACE_MS` (2 s): every socket is resynced; longer: every socket is closed with **1013** (`live_feed_down`, then `live_feed_lost`) | clients reconnect with a new ticket, backoff 0.5 → 8 s |
| `POST /v1/live/ticket` | **503** + `Retry-After` (tickets live in Redis) | new tickets; tickets issued before a restart are gone |
| Worker (arq) | stops: notifications, reconciliation, the nightly jobs wait | crons re-create their jobs; queued one-off jobs from before a restart are lost |

## How you notice
- `relay_redis_unavailable` (engine), `live_feed_down` / `live_feed_lost` (gateways), `ratelimit.redis_unavailable`
  (API, once per outage per process), and `/readyz` 503 on the gateways.
- Viewers reconnecting in a wave (1013 closes).

## Act
1. Bring Redis back (restart it, fail over to its replica, fix the network). Production refuses a `REDIS_URL`
   without credentials (`infra/README.md`); keep the same URL, or roll the new one to every process.
2. If it stays down longer than a minute during a live drop, tell the ops channel: viewers see a frozen screen
   and can't get tickets, though their bids still work. Consider a pause (two admins,
   [cancel-a-drop.md](cancel-a-drop.md) has the commands) if the drop is near its end.
3. `client-output-buffer-limit pubsub` (default 32 MB hard, 8 MB over 60 s): Redis cuts a gateway that falls that
   far behind. Leave the default; a cut gateway resyncs by itself (C5). If it happens often, the gateway is short
   of CPU: add a gateway process.

## Confirm
- `live_feed_up` on every gateway, `/readyz` 200.
- The outbox is drained: `SELECT count(*) FROM outbox WHERE published_at IS NULL` falls to about 0.
- The relay lag alert (B12a) is quiet.
