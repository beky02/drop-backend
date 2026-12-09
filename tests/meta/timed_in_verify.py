"""B13a: the clock reads and deadlines `make verify` keeps, with what each one proves and its margin.

`tools/timing_scan.py` finds them and `tests/meta/test_b13_gate.py` checks this list against it, so a new
clock read or deadline outside `perf` fails `make verify` until it is listed here (or marked `perf`). The
kinds are in `Timed`'s docstring. A bound, guard or race carries `bound_ms` and `seen_ms`, the worst seen
under a loaded `make verify`; the rule (B13) is `bound_ms / seen_ms >= 4`.

Where each `seen_ms` comes from (24 Nov 2026, this Mac on battery, load 3-9, under coverage) is in the
comment after it:
- "measured": `DROP_MEASURE_DEADLINES=1` (`tests/_deadlines.py`): the wait with the least room at any of
  the function's call sites, or for a bid race the bid that used most of the deadline it raced;
- "printed": what the test prints (`pytest -s`), over the runs named;
- "junit call time": the whole test's call time (for a helper, its longest caller), an upper bound on
  any wait inside it;
- `5.7` for Redis: a Redis round trip as the rigs make it, under a loaded `make verify` (3,000, the max).
To measure again: `DROP_MEASURE_DEADLINES=1 make verify`, then `python -m tools.timing_scan --measured`.
"""

from __future__ import annotations

from tools.timing_scan import Timed

