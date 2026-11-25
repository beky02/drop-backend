# Gateway restart, crash or deploy

The live gateways hold the viewers' WebSockets (`/v1/live`). They read snapshots from the primary as
`drop_readonly` and the stream from Redis; they decide nothing, so losing one costs its viewers a reconnect,
never a bid or a result.

Exercised by `make chaos` → `test_c2_gateway_killed`: one of two gateways is killed (SIGKILL) with about
1,000 viewers on it. They get new tickets and reconnect to the other gateway with backoff, as the mini-app
does, and every viewer ends with every bid and the close; a drop that falls due 2 s after the kill reaches
every one of its viewers within 10 s. No ticket request answers 5xx.

## How you notice
- The load balancer marks it down (`/readyz` or the TCP check), your supervisor restarts it.
- A wave of reconnects: tickets (`POST /v1/live/ticket`) spike, rate limited per user (30 a minute) and, for
  spectators, per client address (600 a minute: carrier NAT puts many users behind one address, so watch the
  429s on tickets after a big gateway falls).

## Deploy or restart one on purpose (no surprise for anyone)
1. Make it unready first, so the LB sends no new sockets: stop sending to it at the LB, or let `/readyz` turn
   503. Wait a few seconds.
2. Stop it (SIGTERM). uvicorn closes its sockets with **1012**; the clients reconnect with a new ticket to
   another gateway.
3. Start the new one, wait for `/readyz` 200, put it back in the LB.
Do one gateway at a time, and keep enough room on the others: one process holds at most `GATEWAY_MAX_SOCKETS`
(20,000) and turns `/readyz` 503 at 95 % of it. B12's load runs (`make load`) give the measured CPU and memory
per 1,000 sockets.

## Act after a crash
- Nothing for the viewers: they are on the other gateways within seconds.
- Read the crashed process's last log lines (the error type; messages never carry payloads) and restart it.
- If gateways crash one after another, check their memory (`rss`) and the socket counts first: a gateway past
  its capacity sheds slow clients (`live_slow_client_closed`) before it falls over.

## Confirm
- `/readyz` 200 on every gateway in the LB.
- Ticket 429s and 503s back to their normal level.
- `live_session_check_failed` quiet (B12a alerts on it: a failed recheck closes nobody).
