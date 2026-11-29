# Switching the paid flags in production (B20d)

When: before `PAID_BIDDING_ENABLED` (and, from B20e, `TOPUP_ENABLED`) goes on in production, and when either goes
off again. Production takes no paid join or bid while `SAFER_PLAY_ENABLED` is off, whatever the flag rows say
(ADR-021 §4 and its B20d amendment). The flags switch only as the migrator today (`feature_flags` is written by no
route: ADR-009's B18a amendment); TDD §11.2's two admins and clearance reference apply once that route exists, and
the switch is written down in the incident note meanwhile.

## Before a paid flag goes on
Safer play is decided again before real money (ADR-021 Decision 5, BACKLOG §3): its reality check and its `/config`
keys come first, and real money needs a real age check (ADR-018 Decision 8). Then:
1. Set `SAFER_PLAY_ENABLED=true` on **every public API process** and restart them (it is read at start). Admin
   processes (`API_SURFACE=admin`) serve no join or bid; set it there too so the fleet agrees.
2. Check **each public instance**, not through the load balancer (it can't be aimed at one process): its start-up
   log has `api_started` and no `paid_play.off_at_start` since the restart, or its deployed environment says
   `SAFER_PLAY_ENABLED=true`.
3. Switch the flag on as the migrator (two people, ADR-013), and write the time and the clearance reference in the
   incident note.
4. Check: as paid joins come in, no `paid_play.guard_refused` line appears (their refusals, if any, are real ones
   such as `INSUFFICIENT_FUNDS`, not 409 `FLAG_OFF`).

## Turning them off again
The flag first, then (only if the owner decides it, ADR-021 Decision 6) safer play. With the flag off nothing paid
moves, whatever the setting says.

## How you notice the guard holding
Both lines start with `paid_play.`, so one alert rule on `paid_play.*` catches them.
- At start: one WARNING `paid_play.off_at_start` (with `surface`) from a public API process in production with
  safer play off. Expected while production runs free-entry drops only; wrong once a paid flag is on.
- On each refused request with the paid flag on: a WARNING `paid_play.guard_refused` with `route` (`join` / `bid`)
  and `drop_id` (nothing personal). Players get 409 `FLAG_OFF` and nothing is charged. Fix: steps 1–2 above on the
  process that logged it (one process started without the setting refuses its share of requests).

Tests: `tests/integration/test_paid_play_guard.py` (both orders, replays, the log line),
`tests/unit/test_api_surface.py::test_a_process_warns_at_start_when_it_takes_no_paid_play`.