TIMED: dict[str, Timed] = {
    "tests/unit/test_gateway_ws.py::test_livez_body_is_status_only": Timed(
        "guard",
        "B30: a probe built with a 12 s bound on a fake clock; the fakes answer at once",
        12000,
        10.0,
    ),  # junit call time (3 Dec 2026, this Mac at load 11; a loaded `make verify` owed)
    "tests/unit/test_gateway_ws.py::test_the_gateway_engine_takes_the_pool_timeouts": Timed(
        "data", "B30: settings passed through to the engine; the fake engine raises at once, nothing waits"
    ),
    "tests/unit/test_shared_basics.py::test_gateway_probe_settings": Timed(
        "data", "B30: settings validated; nothing waits"
    ),
    "tests/integration/test_gateway_stuck.py::_served": Timed(
        "guard",
        "B30: waits 10 s for a sub's answer; it comes at once, or a 1013 at the gateway's 1 s read bound",
        10000,
        1100.0,
    ),  # printed: the 1013s came 1.0 s after the sub (4 runs, 3 Dec 2026, load 5-11)
    "tests/integration/test_gateway_stuck.py::test_a_hung_snapshot_read_closes_1013_and_the_pool_heals": Timed(
        "race",
        "B30: the second sub must join the first one's read within the gateway's 1 s read bound (the two "
        "sends are back to back); closed within a 10 s guard (on main never), healed and cleaned up within 30 s",
        1000,
        1.0,
    ),  # printed: the second sub 0.1 ms after the first (3 runs, 3 Dec 2026; 1 ms recorded), closes at 1.0 s
    "tests/integration/test_gateway_stuck.py::test_checks_follow_a_hung_database": Timed(
        "race",
        "B30: /livez must still be 200 when /readyz first says 503: the 4 s stuck window against the ~0.7 s "
        "the next probe takes to time out (0.2 s interval, 0.5 s bound); the other waits are guards, each at "
        "least 5x the time it guards",
        4000,
        740.0,
    ),  # printed: 0.70-0.74 s (5 runs, 3 Dec 2026, load 5-11)
    "tests/integration/test_gateway_stuck.py::test_checks_follow_redis_down": Timed(
        "race",
        "B30: /livez must still be 200 while Redis is cut, inside its 8 s stuck window; /readyz sees the feed "
        "down at once",
        8000,
        700.0,
    ),  # junit call time of the whole test, 0.67 s (3 Dec 2026, load 5-11)
    "tests/unit/live/test_session_checks.py::test_a_read_past_its_timeout_refuses_its_batch_1013": Timed(
        "data", "B21g: a 0 s read timeout, already past when the held read starts: nothing races"
    ),
    "tests/_api.py::start_api": Timed(
        "server", "the API's own Redis timeouts (200 ms), as production sets them"
    ),
    "tests/_claims.py::awarded_drop": Timed(
        "race",
        "its 2 s deadline (then 1 s resets) against the bids that must land first",
        2000,
        80.0,
    ),  # measured: the bid that used most of its deadline
    "tests/_claims.py::deadline_passed": Timed("data", "puts the claim deadline 1 s in the past"),
    "tests/_deadlines.py::_TimedTimeout.__aenter__": Timed(
        "data", "the opt-in measuring plugin: times waits, asserts nothing"
    ),
    "tests/_deadlines.py::_TimedTimeout.__aexit__": Timed(
        "data", "the opt-in measuring plugin: times waits, asserts nothing"
    ),
    "tests/_deadlines.py::_timed": Timed("data", "the opt-in measuring plugin: times waits, asserts nothing"),
    "tests/_deadlines.py::install": Timed(
        "data", "the opt-in measuring plugin: times waits, asserts nothing"
    ),
    "tests/_drops.py::move_status": Timed(
        "guard",
        "a drop walked to LIVE gets a 300 s deadline, far beyond any test that uses it",
        300000,
        383.0,
    ),  # junit call time of test_list_buckets
    "tests/_engine.py::EngineProcess.kill": Timed(
        "guard",
        "waits 10 s for a SIGKILLed engine to exit",
        10000,
        8.5,
    ),  # measured: the wait with the least room
    "tests/_engine.py::engine_id_of": Timed(
        "guard",
        "waits `within` for the engine's start line",
        20000,
        676.6,
    ),  # measured: the wait with the least room
    "tests/_engine.py::running_engine": Timed(
        "guard",
        "the engine task is given 30 s to stop (its Redis client's 1 s is the engine's own: server-side)",
        30000,
        12.3,
    ),  # measured: the wait with the least room
    "tests/_engine.py::wait_until": Timed(
        "measures",
        "polls until a condition holds or `within` runs out: each caller gives the bound and is listed",
    ),
    "tests/_gateway.py::GatewayRig.hub_ready": Timed(
        "measures", "waits `within` (10 s by default) for the feed: its callers' sites carry the numbers"
    ),
    "tests/_gateway.py::GatewayRig.ticket": Timed(
        "server", "the ticket store's own 2 s Redis timeout; `now` is the value it is issued at"
    ),
    "tests/_gateway.py::LiveClient.close": Timed(
        "guard",
        "5 s for the client's reader to end after close",
        5000,
        0.1,
    ),  # measured: the wait with the least room
    "tests/_gateway.py::LiveClient.open": Timed(
        "guard",
        "the WebSocket handshake's `open_timeout` of 5 s",
        5000,
        5.7,
    ),  # measured at its caller, GatewayRig.client: the handshake with the least room
    "tests/_gateway.py::LiveClient.sub": Timed(
        "guard",
        "waits for the subscription's answer (10 s)",
        10000,
        48.0,
    ),  # measured: the wait with the least room
    "tests/_gateway.py::LiveClient.wait_closed": Timed(
        "measures", "waits `within` (10 s by default) for the close: its callers' sites carry the numbers"
    ),
    "tests/_gateway.py::LiveClient.wait_for": Timed(
        "measures", "waits `within` (10 s by default) for a message: its callers' sites carry the numbers"
    ),
    "tests/_gateway.py::running_gateway": Timed(
        "guard",
        "the gateway's start and stop (15 s); its Redis client's 2 s is the gateway's own: server-side",
        15000,
        227.1,
    ),  # measured: the wait with the least room
    "tests/_keys.py::mock_telebirr": Timed(
        "server", "the telebirr adapter's own 5 s HTTP timeout, as production sets it"
    ),
    "tests/_notify.py::sink_sms": Timed("server", "the SMS adapter's own 5 s timeout, as production sets it"),
    "tests/_notify.py::unrestrict": Timed("data", "a break or exclusion that ended a second ago (B22c)"),
    "tests/integration/test_b27b_dev_data.py::test_seed_drop_on_an_empty_database": Timed(
        "data",
        "B27b: the drops' times against the database time the tool read (D3: 4:40 ahead); nothing timed",
    ),
    "tests/integration/test_config_api.py::test_the_api_samples_the_db_clock": Timed(
        "server", "the DB-clock sample's own bound (B18), as production sets it"
    ),
    "tests/_payments.py::PayRig.age_order": Timed("data", "moves an order's times into the past"),
    "tests/_processes.py::processes": Timed(
        "perf-only", "the processes rig: only the perf flood tests (and smoke) start it"
    ),
    "tests/_processes.py::until_up": Timed(
        "perf-only", "the processes rig: only the perf flood tests (and smoke) wait on it"
    ),
    "tests/_public_log.py::no_winner_drop": Timed(
        "data", "a drop meant to end with no bid: a slow setup only ends it sooner"
    ),
    "tests/_public_log.py::ran_drop": Timed(
        "race",
        "its 3 s deadline (then 3 s resets) against the bids that must land first",
        3000,
        101.0,
    ),  # measured (through bid_round_robin): the bid that used most of its deadline
    "tests/_public_log.py::run_tool": Timed(
        "guard",
        "the verifier subprocess gets 60 s",
        60000,
        67.8,
    ),  # measured: the wait with the least room
    "tests/_tcp_proxy.py::TcpProxy.cut": Timed(
        "guard",
        "5 s for the proxy's server to close",
        5000,
        0.1,
    ),  # measured: the wait with the least room
    "tests/_wallet_wait.py::drop_probe": Timed(
        "measures", "measures every drop-lock wait; the callers assert the bounds"
    ),
    "tests/concurrency/_flood_client.py::flood": Timed(
        "perf-only", "the flood client, run as a process by the perf flood tests"
    ),
    "tests/concurrency/_ws_load_client.py::main": Timed(
        "perf-only", "the fan-out load client, run as a process by the perf fan-out test"
    ),
    "tests/concurrency/_ws_load_client.py::run_socket": Timed(
        "perf-only", "the fan-out load client, run as a process by the perf fan-out test"
    ),
    "tests/concurrency/test_b09d_flood.py::_flood": Timed(
        "perf-only", "starts the flood client for the two perf flood tests"
    ),
    "tests/concurrency/test_b09d_flood.py::_honest_bid_under": Timed(
        "perf-only", "the two perf flood tests' body"
    ),
    "tests/concurrency/test_b09g_waiting.py::test_waiting_takes_no_wallet_lock": Timed(
        "bound",
        "a tick with no room is done in 1 s, far below the 2 s lock wait a wallet it touched would cost",
        1000,
        15.9,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_bid_concurrency.py::test_bid_not_blocked_by_user_limits_lock": Timed(
        "bound",
        "answered within 1.5 s, under the 2 s lock timeout a wait would hit (and the outcome would then be a 503)",
        1500,
        48.0,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_bid_concurrency.py::test_bid_waiting_on_drop_lock_past_deadline_is_too_late": Timed(
        "bound",
        "the bid waits on the held row under its 2 s lock_timeout (a 503 if it ran out); the 50 ms deadline is set once it waits, and the 0.3 s sleep after it never ends early",
        2000,
        390.0,
    ),  # printed: the bid answered 377-390 ms after it was sent (its lock wait inside), 3 runs
    "tests/concurrency/test_bid_concurrency.py::test_bids_take_locks_in_order": Timed(
        "guard",
        "B13a: the wallet round's 503 is proven by its three BUSY tries; 5 s only stops a hang",
        5000,
        103.9,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_bid_soak.py::_user_loop": Timed("data", "the soak's duration; not asserted"),
    "tests/concurrency/test_bid_soak.py::test_500_users_random_bids_60s_invariants_hold": Timed(
        "data", "the soak's duration; not asserted"
    ),
    "tests/concurrency/test_bid_vs_closer.py::_burst_latency_ms": Timed(
        "measures", "measures the warm-up bursts' lead; the race test is listed"
    ),
    "tests/concurrency/test_bid_vs_closer.py::_db_offset_ms": Timed(
        "measures", "measures the DB clock against the local one; the race test is listed"
    ),
    "tests/concurrency/test_bid_vs_closer.py::_sleep_until": Timed(
        "measures", "sleeps until a local time; the race test is listed"
    ),
    "tests/concurrency/test_bid_vs_closer.py::test_bid_commits_first_closer_reschedules": Timed(
        "race",
        "its 500 ms deadline against the one bid that must land first",
        500,
        58.0,
    ),  # measured: the bid that used most of its deadline
    "tests/concurrency/test_bid_vs_closer.py::test_bids_at_t_minus_5ms_race_the_closer": Timed(
        "race",
        "each round's deadline (RACE_MS, 1 s; 600 ms before B13a) against the setup and the lead before the burst (`budget_used_ms` in build/bid_race.json); the burst itself lands at the deadline on purpose",
        1000,
        188.6,
        plugin=False,
    ),  # measured: budget_used_ms, the worst of 2 x 20 rounds
    "tests/concurrency/test_bid_vs_closer.py::test_closer_holds_lock_bids_wait_then_not_live": Timed(
        "bound",
        "five bids wait on the held row under their 2 s lock_timeout; the 50 ms deadline is set once they wait, and the 0.2 s sleep after it never ends early",
        2000,
        402.0,
    ),  # printed: the bids answered 341-402 ms after they were sent (their lock wait inside), 3 runs
    "tests/concurrency/test_bid_wallet_wait.py::_busy_wallet_is_503": Timed(
        "bound",
        "the rival's longest drop wait under the coarse 150 ms (the old bid held it ~2 s; the tight 25 ms in perf)",
        150,
        18.1,
    ),  # printed: the rival's longest drop wait, 14.7-18.1 ms, 3 runs
    "tests/concurrency/test_bid_wallet_wait.py::_chain_never_holds_the_drop": Timed(
        "bound",
        "the drop's longest wait under the coarse 150 ms (the old bid: 209-275 ms; the tight 25 ms in perf), and one BUSY try per trial",
        150,
        6.2,
    ),  # printed: the longest drop wait, 3.8-6.2 ms over 3 runs of 20 trials
    "tests/concurrency/test_bid_wallet_wait.py::_until_waiting": Timed(
        "perf-only", "waits for the queue: only the two perf deadline tests (colluding, final second) call it"
    ),
    "tests/concurrency/test_bid_wallet_wait.py::test_wallet_freed_during_a_pause_is_accepted": Timed(
        "guard",
        "1 s for the first BUSY try; if it fires the test goes on (the outcome decides)",
        1000,
        53.3,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_cancel_concurrency.py::_cancel": Timed(
        "server",
        "the cancel route's own lock timeout (LIFECYCLE_LOCK_TIMEOUT_MS), given as the route gives it",
    ),
    "tests/concurrency/test_cancel_concurrency.py::_drop_with": Timed("data", "puts start_at in the past"),
    "tests/concurrency/test_cancel_concurrency.py::test_two_engines_starting_one_drop_start_once": Timed(
        "data", "B25a: each drop's start 1 s in the past, so both engines' starts are due"
    ),
    "tests/concurrency/test_claim_concurrency.py::test_forfeit_vs_claim_race": Timed(
        "data", "a claim deadline 0-40 ms ahead raced on purpose: either outcome passes, each checked whole"
    ),
    "tests/concurrency/test_engine_failover.py::test_boot_sweep_closes_overdue_drops_at_once": Timed(
        "guard",
        "overdue drops (in the past) closed by the boot sweep within 4 s",
        4000,
        67.8,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_engine_failover.py::test_kill_engine_mid_drop_restart_sweeps_overdue": Timed(
        "guard",
        "waits for the engine (20 s), the deadline to pass with no engine (30 s; about 5.5 s of it is the deadline itself) and the sweep (20 s)",
        30000,
        5493.8,
    ),  # measured: the wait for the deadline, most of it the deadline itself
    "tests/concurrency/test_engine_failover.py::test_standby_takes_over_when_leader_dies": Timed(
        "guard",
        "a leader within 20 s, the takeover and a close within 10 s",
        10000,
        179.3,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_engine_failover.py::test_two_engines_one_award_per_drop": Timed(
        "guard",
        "every close within 30 s (deadlines 3 s ahead; a late engine only closes them overdue)",
        30000,
        4802.9,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_engine_locks.py::test_lock_timeout_is_retried": Timed(
        "guard",
        "the retried close within 5 s",
        5000,
        61.5,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_engine_locks.py::test_start_is_not_held_by_a_join_on_a_busy_wallet": Timed(
        "bound",
        "the join's 503 within 1 s (0.5 s before B13a), under the 2 s lock timeout a wallet wait would cost; the start within 1 s; start_at within 10 s (about 1.2 s planned)",
        1000,
        222.0,
    ),  # printed: the join 104-222 ms, the start 47-111 ms, 3 runs; start_at's wait 1,143 ms of 10 s
    "tests/concurrency/test_join_concurrency.py::test_join_between_check_and_insert_holds_off_the_start": Timed(
        "guard",
        "2 s for the paused join to reach its check",
        2000,
        10.0,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_join_concurrency.py::test_join_not_blocked_by_user_limits_lock": Timed(
        "bound",
        "answered within 1.5 s, under the 2 s lock timeout a wait would hit (the outcome would then be a 503)",
        1500,
        24.3,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_join_concurrency.py::test_joins_racing_the_start_land_before_it_or_live": Timed(
        "race",
        "start_at 250 ms ahead against the first join's commit (10-13 ms in, 19x); the engine's start within 500 ms of start_at, with the joins from start_at on queued FOR UPDATE beside it (B20a)",
        500,
        33.0,
    ),  # printed (before B20a): the start 27-33 ms after start_at, 3 runs; the first join 11-13 ms into its 250 ms (19x). Owed: re-measure with DROP_MEASURE_DEADLINES=1 at the owed verify (B20a's joins from start_at queue FOR UPDATE beside the start)
    "tests/concurrency/test_join_concurrency.py::test_closed_joins_never_queue_on_the_drop_lock": Timed(
        "guard",
        "a LIVE drop past its deadline or PAUSED; 5 s only stops a hang (a queued join would answer 503 at 2 s)",
        5000,
        90.4,
    ),  # measured (B05's start_at case, the same 20 joins): the wait with the least room
    "tests/concurrency/test_join_concurrency.py::test_many_users_join_paid_drop": Timed(
        "guard",
        "the held wallet is let go within 30 s of a join's 503",
        30000,
        671.4,
    ),  # measured: the wait with the least room
    "tests/concurrency/test_join_wallet_wait.py::_burst_holds_the_drop_once": Timed(
        "bound",
        "the drop's longest wait while one user's 20 joins run at once, under the coarse 500 ms (before B09l: 1,294-1,322 ms, each join's 50 ms in turn in the INSERT's queue; the tight 75 ms in perf)",
        500,
        62.7,
    ),  # printed: the longest drop wait, 59.5-62.7 ms, 3 runs at load 16-20 (Spotlight indexing, battery)
    "tests/concurrency/test_join_wallet_wait.py::_true_50_ms_under_a_chain": Timed(
        "bound",
        "the drop's longest wait under the coarse 500 ms (300 before B13a; the old join: 214-268 ms and no misses, which MIN_MISSES fails; the tight 75 ms in perf)",
        500,
        71.8,
    ),  # printed: the longest drop wait, 60.1-71.8 ms over 5 runs of 20 joins
    "tests/contract/test_b06_responses_match_contract.py::_bid_flows": Timed(
        "data", "a drop with its deadline in the past"
    ),
    "tests/contract/test_b06_responses_match_contract.py::test_rate_limited_bodies_match_contract": Timed(
        "guard",
        "10 s for a request to enter the gated section",
        10000,
        4.6,
    ),  # measured: the wait with the least room
    "tests/contract/test_b07_responses_match_contract.py::test_b07_ws_payloads_match_schema": Timed(
        "guard",
        "phase_soon run at once on a boundary 30 s ahead; the other drops' times are in the past",
        30000,
        286.0,
    ),  # junit call time
    "tests/contract/test_b08_ws_messages_match_schema.py::test_every_server_message_type_is_produced_and_valid": Timed(
        "race",
        "the messages within 15 s; the events 4 s after the drops are made, against the registrations and six subscriptions (the slowest of these 56 ms)",
        15000,
        3034.1,
    ),  # measured: the wait with the least room
    "tests/contract/test_b09h_statements.py::_due": Timed("data", "puts next_check_at in the past"),
    "tests/contract/test_b09h_statements.py::test_failed_query_is_repeated": Timed(
        "scaled", "compares two DB times; slowness only makes the later one later"
    ),
    "tests/integration/test_admin_auth.py::test_no_or_bad_admin_token_401": Timed(
        "data", "bad tokens built around `now` (the expired one 1,000 s in the past): each is refused"
    ),
    "tests/integration/test_admin_postpone_api.py::test_a_moved_drop_starts_without_the_funding_gate": Timed(
        "data", "B25: puts a moved drop's first start 2 s and its start 1 s in the past, so the start is due"
    ),
    "tests/integration/test_admin_postpone_api.py::test_approval_rules": Timed(
        "data", "B25: puts a postpone request's expiry 1 s in the past (as `_expire`)"
    ),
    "tests/integration/test_admin_postpone_api.py::test_checked_again_at_the_approval": Timed(
        "data", "B25: puts the drop's start 2 days later, then 1 s in the past"
    ),
    "tests/integration/test_admin_postpone_api.py::test_refusals": Timed(
        "guard",
        "B25: a start 5 min ahead (B25a's 15-min rule decides against 10 min, 20 min passes), one request "
        "later; 1 s in the past",
        300000,
        410.0,
    ),  # junit call time (1 Dec 2026, unloaded: B25 ran no loaded make verify)
    "tests/integration/test_admin_drops_api.py::test_publish_after_start_409": Timed(
        "data", "puts start_at in the past"
    ),
    "tests/integration/test_admin_lifecycle_api.py::_drop_in": Timed(
        "data", "a drop with its deadline in the past"
    ),
    "tests/integration/test_admin_lifecycle_api.py::_expire": Timed(
        "data", "puts an approval's request an hour in the past"
    ),
    "tests/integration/test_admin_lifecycle_api.py::test_failed_apply_leaves_the_approval_pending": Timed(
        "guard",
        "a deadline 30 s ahead, far beyond the test",
        30000,
        225.0,
    ),  # junit call time
    "tests/integration/test_admin_lifecycle_api.py::test_pause_5_min_then_resume_excludes_paused_time": Timed(
        "guard",
        "a deadline 2 minutes ahead and a boundary 100 s ahead, far beyond the test",
        100000,
        213.0,
    ),  # junit call time
    "tests/integration/test_auth_api.py::test_expired_refresh_401": Timed(
        "data", "a refresh token expired 1 ms after it was issued, already in the past"
    ),
    # B16: the phone login's stored times moved into the past in the database (no wait, no wall clock)
    "tests/unit/core/test_otp.py::test_the_ceiling_frees_up_before_the_floor": Timed(
        "data", "pure caps arithmetic on fixed datetimes: no clock is read"
    ),
    "tests/unit/core/test_refresh_retry.py::test_inside_the_window_the_successor_is_replaced": Timed(
        "data", "B16g: the retry window's rule on fixed datetimes: no clock is read"
    ),
    "tests/unit/core/test_refresh_retry.py::test_the_window_is_strict": Timed(
        "data", "B16g: the window's edge (30 s, 1 ms before it) on fixed datetimes: no clock is read"
    ),
    "tests/unit/core/test_refresh_retry.py::test_a_clock_stepped_back_behind_the_rotation_is_reuse": Timed(
        "data", "B16g: `now` 1 ms and 5 s behind the rotation, on fixed datetimes: no clock is read"
    ),
    "tests/integration/test_refresh_retry.py::_window_open": Timed(
        "server",
        "B16g: checks the database clock is still inside the app's 30 s REFRESH_RETRY_WINDOW_S of a rotation "
        "made milliseconds before, so a test that means 'inside the window' proves it (a VM clock jump fails it)",
    ),
    "tests/integration/test_handle_rename_api.py::_age_rename": Timed(
        "data", "the last rename moved 1 min short of 30 days, then 1 min past, into the past"
    ),
    "tests/integration/test_otp_api.py::_age_sends": Timed(
        "data", "code sends moved an hour or a day into the past, for the rolling caps"
    ),
    "tests/integration/test_otp_api.py::_shift": Timed(
        "data", "a code's expiry, resend, lock or replay window moved past its end"
    ),
    "tests/integration/test_otp_sweep.py::test_sweep_forgets_wrong_tries_after_a_day": Timed(
        "data", "a code expired 1 s ago and wrong tries 25 h old, already in the past"
    ),
    "tests/integration/test_otp_sweep.py::test_sweep_keeps_a_lock_and_recent_wrong_tries": Timed(
        "data", "a lock that ended 1 s ago, already in the past"
    ),
    "tests/integration/test_admin_sessions_revoke.py::test_the_users_socket_closes_4401_at_the_next_check": Timed(
        "guard",
        "the pongs within 10 s, the closes within 10 s (the session check is called, not waited for)",
        10000,
        14.7,
    ),  # measured: the wait with the least room (B16d, 27 Nov 2026: its own file's run, on battery, load 5.4;
    # not yet under a loaded make verify, owed with B16d's gate)
    "tests/integration/test_b07_db_guards.py::test_adjustment_booked_after_its_approval_expired_refused": Timed(
        "data", "an approval meant to expire: the test polls the DB clock until it has"
    ),
    "tests/integration/test_b09_review_money.py::test_waiting_payment_never_jams_a_drop": Timed(
        "data", "B25a: puts the drop's start 1 s in the past, so the start is due"
    ),
    "tests/integration/test_b09_review_reconcile.py::test_failed_query_is_asked_again_next_tick": Timed(
        "bound",
        "the lease (55 s from the run) ends before began + 60 s: the run may start at most 5 s after `began`",
        5000,
        207.0,
    ),  # junit call time
    "tests/integration/test_b09_review_webhooks.py::test_body_has_a_read_deadline": Timed(
        "bound",
        "the 0.3 s read deadline must cut the body before its 3 s pause ends",
        3000,
        528.0,
    ),  # junit call time
    "tests/integration/test_b09_review_worker_queue.py::test_pickle_in_the_queue_never_runs_and_json_jobs_do": Timed(
        "data", "`now` as a job's enqueue time"
    ),
    "tests/integration/test_b09b_reconcile.py::<module>": Timed("data", "SQL that dates orders in the past"),
    "tests/integration/test_b09b_reconcile.py::one_order": Timed("data", "dates an order in the past"),
    "tests/integration/test_b09b_reconcile.py::test_failed_run_alerts": Timed(
        "guard",
        "the reconcile run's own 5 s budget, with a database that isn't there",
        5000,
        12.0,
    ),  # junit call time
    "tests/integration/test_b09b_reconcile.py::test_startup_run_late_in_the_minute": Timed(
        "guard",
        "the reconcile run's own 5 s budget against fakes",
        5000,
        313.0,
    ),  # junit call time
    "tests/integration/test_b09d_socket.py::_closed_after_answer": Timed(
        "measures",
        "returns how long after the 400 the socket closed; `test_cut_body_closes_the_socket` asserts it",
    ),
    "tests/integration/test_b09d_socket.py::_served": Timed(
        "guard",
        "5 s for uvicorn to start",
        5000,
        12.1,
    ),  # measured: the wait with the least room
    "tests/integration/test_b09d_socket.py::test_cut_body_closes_the_socket": Timed(
        "bound",
        "the 400 within 5 s, then the close within 1 s (against the 5 s keep-alive it rules out) while bytes keep coming",
        5000,
        327.4,
    ),  # measured at `_closed_after_answer`: the 400 after 327 ms of 5 s; the close 0.3 ms after it, of the 1 s asserted
    "tests/integration/test_b28b_body_cap_socket.py::_answered_and_closed": Timed(
        "measures",
        "returns how long after the 413 the socket closed; both B28b socket tests assert it",
    ),
    "tests/integration/test_b28b_body_cap_socket.py::_served": Timed(
        "guard",
        "B28b: 5 s for uvicorn to start",
        5000,
        42.9,
    ),  # measured (5 Dec 2026, this Mac on AC at load 4-5, 6 runs; a loaded `make verify` owed)
    "tests/integration/test_b28b_body_cap_socket.py::test_an_answer_outside_the_cap_closes_on_a_body": Timed(
        "bound",
        "B28b (security review m1): the answer within 5 s (a guard's 404, a preflight, the cap's 413 after 17 "
        "chunks 5 ms apart), then the close within 1 s while the chunks keep coming",
        5000,
        126.8,
    ),  # measured at `_answered_and_closed`: the slowest answer 127 ms of 5 s; the close 1.1 ms of the 1 s asserted
    "tests/integration/test_b28b_body_cap_socket.py::test_length_over_the_cap_is_answered_before_the_body": Timed(
        "bound",
        "B28b: the 413 within 5 s while no body byte has come, then the close within 1 s (against the 5 s "
        "keep-alive it rules out) while bytes keep coming",
        5000,
        90.0,
    ),  # measured at `_answered_and_closed`: the slowest 413 of either test, 90 ms of 5 s; the close 0.1 ms of 1 s
    "tests/integration/test_b28b_body_cap_socket.py::test_a_chunked_body_is_cut_at_the_cap": Timed(
        "bound",
        "B28b: the 413 within 5 s once 17 KiB chunks (5 ms apart) have come, then the close within 1 s while "
        "they keep coming",
        5000,
        90.0,
    ),  # measured at `_answered_and_closed`: the 413 after 90 ms of 5 s; the close 0.1 ms of the 1 s asserted
    "tests/integration/test_b09d_worker.py::test_bad_entries_are_discarded_and_jobs_run": Timed(
        "data", "`now` as a job's enqueue time"
    ),
    "tests/integration/test_b14_audit_uuids.py::test_engine_with_such_an_id_starts_and_closes_a_drop": Timed(
        "data", "start_at in the past"
    ),
    "tests/_fake_clock.py::<module>": Timed(
        "data", "the fake clock's SQL: a falling clock ticks back 1 ms per read (moved from test_b15, B38)"
    ),
    "tests/integration/test_b38_bid_clocks_api.py::test_stand_in_start_gives_null_for_bid_one": Timed(
        "data",
        "B38: a stand-in deadline 40 s after the start; the bids land on the frozen fake clock at +5 s, +20 s",
    ),
    "tests/integration/test_b15_clock_step.py::_resumed_on_a_phase_boundary": Timed(
        "data", "B21f: times from the drop's start, decided on the frozen fake clock (no engine runs)"
    ),
    "tests/integration/test_b15_clock_step.py::_until_waiting": Timed(
        "guard",
        "5 s for the queue to form",
        5000,
        38.2,
    ),  # measured: the wait with the least room
    "tests/integration/test_b15_clock_step.py::test_a_resume_after_a_step_back_gives_no_extra_time": Timed(
        "data", "B21b: times from the drop's start, decided on the frozen fake clock (no engine runs)"
    ),
    "tests/integration/test_b15_clock_step.py::test_a_resume_while_the_clock_is_behind_the_pause": Timed(
        "data", "B21b: the fake clock frozen 2 s after the bid: the resume decides on it (no engine runs)"
    ),
    "tests/integration/test_b15_clock_step.py::test_every_event_sets_the_drops_time_floor": Timed(
        "data",
        "B21f: each event at a frozen fake-clock time after start_at (the engine's start runs on it once)",
    ),
    "tests/integration/test_b15_clock_step.py::test_fake_clock_shadows_clock_timestamp": Timed(
        "bound",
        "fake and real clock read in one statement differ by under 50 ms (the truncation to ms and two calls)",
        50,
        1.0,
    ),  # one statement: below 1 ms of truncation plus microseconds
    "tests/integration/test_b25_migration.py::test_upgrade_backfills_the_reminder_marks_and_downgrade_restores_0022": (
        Timed("data", "B25: a drop 30 days ahead (between drops) and a request's expiry 15 min on, as values")
    ),
    "tests/integration/test_b21f_migration.py::test_no_writer_lowers_the_deadline_or_the_floor": Timed(
        "data", "B21f: fixed 2026 times written straight to a test drop and compared: no clock is read"
    ),
    "tests/integration/test_b21f_migration.py::test_the_floor_column_its_checks_and_comment": Timed(
        "data",
        "B21f: a floor 1 ms or 1 µs off the drop's fixed start, refused by the CHECKs: no clock is read",
    ),
    "tests/integration/test_bids_api.py::test_deadline_not_capped_past_three_hours": Timed(
        "race",
        "the 5 s deadline against the one bid that must land first (set by SQL: the plugin can't see it)",
        5000,
        541.0,
    ),  # junit total time (setup + call), 27 Nov 2026, battery, load 10-15, no coverage (B26a)
    "tests/integration/test_bids_api.py::test_deadline_reset_follows_the_phase": Timed(
        "race",
        "the 10 s deadline against the bid that must land first",
        10000,
        60.0,
    ),  # measured: the bid that used most of its deadline
    "tests/integration/test_bids_api.py::test_too_late_late_by_ms": Timed(
        "data", "a deadline 2 s in the past"
    ),
    "tests/integration/test_break_api.py::test_break_24h_sets_break_until": Timed(
        "bound",
        "break_until within 30 s after db_before + 24 h: the request may take up to 30 s",
        30000,
        82.0,
    ),  # junit call time
    "tests/integration/test_break_api.py::test_break_6m_calendar_months": Timed(
        "bound",
        "break_until within 30 s after the 6-month end: the request may take up to 30 s",
        30000,
        68.0,
    ),  # junit call time
    "tests/integration/test_cancel_refunds.py::_start_now": Timed("data", "puts start_at 1 ms in the past"),
    "tests/integration/test_cancel_refunds.py::test_cancel_live_drop_50_bidders_refunds_everything": Timed(
        "data", "the cancel's duration, reported in build/cancel_50.json; not asserted"
    ),
    "tests/integration/test_claims_api.py::test_no_award_403": Timed(
        "data", "a drop meant to end with no bid; the 300 ms sleep after it never ends early"
    ),
    "tests/_stack.py::Proc.kill": Timed(
        "guard", "10 s for a process to go after SIGKILL: only stops a hang", 10000, 100.0
    ),  # estimated: the OS reaps a killed process in milliseconds
    "tests/_stack.py::Stack.close": Timed(
        "guard",
        "10 s for each process to stop after SIGTERM, then SIGKILL: nothing fails on it",
        10000,
        1000.0,
    ),  # estimated: uvicorn stops in well under 1 s; past the bound it is killed, no test fails
    "tests/ingress/conftest.py::_answers": Timed(
        "guard", "a 2 s socket timeout on one local request", 2000, 300.0
    ),
    # measured: requests through nginx take 1-30 ms quiet (junit), listed at 10x
    "tests/ingress/conftest.py::_until": Timed(
        "measures",
        "polls until a condition holds or `within` runs out: its caller gives the bound and is listed",
    ),
    "tests/ingress/conftest.py::edge": Timed(
        "guard",
        "nginx 30 s, the probe 10 s, each process 60 s, the reload 10 s: only stop a hang",
        60000,
        6573.0,
    ),  # measured 657 ms for the first API process to start (25 Nov, quiet), listed at 10x
    "tests/ingress/conftest.py::http_request": Timed(
        "guard", "a 10 s timeout on one request through nginx", 10000, 600.0
    ),  # measured: 30-60 ms a request quiet, listed at 10x
    "tests/ingress/test_ingress.py::_open": Timed(
        "guard", "a 10 s handshake timeout (and 3 s of retries while nginx frees a socket)", 10000, 100.0
    ),  # measured: a handshake through nginx takes milliseconds quiet, listed at 10x
    "tests/ingress/test_ingress.py::test_sockets_per_address_are_capped": Timed(
        "guard", "a 10 s handshake timeout", 10000, 100.0
    ),
    "tests/ingress/test_ingress.py::test_websocket_upgrade_through_the_ingress": Timed(
        "guard", "10 s for the handshake and for the pong", 10000, 100.0
    ),
    "tests/integration/test_db_unreachable.py::_terminate": Timed(
        "guard",
        "waits for a terminated backend to leave pg_stat_activity: only stops a hang",
        10000,
        33.4,
    ),  # measured 3.3 ms on a quiet machine (25 Nov, B12), listed at 10x for a loaded run
    "tests/integration/test_db_unreachable.py::test_a_backend_killed_while_its_request_waits_answers_503_and_the_key_works": Timed(
        "race",
        "finds the consent waiting on the user row before its 2 s lock_timeout would end the wait (gives up at 1.5 s)",
        1500,
        95.8,
    ),  # measured 9.6 ms on a quiet machine (25 Nov, B12), listed at 10x for a loaded run
    "tests/integration/test_db_unreachable.py::test_a_full_pool_answers_503": Timed(
        "server",
        "the app's own pool wait, 0.1 s so the 503 comes quickly; the test holds the pool for all of it, so nothing races it",
    ),
    "tests/integration/test_engine_leader.py::_engine_run": Timed(
        "guard",
        "30 s for an engine task to stop",
        30000,
        14.9,
    ),  # measured: the wait with the least room
    "tests/integration/test_engine_leader.py::test_idle_lock_session_is_ended_and_frees_the_lock": Timed(
        "guard",
        "Postgres ends the 1 s idle session; the test waits 10 s for it",
        10000,
        998.6,
    ),  # measured: the wait with the least room
    "tests/integration/test_engine_leader.py::test_leader_steps_down_when_its_lock_connection_dies": Timed(
        "guard",
        "the lock, the step-down and the retake, 10 s each",
        10000,
        215.6,
    ),  # measured: the wait with the least room
    "tests/integration/test_engine_leader.py::test_one_leader_one_standby_then_takeover": Timed(
        "guard",
        "a leader, the takeover and a close, 10 s each; 30 s for the task",
        10000,
        232.9,
    ),  # measured: the wait with the least room
    "tests/integration/test_engine_leader.py::test_standby_warns_when_work_is_overdue_under_another_lock_holder": Timed(
        "guard",
        "the warning and the close, 10 s each",
        10000,
        275.5,
    ),  # measured: the wait with the least room
    "tests/integration/test_engine_lifecycle.py::test_bid_extends_the_deadline_closer_rearms": Timed(
        "race",
        "the close after the bid within 10 s (2 s of it the reset); the bid goes with 1,150-1,200 ms of the 5 s left and took at most 146 ms (7.9x); setup and boot took about 40-90 ms of their 3.8 s",
        10000,
        2117.8,
        plugin=False,
    ),  # measured: the wait for the close after the bid, 2 s of it the reset
    "tests/integration/test_engine_lifecycle.py::test_no_close_at_max_duration": Timed(
        "race",
        "the bid and the closer's check within the 60 s first reset (the start 1 s in the past); B26a",
        60000,
        496.0,
    ),  # junit total time (setup + call), 27 Nov 2026, battery, load 10-15, no coverage (B26a)
    "tests/integration/test_engine_lifecycle.py::test_close_no_bids_no_winner_final_hash_is_genesis": Timed(
        "data", "a deadline in the past"
    ),
    "tests/integration/test_engine_lifecycle.py::test_close_not_due_returns_the_deadline": Timed(
        "guard",
        "a deadline 30 s ahead must not be due yet",
        30000,
        52.0,
    ),  # junit call time
    "tests/integration/test_engine_lifecycle.py::test_every_transition_audited": Timed(
        "guard",
        "start and close within 20 s (10 s before B13a; about 3 s of it planned)",
        20000,
        3100.9,
    ),  # measured: the wait for start and close, about 3 s of it planned
    "tests/integration/test_engine_lifecycle.py::test_start_bids_close_award": Timed(
        "guard",
        "the start within 10 s, the close within 15 s",
        10000,
        2025.7,
    ),  # measured: the wait with the least room
    "tests/integration/test_engine_lifecycle.py::test_phase_soon_past_three_hours": Timed(
        "race",
        "phase.soon must run in the 30 s before the 4 h boundary (the start 4 h − 30 s in the past); B26a",
        30000,
        453.0,
    ),  # junit total time (setup + call), 27 Nov 2026, battery, load 10-15, no coverage (B26a)
    "tests/integration/test_engine_lifecycle.py::test_phase_soon_60s_before_boundary": Timed(
        "guard",
        "phase.soon within 10 s (the boundary 61 s ahead)",
        10000,
        1075.3,
    ),  # measured: the wait with the least room
    "tests/integration/test_engine_lifecycle.py::test_phase_soon_again_after_a_resume_moves_the_boundary": Timed(
        "guard",
        "a boundary 30 s ahead, far beyond the test",
        30000,
        158.0,
    ),  # junit call time
    "tests/integration/test_engine_lifecycle.py::test_phase_soon_once_per_boundary": Timed(
        "guard",
        "phase.soon within 10 s (the boundary 50 s ahead)",
        10000,
        65.8,
    ),  # measured: the wait with the least room
    "tests/integration/test_engine_lifecycle.py::test_start_at_start_at": Timed(
        "data", "start_at 1 s in the past"
    ),
    "tests/integration/test_engine_lifecycle.py::test_start_ignores_min_registrations": Timed(
        "data", "B25a: start_at 5 s in the past (was test_start_runs_a_missed_gate_first)"
    ),
    "tests/integration/test_engine_lifecycle.py::test_start_with_no_registrations": Timed(
        "data", "B25a: start_at 1 s in the past"
    ),
    "tests/integration/test_engine_lifecycle.py::test_sweeper_closes_overdue_drops": Timed(
        "guard",
        "deadlines in the past swept within 5 s",
        5000,
        68.4,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_feed.py::test_feed_reconnects_without_reusing_a_broken_connection": Timed(
        "guard",
        "a new feed connection within 10 s",
        10000,
        153.5,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_feed.py::test_killed_pubsub_connection_resyncs_every_socket": Timed(
        "guard",
        "each socket's resync within 10 s",
        10000,
        87.2,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_feed.py::test_redis_down_past_the_grace_closes_1013": Timed(
        "guard",
        "the 1013 close within 10 s, the feed back within 15 s; Redis at 2 s",
        10000,
        504.5,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_burst_is_coalesced": Timed(
        "scaled",
        "at most one bid message per 200 ms of the measured time (the send loop's, not the receipts: review L-e, a follow-up); the last message within 10 s",
    ),
    "tests/integration/test_gateway_live.py::test_channels_follow_sockets": Timed(
        "guard",
        "the channel dropped within 5 s",
        5000,
        53.3,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_lifecycle_messages_forwarded": Timed(
        "race",
        "the event within 15 s (3 s of it planned); the event 3 s after the drop is made, against the client's connect (under 6 ms) and subscribe (under 56 ms)",
        15000,
        3092.8,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_older_you_is_not_forwarded": Timed(
        "guard",
        "the message within 10 s",
        10000,
        0.1,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_opted_out_bidder_has_phone_mask_null": Timed(
        "guard",
        "the message within 10 s",
        10000,
        82.8,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_ping_pong_server_time_tracks_the_db_clock": Timed(
        "guard",
        "the pong within 10 s",
        10000,
        7.1,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_registered_coalesced_with_the_exact_count": Timed(
        "guard",
        "the exact count within 5 s; the coalescing bound grows with the measured time (from the joins sent, not their receipt: review L-e)",
        5000,
        853.6,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_resub_sends_a_fresh_snapshot_and_unsub_stops": Timed(
        "guard",
        "the messages within 10 s",
        10000,
        57.2,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_snapshot_by_status": Timed(
        "race",
        "the status within 15 s; its bid (through `Stack.bid`) used 58 ms of its 2 s deadline (34x)",
        15000,
        2161.7,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_outsider_gets_the_lobby": Timed(
        "guard",
        "the lobby ticks and the messages within 10 s (a tick waits up to 1 s by design: one a second at most)",
        10000,
        974.9,
    ),  # measured (B21a, DROP_MEASURE_DEADLINES=1 on the gateway files, the owner's make dev up, load 4-8): the wait with the least room. Owed: under a loaded make verify
    "tests/integration/test_gateway_live.py::test_outsider_before_the_start": Timed(
        "race",
        "the start 3 s after the drop is made, against the outsider's connect and subscribe and a join; the lobby within 15 s",
        15000,
        3005.7,
    ),  # measured (B21a, as above): the lobby after the 3 s start, as test_lifecycle_messages_forwarded's. Owed: under a loaded make verify
    "tests/integration/test_gateway_live.py::test_join_then_sub_again_gives_the_room": Timed(
        "guard",
        "the messages within 10 s",
        10000,
        3.9,
    ),  # measured (B21a, as above): the wait with the least room. Owed: under a loaded make verify
    "tests/integration/test_gateway_live.py::test_subscribing_during_a_burst_never_leaves_a_gap": Timed(
        "guard",
        "every client at the last bid within 10 s",
        10000,
        0.5,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_live.py::test_you_goes_only_to_its_owner": Timed(
        "guard",
        "the messages within 10 s",
        10000,
        30.5,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::_closed_with": Timed(
        "guard",
        "the close within 5 s, the pong within 10 s",
        5000,
        53.7,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::test_message_flood_closed_1008": Timed(
        "guard",
        "the close within 10 s",
        10000,
        39.0,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::test_oversized_message_closed_1009": Timed(
        "guard",
        "the close within 10 s",
        10000,
        0.6,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::test_revoked_session_closed_4401": Timed(
        "guard",
        "the pong within 10 s, the close within 5 s",
        5000,
        417.6,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::test_sixth_socket_evicts_the_oldest_4409": Timed(
        "guard",
        "the pong within 10 s, the close within 5 s",
        10000,
        18.7,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::test_slow_reader_closed_1013": Timed(
        "guard",
        "the healthy reader's last message within 120 s, the slow one's close within 30 s",
        120000,
        7052.2,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::test_suspended_user_closed_4401": Timed(
        "guard",
        "the pong within 10 s, the close within 5 s",
        5000,
        455.7,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::test_ticket_from_the_api_is_single_use": Timed(
        "guard",
        "the pong within 10 s",
        10000,
        4.9,
    ),  # measured: the wait with the least room
    "tests/integration/test_gateway_sessions.py::test_uvicorn_logs_no_ticket_and_no_client_ip": Timed(
        "guard",
        "the pong within 10 s",
        10000,
        4.5,
    ),  # measured: the wait with the least room
    "tests/integration/test_invariants.py::_cancel": Timed(
        "server",
        "the cancel route's own lock timeout (LIFECYCLE_LOCK_TIMEOUT_MS), given as the route gives it",
    ),
    "tests/integration/test_invariants.py::test_detects_broken_bid_hash_chain": Timed(
        "data", "moves a bid's time by 1 ms to break the chain"
    ),
    "tests/integration/test_invariants.py::test_detects_close_time_off_the_deadline": Timed(
        "data", "moves a close by 1 s to break the check"
    ),
    "tests/integration/test_invariants.py::_command": Timed(
        "server",
        "B12c: the pause and resume routes' own lock timeout (LIFECYCLE_LOCK_TIMEOUT_MS), given as they give it",
    ),
    "tests/integration/test_invariants.py::test_detects_a_live_deadline_off_the_last_bid": Timed(
        "data", "B12c: moves a LIVE drop's deadline by 1 ms to break the check"
    ),
    "tests/integration/test_invariants.py::test_detects_an_early_close_at_a_stale_deadline": Timed(
        "data", "B12c: moves a close, its deadline and its award 1 s earlier to break the check"
    ),
    "tests/integration/test_invariants.py::test_detects_an_entry_refund_outside_the_old_gates_transaction": Timed(
        "data",
        "B12c: moves the old gate's decision time (1 s later, 30 s earlier) or its refunds (1 s later)",
    ),
    "tests/integration/test_invariants.py::test_spend_counters_agree_with_the_limits_at_addis_midnight": Timed(
        "data", "B12c: moves a registration's time 1 ms back over an Addis midnight to break the check"
    ),
    "tests/integration/test_invariants_b11.py::test_ledger_time_backwards_is_a_warning": Timed(
        "data", "dates a ledger row in the past to break the check"
    ),
    "tests/integration/test_join_api.py::test_join_after_start_at_before_the_engine_starts_it_joins": Timed(
        "data", "start_at 1 s in the past"
    ),
    "tests/integration/test_join_api.py::test_leave_after_start_join_closed": Timed(
        "data", "start_at 1 s in the past"
    ),
    "tests/integration/test_join_tick.py::test_the_tick_write_never_waits_for_a_held_row": Timed(
        "data",
        "a minute's lock_timeout, so only NOWAIT's own error can answer at once; it asserts that error's text, "
        "never a time (B20b, concurrency-clock MINOR 1)",
    ),
    "tests/integration/test_limits_api.py::test_raise_is_pending_then_applies_after_24h": Timed(
        "data", "`now` as a lower bound for a pending time; the raise made due 1 ms in the past"
    ),
    "tests/integration/test_live_ticket_api.py::test_a_ticket_lives_60_s": Timed(
        "scaled",
        "the ticket's expiry between before + 59 s and after + 61 s: read around the request, so slowness only widens it",
    ),
    "tests/integration/test_live_ticket_api.py::test_signed_in_ticket_is_bound_to_the_session": Timed(
        "server", "the ticket store's own 1 s Redis timeout"
    ),
    "tests/integration/test_no_pii_in_logs.py::test_b07_flows_log_no_pii": Timed(
        "guard",
        "the start within 10 s, the close within 15 s",
        15000,
        2089.3,
    ),  # measured: the wait with the least room
    "tests/integration/test_no_pii_in_logs.py::test_b08_flows_log_no_pii": Timed(
        "guard",
        "messages within 10 s, the close within 5 s",
        10000,
        114.7,
    ),  # measured: the wait with the least room
    "tests/integration/test_notifications.py::test_a_send_has_a_hard_timeout": Timed(
        "bound",
        "the 0.2 s send timeout cuts a send that takes 5 s",
        5000,
        200.0,
    ),  # the timeout itself
    "tests/integration/test_notifications.py::test_no_winner_notice": Timed(
        "data", "a drop meant to end with no bid: a slow setup only ends it sooner"
    ),
    "tests/integration/test_outbox_relay.py::test_redis_down_never_delays_closes": Timed(
        "bound",
        "each close's event within 1 s of its deadline (deadlines 1-1.8 s ahead); the closes within 10 s",
        1000,
        100.0,
    ),  # printed: the closes 59-100 ms after their deadlines, the drops made once the engine ticks, 3 runs
    "tests/integration/test_outbox_relay.py::test_redis_down_rows_wait_then_catch_up": Timed(
        "guard",
        "the catch-up within 5 s, the task within 5 s",
        5000,
        75.9,
    ),  # measured: the wait with the least room
    "tests/integration/test_outbox_relay.py::test_relay_publishes_in_id_order_to_channels": Timed(
        "guard",
        "each published message read within 1-2 s",
        1000,
        39.0,
    ),  # junit call time
    "tests/integration/test_rate_limits.py::test_login_in_flight_cap_503_retry_after": Timed(
        "guard",
        "10 s for both logins to be in flight",
        10000,
        7.3,
    ),  # measured: the wait with the least room
    "tests/integration/test_reconcile.py::test_answer_sets_the_next_check": Timed(
        "scaled",
        "next_check_at between before + gap and after + gap: read around the call, so slowness only widens it",
    ),
    "tests/integration/test_reminders.py::test_reminders_on_the_db_clock": Timed(
        "race",
        "the 15-minute reminder created within 1 s of its due time",
        1000,
        50.6,
    ),  # printed: the reminder 39-51 ms after it was due, 2 runs (B10's 1-minute one; B22c moved it to T−15)
    "tests/integration/test_support_api.py::test_admin_list_newest_first_paged": Timed(
        "data", "cases dated in the past"
    ),
    "tests/integration/test_topups_api.py::test_in_flight_cap_503": Timed(
        "guard",
        "5 s for the first request to be in flight",
        5000,
        40.3,
    ),  # measured: the wait with the least room
    "tests/integration/test_wallet_wait.py::_busy_within": Timed(
        "bound",
        "coarse upper 150 / 300 ms against ~1-5 / 50-62 ms; the lower bounds prove the wait",
        300,
        63.0,
    ),  # printed: busy after 58-63 ms at 50 ms (8-11 ms against 150 ms at 0 ms), 4 runs
    "tests/integration/test_wallet_wait.py::_spend": Timed(
        "measures", "measures a spend; `_busy_within` asserts"
    ),
    "tests/integration/test_wallet_wait.py::test_a_free_wallet_is_spent": Timed(
        "data", "calls `_spend` and asserts nothing about its time"
    ),
    "tests/integration/test_wallet_wait.py::test_wallet_wait_is_checked": Timed(
        "data", "calls `_spend` and asserts nothing about its time"
    ),
    "tests/meta/test_verifier_standalone.py::test_runs_isolated_outside_the_repo": Timed(
        "guard",
        "the verifier subprocess gets 60 s",
        60000,
        41.1,
    ),  # measured: the wait with the least room
    "tests/property/test_lobby_props.py::test_lobby_ends_exact": Timed(
        "guard",
        "10 s per example: a hung subscription or build fails instead of hanging (the lobby's own timers are FakeTime)",
        10000,
        43.3,
    ),  # measured (B21a, DROP_MEASURE_DEADLINES=1 on the file alone, the owner's make dev up): the wait with the least room. Owed: under a loaded make verify
    "tests/property/test_hub_props.py::test_snapshot_plus_stream_is_gap_free": Timed(
        "guard",
        "5 s per example: a hung subscription fails instead of hanging",
        5000,
        232.6,
    ),  # measured: the wait with the least room
    "tests/_stack.py::Stack.up": Timed(
        "guard",
        "60 s for a process to answer /healthz (an engine: to log its start): only stops a hang",
        60000,
        6573.0,
    ),  # measured 657 ms for an API process to start (25 Nov, quiet; tests/ingress), listed at 10x
    "tests/unit/adapters/test_b09_review_adapter.py::_request": Timed(
        "guard",
        "a request stamped `now` must be inside the 300 s window",
        300000,
        179.0,
    ),  # junit call time of test_our_request_is_good_for_one_operation_once
    "tests/unit/adapters/test_b09_review_adapter.py::test_our_request_is_good_for_one_operation_once": Timed(
        "data", "a request stamped 301 s in the past"
    ),
    "tests/unit/adapters/test_afromessage.py::_adapter": Timed(
        "guard",
        "B16b: AfroMessage's 1 s timeout over an in-process mock transport (timeouts are raised, not waited)",
        1000,
        5.0,
    ),  # junit call time: every test of the file under 5 ms (30 Nov 2026, load 3.5)
    "tests/unit/adapters/test_afromessage.py::test_an_empty_token_is_refused": Timed(
        "data", "B16b: the constructor refuses before any client exists; nothing waits"
    ),
    "tests/unit/adapters/test_sms_push_adapters.py::_sink_adapter": Timed(
        "guard",
        "the SMS sink's 1 s timeout over an in-process transport",
        1000,
        3.0,
    ),  # junit call time of test_sink_stores_the_message
    "tests/unit/adapters/test_sms_push_adapters.py::test_sink_failures_are_sms_unavailable_without_pii": Timed(
        "guard",
        "the SMS sink's 1 s timeout over a failing in-process transport",
        1000,
        0.1,
    ),  # junit call time
    "tests/unit/adapters/test_telebirr_mock_adapter.py::test_total_timeout": Timed(
        "bound",
        "the 50 ms total timeout cuts a request that takes 5 s",
        5000,
        50.0,
    ),  # the timeout itself
    "tests/unit/live/test_bounded_reads.py::test_a_read_that_never_ends_raises_at_the_bound": Timed(
        "guard",
        "B30: a 60 s guard around a 0 s bound (already past when the read starts) and its cancelled task",
        60000,
        10.0,
    ),  # junit call time (3 Dec 2026, this Mac at load 5-11; a loaded `make verify` owed)
    "tests/unit/live/test_bounded_reads.py::test_the_caller_does_not_wait_for_a_slow_cleanup": Timed(
        "guard",
        "B30: a 60 s guard around a 0 s bound and a cleanup the test releases itself",
        60000,
        10.0,
    ),  # junit call time (3 Dec 2026, this Mac at load 5-11; a loaded `make verify` owed)
    "tests/unit/live/test_bounded_reads.py::test_the_probe_does_not_queue_behind_a_storm_being_served": Timed(
        "data", "B30: a 10 s read bound on a fake clock, compared with it; nothing waits"
    ),
    "tests/unit/live/test_bounded_reads.py::test_the_probe_checks_the_session_path_without_a_permit": Timed(
        "data",
        "B30: a 0 s read timeout on a fake clock, already past while the permits are held: nothing races",
    ),
    "tests/unit/live/test_bounded_reads.py::test_a_statement_timeout_inside_a_read_is_logged_as_a_read_timeout": Timed(
        "guard", "B30: a 60 s guard on a read whose connection raises at once", 60000, 10.0
    ),  # junit call time (3 Dec 2026, this Mac; a loaded `make verify` owed)
    "tests/unit/live/test_bounded_reads.py::test_a_permit_wait_counts_toward_the_bound": Timed(
        "data", "B30: a 0 s read timeout, already past while the only permit is held: nothing races"
    ),
    "tests/unit/live/test_health.py::_probe": Timed(
        "guard",
        "B30: the probe's 12 s bound against fakes that answer at once or wait on an event the test sets",
        12000,
        10.0,
    ),  # junit call time of its callers (3 Dec 2026, this Mac at load 11; a loaded `make verify` owed)
    "tests/unit/live/test_clock_sync.py::test_run_clock_sync_keeps_going_after_a_failed_read": Timed(
        "guard",
        "2 s for the sync loop to stop",
        2000,
        26.8,
    ),  # measured: the wait with the least room
    "tests/unit/live/test_feed.py::FakePubSub.get_message": Timed(
        "data", "a fake's get_message honours the caller's timeout, as redis-py does"
    ),
    "tests/unit/live/test_feed.py::Rig.__init__": Timed(
        "server", "the feed's own 1 s Redis timeout, given to it against a fake whose calls return at once"
    ),
    "tests/unit/live/test_feed.py::_until": Timed(
        "measures", "polls until a condition holds or `within` runs out: each caller is listed"
    ),
    "tests/unit/live/test_feed.py::test_a_dropped_connection_is_never_reused": Timed(
        "guard",
        "`_until`'s 2 s for the fake feed's events",
        2000,
        66.0,
    ),  # junit call time
    "tests/unit/live/test_feed.py::test_a_failed_unsubscribe_tears_the_connection_down": Timed(
        "guard",
        "`_until`'s 2 s for the fake feed's events",
        2000,
        64.0,
    ),  # junit call time
    "tests/unit/live/test_feed.py::test_a_failed_write_tears_the_connection_down": Timed(
        "guard",
        "`_until`'s 2 s for the fake feed's events",
        2000,
        70.0,
    ),  # junit call time
    "tests/unit/live/test_feed.py::test_a_resubscribe_waits_for_its_own_confirmation": Timed(
        "guard",
        "1 s for the resubscription",
        1000,
        1.8,
    ),  # measured: the wait with the least room
    "tests/unit/live/test_feed.py::test_messages_flow_on_a_confirmed_subscription": Timed(
        "guard",
        "`_until`'s 2 s for the fake feed's events",
        2000,
        13.0,
    ),  # junit call time
    "tests/unit/live/test_feed.py::test_no_answer_to_a_ping_is_a_dead_connection": Timed(
        "guard",
        "`_until`'s 2 s for the fake feed's events",
        2000,
        270.0,
    ),  # junit call time
    "tests/unit/test_admin_tokens.py::test_bad_claims_are_refused": Timed(
        "data", "tokens built around `now`: their times are what is refused"
    ),
    "tests/unit/live/test_tickets.py::_store": Timed(
        "server",
        "the ticket store's own 1 s Redis timeout, as the gateway gives it (a fake Redis answers at once)",
    ),
    "tests/unit/test_db_unavailable.py::test_the_connect_timeout_setting": Timed(
        "data", "B12 review: the setting's default and bounds; nothing waits"
    ),
    "tests/unit/test_db_unavailable.py::test_pool_timeout_setting": Timed(
        "data", "B12 D5: the setting's default and bounds; nothing waits"
    ),
    "tests/unit/test_db_unavailable.py::test_the_api_engine_bounds_its_pool_wait": Timed(
        "data", "B12 D5: reads the API engine's pool timeout; nothing waits"
    ),
    "tests/unit/test_db_unavailable.py::test_the_engine_connects_with_the_dialects_reading_of_the_url": Timed(
        "data", "B12 re-reviews: the connect timeout is a value the stand-in connect records; nothing waits"
    ),
    "tests/unit/test_jwt.py::_claims": Timed(
        "guard",
        "a good token's `exp` is `now` + 60 s",
        60000,
        1.0,
    ),  # junit call time of test_rejects_wrong_kid_tamper_and_other_key
    "tests/unit/test_jwt.py::test_rejects_bad_claims": Timed(
        "data", "claims built around `now`: their times are what is refused"
    ),
    "tests/unit/test_ratelimit.py::test_slow_redis_times_out_into_the_fallback": Timed(
        "bound",
        "the 10 ms op timeout cuts a Redis call that takes 10 s",
        10000,
        10.0,
    ),  # the timeout itself
    "tests/unit/test_shared_basics.py::test_engine_leader_loops_survive_an_unreachable_db_and_stop": Timed(
        "guard",
        "5 s for the loops to stop",
        5000,
        0.1,
    ),  # measured: the wait with the least room
    "tests/unit/test_shared_basics.py::test_engine_lock_check_that_hangs_counts_as_lost": Timed(
        "bound",
        "a hanging lock check counts as lost within 1 s (its timeout is 0.1 s)",
        1000,
        102.0,
    ),  # junit call time
    "tests/unit/test_shared_basics.py::test_engine_lock_session_settings": Timed(
        "data", "settings validation, nothing timed"
    ),
    "tests/unit/test_shared_basics.py::test_engine_rearm_floor_and_nothing_armed_after_drain": Timed(
        "bound",
        "the estimate of the DB clock before a tick is the wall clock, within 1 s",
        1000,
        5.0,
    ),  # junit call time
    "tests/unit/test_shared_basics.py::test_send_batch_fits_inside_the_lease": Timed(
        "data", "settings validation, nothing timed"
    ),
    "tests/unit/test_seed_drop.py::test_summary_lines_hold_nothing_personal": Timed(
        "data", "B27b: a fixed datetime and its deadline 280 s later, printed; nothing timed"
    ),
    "tests/unit/test_timing_scan.py::test_finds_every_deadline": Timed(
        "data", "snippets the scanner is tested on"
    ),
    "tests/unit/test_timing_scan.py::test_module_scope_is_its_own_entry": Timed(
        "data", "a snippet the scanner is tested on"
    ),
    "tests/unit/test_worker_queue_shape.py::test_every_cron_job_of_the_worker_is_accepted": Timed(
        "data", "`now` as a job's enqueue time"
    ),
    "tests/unit/test_worker_queue_shape.py::test_round_trips_jobs_and_results": Timed(
        "data", "`now` as a job's enqueue time"
    ),
    "tests/unit/test_worker_schedule.py::test_b10_jobs_registered": Timed(
        "data", "compares computed schedules, nothing timed"
    ),
    "tests/unit/test_worker_schedule.py::test_b22a_jobs_registered": Timed(
        "data", "compares computed schedules, nothing timed"
    ),
    "tests/unit/test_worker_schedule.py::test_waiting_credits_run_every_10_seconds": Timed(
        "data", "compares computed schedules, nothing timed"
    ),
}
