# B30a report — staging's slow pongs and slow reads on the free plan

Branch `task/B30a`, cut from main `bad44d1` (contract 0.13.40, migration head 0024), in worktree `b30a-000b45`.
/pm started it (`/task B30a auto`, chain mode). Plan auto-approved under the owner's standing approval (27 Nov 2026),
`a49fae3`.
- **Documents only:** this report and two runbook rows. No code, migration, contract change, golden file or flag.
- Not pushed, not merged.

**Sources:**
- drop-frontend's run file for 4 Dec 2026 (`docs/tasks/F75/staging-run-2026-12-04.txt` in their repo: F62's live log
  and the request list), and BACKLOG §2's summary of DR-81ZPF's log;
- **the owner's Render logs** (pasted in this session on 5 Dec 2026), for all of 3–4 Dec:
  - the gateway's, unfiltered;
  - the API's;
- the code;
- git's commit times in both repos;
- Render's docs.

**Not collected:** Render's Metrics screenshots, and the gateway's health check path. Neither decides anything below
(§2.5).

**Times:**
- They are UTC.
- The tab's times are as the run file gives them; pong times are when the pong arrived, to the second.
- The tab's clock ran about 0.4–0.5 s behind the servers' (matched socket opens and the token refresh). Add about half
  a second to the tab's times to compare them with Render's.

**Privacy:** nothing below quotes a log line. It gives times, counts, line names and drop codes only. The API's lines
carry user, session and request ids, and none of them is copied here.

## 1. What the run showed, and the answer

**No socket was replaced by the network or the server** in any of the three drops logged on 4 Dec:
- DR-81ZPF, page hidden: 7 sockets. Every close was the app's own: 5 hidden, 1 done.
- DR-6ZJXH and DR-QHTV0, page visible: 3 sockets, every close `done`. The A20's socket lived 10 m 45 s (WAITING →
  LIVE → left), the A17's 8 m 57 s (to the close).
- Tickets were 200 in 130–360 ms, and ticket → open took 0.35–0.6 s.
- All 78 API calls answered 2xx, including the 20 bids.
- The 2 Dec symptoms (opens timing out, no pong at all, 101 then nothing) did not come back.

Two things were slow, as the tab measured them, at different minutes:
- **7 slow pongs** on the A17's socket, in two spells: 20:10:53–20:11:21 and 20:15:52–20:17:07.
- **Three slow read bursts,** 20:14:30–20:14:47.

**The answer:**
1. **The slow pongs were delayed outside the gateway's process, not in it.**
   - The gateway ran B30's code all afternoon: its startup order shows the first probe before serving. It was up
     without a restart from 18:31:40 to 20:43:46: 2 h 12 min, including three drops (about 25 minutes live) with up to
     three signed-in users.
   - In that time it logged **no `live_loop_stalled` at all**. Its 0.5 s ticker never woke 1 s late, in about 15,800
     ticks.
   - A gateway held up for the three pongs over 2 s (2.27–2.86 s) would have logged one within 10 s.
   - **The free plan's 0.1 CPU did not hold the gateway up for 1 s or more** on 4 Dec.
   - Outside the gateway leaves four places, and the logs can't tell them apart:
     - the tab itself (its main thread or its clock);
     - the Mac's network;
     - Cloudflare;
     - Render's side (its proxy or host).
2. **A lead on the tab itself: the Mac was in use.**
   - The tab ran on the same Mac as the Claude sessions.
   - Another task's session (B25e) worked on that Mac from 22:41 to 23:35 EAT. Its local test runs fell between about
     23:00 and 23:20 EAT (20:00–20:20 UTC); their exact times aren't recorded.
   - Its report gives load 3.5–4.7 and 97 % of memory used for those runs, with no times, on battery.
   - On a 12-core, 16 GiB Mac that is about a third of the CPU, and macOS counts cache as used memory. So it shows the
     Mac was working, not that the tab was starved.
   - One of its commits landed at 20:15:44 UTC, 8 s before the second spell. None falls near the first spell: the
     nearest are 23:04:58 and 23:15:44 EAT.
   - A stalled tab would time its pongs and its reads late, at whatever moments it stalls, while both servers see
     nothing. That fits these logs, but so does the path.
3. **The slow reads stay open:** the tab's Mac, the path, or the API's side (its CPU, or the database).
   - The API logged nothing unusual: no error, no warning and no restart between 17:58:59 and 20:46:34.
   - But the API can't time itself: it runs no stall meter and keeps no request times (§2.2).
4. **One shared cause? Possibly: something outside both servers' processes,** either the tab's Mac or the network
   path (Render's proxy included). The logs fit that, but don't prove it for the reads.
   - **It is not the free plan's CPU for the gateway.**
   - For the API, CPU is no longer needed to explain anything, but it isn't ruled out.
5. **The cost was small, and a paid gateway plan wouldn't change the slow pongs.**
   - No socket was replaced. The worst pong, 2.86 s, is under the client's 4 s replace rule.
   - If the delay was on the path, the client's 3 s "stale" rule would have put the bid button off for about 1.1–1.7 s
     at each of the three pongs over 2 s, on a quiet room.
   - If the tab itself was held up, the page froze for about as long instead (§2.3).

## 2. Measurements

### 2.1 Every slow event in the visible drops (criterion 1)
Normal in this run:
- A read: 130–300 ms. The same reads before 20:14 took 137–324 ms, and the 4-read burst at 20:09:30 took 137–274 ms.
- A pong: not logged, since F62 logs only pongs over 1 s. Assumed about 0.15 s.

The tab pinged every 2 s while a followed drop ran. So the A17 socket's visible LIVE spell (20:10:08–20:18:30, about
500 s) sent about 250 pings, and 7 of them (2.8 %) came back over 1 s. The A20's socket (10 bids, 20:05–20:09) had
none over 1 s. Neither did DR-81ZPF (hidden: few pings).

| # | Time (UTC, tab) | What | Size | The tab and the drop then | Gateway line within 10 s | CPU that minute | Verdict |
|---|---|---|---|---|---|---|---|
| P1 | 20:10:53 | pong | 1,308 ms | A17 LIVE; this tab's bid 1 was 40 s before | none | not collected | outside the gateway (same spell as P2) |
| P2 | 20:11:14 | pong | **2,859 ms** | A17 LIVE; 7 s before this tab's bid 2 | **none** | not collected | **outside the gateway**: a hold that long logs `max_ms` ≥ ~1,400 |
| P3 | 20:11:21 | pong | 1,032 ms | this tab's bid 2 POSTed then | none | not collected | outside the gateway (same spell) |
| P4 | 20:15:52 | pong | **2,273 ms** | A17 LIVE, its clock running; no bid by anyone since 20:13:29; no lifecycle event (it closed at 20:18:29); 8 s after a B25e commit on the same Mac | **none** | not collected | **outside the gateway** |
| P5 | 20:15:53 | pong | 1,305 ms | the ping after P4's | none | not collected | outside the gateway (same spell) |
| P6 | 20:16:00 | pong | **2,739 ms** | as P4 | **none** | not collected | **outside the gateway** |
| P7 | 20:17:07 | pong | 1,092 ms | as P4 | none | not collected | outside the gateway (same spell) |
| R1 | 20:14:30.046 | 4 reads at once | 1,086–1,286 ms (wallet and me 1,286; me/drops and drop 1,086) | sitting in the A17 room. 61 s after its last bid, 87 s after the A20 closed. No visibility, network or socket event (drop-frontend's F75 is finding what started the burst). | n/a (the API: no line) | not collected | **open:** the tab's Mac, the path, or the API or database |
| R2 | 20:14:32.952–33.457 | 3 reads | 504, 504, 827 ms | as R1 | n/a (no line) | not collected | open, as R1 |
| R3 | 20:14:46.722 | 3 reads | 485–586 ms | as R1 | n/a (no line) | not collected | open, as R1 |

**Replaced sockets:** none in all three drops (above). The spec's table of replaced sockets is empty.

Other single reads over 450 ms in the run:
- 20:05:00 the token refresh, 468 ms;
- 20:09:23 me/drops, 648 ms (the drops list beside it took 183);
- 20:18:29 the result at the close, 640 ms;
- 20:19:29 the latest bids, 537 ms.

None of them came in a cluster like R1–R3.

### 2.2 How the gateway's log decides the pongs, and why the reads stay open
**The pongs.**
- `StallMeter` (`app/modules/live/health.py`, started in every gateway's lifespan) wakes every 0.5 s, counts a wake-up
  1 s late or more as a stall, and logs `live_loop_stalled` (`stalls`, `max_ms`, `window_s`) at most once per 10 s.
  The first stall after a quiet 10 s logs at once. It runs on the same event loop as every socket.
- A process starved of CPU, paused for garbage collection, or frozen wakes the ticker late too. Concurrency-clock's
  review worked out the bounds:
  - a single hold of H seconds that starts just after a tick logs `late` = H − 0.5;
  - for a delay spread over a saturated loop, the ticker crosses two loop passes to the pong's three (read, receive,
    send), so it sees about two-thirds of the delay.
- So a gateway held up for P2, P4 or P6 (2.3–2.9 s, minus a ~0.15 s round trip) logs `max_ms` of at least about
  1,400, or about 1,600 for a single hold. Both are over the 1 s threshold. None was logged, then or at any time on 4
  Dec.
- That silence assumes the watch task stayed alive. Only a raising `log.warning` could end it, and a crashed task
  shows only at shutdown, suppressed.
- **The pong's own path holds no lock and makes no read.**
  - It runs `ping` → `hub.pong` → the socket's send queue → its sender (`connection.py`, `hub.py`).
  - The pong queues behind the socket's earlier frames, and on a quiet room nothing is ahead of it.
  - The only wait that doesn't hold the loop is uvicorn's `writable` wait, which fills only when the downstream stops
    draining: a cause outside the process. No `live_slow_client_closed` was logged.
- **The time was lost outside the gateway's process.**
- P1, P3, P5 and P7 (1.03–1.31 s) are under the meter's reach on their own. They came in the same two spells as the
  proven three, so the same reading is the simplest for them too.

**The reads (and a correction to plan §3 item 1).**
- The plan read "no pong over 1 s during R1–R3" as "the tab's network and page were fine then". That doesn't hold.
- F62 logs only pongs over 1 s. A delay under ~1 s lifts a pong without logging it. Even a ~1.1 s hold at 20:14:30
  would have logged a pong only if a ping happened to leave in a ~0.25 s window: about a 1-in-8 chance at the 2 s
  cadence.
- So R2 and R3 (+0.35–0.65 s over normal), and very likely R1 (+~1 s), fit a delay in the tab or on the path as well
  as one at the API.
- The API has no stall meter and no request times (`--no-access-log`; nothing in `app/` logs a duration), so its log
  can't tell them apart.

### 2.3 What the slow pongs cost the player
On a quiet room the only frames are pongs: the server sends no heartbeat. drop-frontend's client (`client.ts`:
`onFrame` → `heard` → `armStale`, `LIVE_TIMING.staleAfterMs` 3,000 at the 2 s cadence) marks the drop **stale** after
3 s without a frame. TDD §9 says the same: "the bid button is disabled when the socket has been stale for more than 3
s".

**If the delay was on the path** and the tab's timers ran on time, a pong late by L seconds leaves a gap of about
2 + L − 0.15 s since the frame before it:

| Pong | Gap | "Stale" for about |
|---|---|---|
| P2 (2.86 s) | 4.7 s | 1.7 s |
| P4 (2.27 s) | 4.1 s | 1.1 s |
| P6 (2.74 s) | 4.6 s | 1.6 s |
| P1, P5 (1.31 s) | ≤ 3.2 s | ≤ 0.2 s |
| P3, P7 | under 3 s | not at all |

How solid these estimates are:
- **P4 and P6 are solid on that reading.** Nobody bid in the A17 after 20:13:29, so pongs were the only frames.
- **P2 holds only if no other player's bid came within it.** The A17 had 22 bids, 10 of them this tab's.

**If the tab itself was held up,** its timers were late too: the page froze for about as long instead of showing
"stale". Neither is logged: F62 logs neither the stale state nor the tab's own lag.

The replace rules had headroom: two pings unanswered is about 4 s (1.4× the worst pong), and 6 s of silence is 2×.

### 2.4 Our own work at the slow moments (from the code)
- **The gateway's own periodic work, whatever the drop does:**
  - the probe every 5 s (a Key Value `PING` and one `SELECT 1`);
  - the feed's Key Value ping every 1 s;
  - the clock sample every 10 s;
  - the session recheck every 60 s;
  - the stall ticker every 0.5 s;
  - uvicorn's WebSocket ping every 20 s per socket.

  None of it grows with a drop's phase. Either way, the gateway never stalled (§2.2).
- **The lobby tick.** This tab was registered, so its subs were rooms. Whatever another player's lobby sub did, the
  gateway's loop never stalled, so **the slow pongs don't track the lobby tick.**
- **On the API side:** R1 asked for the same four reads as the fast 20:09:30 burst, so the burst's size alone doesn't
  explain it.
  - The worker's crons run every few seconds all the time, against the shared free database: notifications every 5
    s, the inbox's outbid every 5 s, top-up crediting every 10 s, the forfeit job at second 30.
  - R1 began at second 30, but so did the fast 20:09:30 burst.
  - Nothing in the code is tied to 20:14:30–20:14:47 alone.
- **On the tab's Mac** (from git, not the code):
  - B25e's session worked from 22:41 to 23:35 EAT. From 23:00 on, its commits came at 23:00:43, 23:04:58, 23:15:44,
    23:19:35, 23:21:55 and 23:31:19.
  - Its local test runs fell between about 23:00 and 23:20 EAT:
    - `make check` on `6411b51`;
    - its 154 slow tests on Testcontainers, on `97f7b08`'s code;
    - the final `make check` on `e40a4b0`, around 23:19:35.

    Their exact times aren't recorded. Its two reviews are mostly remote model calls and put little load on the Mac.
  - drop-frontend's sessions committed board files at 23:23–23:35.
  - B25e's report gives load 3.5–4.7 and 97 % of memory used for its runs, with no times, on battery. On a 12-core,
    16 GiB Mac that is about a third of the CPU, and macOS counts cache as used memory. So it shows the Mac was
    working, not that the tab was starved.

### 2.5 Render's side
**The gateway (4 Dec):**
- **Deploys and restarts:**
  - the deploy at 17:09:48, live at 17:10:20;
  - then three stops, each 15 or more minutes after its last socket, **never during a drop**: 17:25:20, 18:31:01 and
    20:43:46. These are Render's free-plan sleep.
  - No `live_stuck` since its start came before any of them, so none was a health-check restart: a `/livez` 503 always
    logs `live_stuck` first.
- **Waking up:** from the stop at 18:31:01, the new process was serving at 18:31:40 (39 s), and the first sockets
  opened at 18:31:51. Our runbook's figure is "about a minute". Neither log shows the visitor's first request.
- **Lines from 18:31:40 to 20:43:46:**
  - only uvicorn's "connection open" lines (59; they carry no address) and the startup lines (`live_feed_up`,
    `live_resync`);
  - nothing else from the live module, in particular:
    - B30's lines: `live_loop_stalled`, `live_probe_failed` / `_recovered`, `live_stuck`, `live_read_timeout`;
    - `live_slow_client_closed`;
    - `live_feed_error` / `_down` / `_lost`;
    - `live_clock_sync_failed`;
    - `live_snapshot_failed`, `live_lobby_read_failed`, `live_recount_failed`;
    - `live_ticket_redeem_failed`, `live_ticket_redis_unavailable`;
    - `live_session_check_failed`, `live_sessions_ended`, `live_sub_failed`.
- **Socket opens, 20:05–20:20:** 16 in all, 2 of them this tab's (20:09:34 and 20:19:21). The other 14 came from other
  devices: the API's log shows three users active then.
  - Their causes are unknown: a phone that locks its screen closes its socket 30 s later and opens a new one on unlock,
    and moving between screens opens sockets too.
  - Two opened near the spells: at 20:11:29 (8 s after P3) and 20:16:04 (about 4 s after P6, in server time). If those
    were replacements caused by the same delay, the delay was somewhere the devices share (Cloudflare or Render's
    side), not the tab or its Mac. Only their logs could tell.
- **B30's code on the gateway:** in the 3 Dec 20:40 deploy and all three 4 Dec starts, `live_feed_up` comes before
  "Application startup complete". That is B30's first probe waiting for the feed before serving; before B30 the
  lifespan served straight after starting the feed. The 3 Dec 13:00 deploy shows the older order.

**The API (4 Dec):**
- up from 17:58:59 to 20:46:34 with no restart;
- in the window, only `auth.refresh` lines, from three users: 19:46–20:28;
- nothing at 20:13–20:16;
- no warning or error all afternoon.

**Not collected, and why that is enough:**
- **Metrics.** For the gateway, the stall meter's 0.5 s ticks are a finer test of its CPU than a minute's average. For
  the API, a minute's average can't time a 1 s hold either.
- **The health check path.** It is likely `/livez`, inferred, not confirmed: the 3 Dec 12:59 gateway deploy, still
  pre-B30 code, "Timed Out" after 15 minutes. That fits Render checking `/livez` on a build without it, which is the
  order B30's runbook note warns about. B30's code went live at 20:40 the same day. The owner's one look at the
  gateway's **Settings** still closes BACKLOG §3's row.
- **Render's HTTP request logs** would give the API's own time per request, but they need a Pro workspace
  (render.com/docs/logging).

## 3. B30 report §4's candidates, ranked again (criterion 2)

| B30 §4 | Candidate | Now |
|---|---|---|
| 4 | Render's proxy, Cloudflare, or the network | **Still in for both symptoms:** the slow pongs were outside the gateway (§2.2), and this is one of the places outside it. It can't be told apart from the tab itself (new, below). |
| — | The tab itself (new) | **Still in for both symptoms, with a weak lead:** the Mac was running another task's tests in the same 20 minutes, exact times unknown (§2.4). Their load (3.5–4.7 on 12 cores, no times) shows it was working, not that the tab was starved. A stalled tab would time its pongs and its reads late while both servers see nothing, but so would the path. |
| 1 | The free plan's 0.1 CPU | **Ruled out for the gateway at 1 s and above** on 4 Dec: no `live_loop_stalled` in 2 h 12 min of uptime with three drops. Under 1 s isn't measured. **Open for the API** (no meter), but no longer needed to explain anything. |
| 2 | The stuck read | **Ruled out.** No `live_read_timeout` or `live_snapshot_failed`, and every `sub` answered (no `snapshot-wait` or `silent` close). |
| 3 | Sleep after 15 min idle | **Ruled out during drops.** Socket traffic kept the gateway awake, and its three stops on 4 Dec all came between sessions. But it costs the first visitor after a quiet 15 minutes up to about a minute (39 s from stop to serving on 4 Dec, §2.5). |
| 5 | The hub's slow-client close | **Ruled out.** No `live_slow_client_closed`, and no `server-close` in the tab's logs. |
| 6 | The chain behind the 17 s frozen clock | **Not seen on 4 Dec.** No replace means no chain. It stays a 2 Dec guess that didn't reproduce. |

## 4. The reviews' residuals and K (criterion 3)
- **Draining the idle pool at the first dead connection** (concurrency MINOR 2, MINOR 4's residual): **not seen.**
  - No `live_probe_failed` from 18:31:40 to 20:43:46. The probe ran every 5 s, about 1,580 checks, and the first
    failure of any spell is logged at once.
  - The pool is FIFO with a pre-ping (`app/shared/db.py`), so the probe cycles through the idle connections and would
    have failed on a dead one.
  - The faster samplers logged nothing either: the feed's 1 s ping and the 10 s clock sample. So no Key Value outage
    over about 1 s and no database outage over about 5 s reached the gateway, and no socket's read, ticket redemption
    or feed hit one.
  - The shutdowns at 17:25:20 and 20:43:46 took about 0.1 s ("Shutting down" → "Finished server process"), so no dead
    idle connections were closed one by one there.
  - The row stays in BACKLOG §4 for its own task, after the demo (D2).
- **The probe against a connect storm on 0.1 CPU** (security NIT 3): **not exercised.**
  - No storm happened: a handful of sockets is no storm.
  - There was no `live_stuck`, and no restart while players were on. Every stop was the idle sleep.
  - The load-side half stays with K.
- **K** (`make load SCENARIO=k` after B30): **stays owed** in BACKLOG §3, for two reasons:
  - its harness row is open: §4 No task yet, the load viewers on session tickets (spectator tickets answer 401 since
    B21a);
  - the owner's rule allows no long runs for now.

  Before the pilot.

## 5. Recommendations (criterion 4)
**Now, on the free plan:**
1. **No code change for the pongs or the reads.**
   - Evidence: no socket was replaced, no request failed (§1), and the gateway never stalled (§2.2).
   - Who: nobody.
2. **uvicorn's WebSocket ping: keep the defaults** (every 20 s, 20 s to answer; `tools/render_launch.py` sets none, and
   uvicorn 0.54's sans-I/O protocol applies them).
   - Evidence: the worst delay seen was 2.9 s, far inside 20 s.
   - On staging, with no nginx in front, uvicorn's ping is the only check that ends a socket whose phone vanished.
   - In production it is also what keeps nginx's 60 s read timeout from cutting idle sockets
     (`infra/deploy/nginx/drop/proxy_live.conf`). Keep the interval well under 60 s.
   - Who: nobody.
3. **A note for drop-frontend's PM (their call), before the demo.** /pm relays it.
   - 4 Dec's slow pongs were delayed outside the gateway: in the tester's tab, or on the path. A paid plan won't
     remove either.
   - The only client rule they could reach is 3 s without a frame → "stale" (§2.3). The replace rules had 1.4–2×
     headroom.
   - Options for them:
     - **Log the tab's own lag** beside slow pongs: a 0.5 s timer-drift meter like the gateway's, or a long-task
       observer. Time round trips with `performance.now()`, not `Date.now()`. This is what tells the tab apart from
       the path next time.
     - **Log the stale state in F62,** so it is measured instead of estimated.
     - **Run the next staging drop on a quiet machine** (no test runs on it) or a phone, with `?livelog=1` on every
       tester's device and one tester on a second network. Then other players' reconnects get causes and the hop can
       be told apart.
     - **If they think the stale rule too tight,** propose a wider one. Widening it loosens TDD §9's 3 s, so it is
       the owner's call. drop-backend amends TDD §9 if the owner agrees.
4. **A small code task (BACKLOG §4, new row): the API's own timing,** so a next measurement can split the API from the
   players' side. Today it can't (§2.2). No ids, query or IP in either line:
   - the gateway's loop-stall meter (`run_loop_watch`) in the API process too;
   - a slow-request line: route template, status and ms, for a request over 1 s;
   - optionally, the stall threshold from 1 s to 0.5 s in both processes, for the sub-second spells.

   With B12a's metrics, before the pilot; sooner only if the owner wants the reads settled.
5. **The runbook** says what the measurement showed. Done here (§6).
   - "The live room shows offline": a stall line means the gateway itself, so check its CPU first. Slow pongs with no
     stall line are outside the gateway, so don't restart.
   - "The live room drops after a quiet spell": how the sleep shows in the log, and how long waking takes.

**Later, the owner's:**
6. **The plan.** On 4 Dec the free plan's CPU was not the problem: the gateway never stalled. So `0.5c-512mb` would not
   have changed the three pongs over 2 s.
   - What paid buys before a demo is **no sleep.** A free service stops after 15 minutes without traffic, and whoever
     comes next waits up to about a minute for it: three stops on 4 Dec, always between sessions, and 39 s from stop to
     serving. Both the gateway and the API sleep.
   - It also buys headroom for more players. That is untested: K is owed.
   - When the runbook's and render.yaml's "before a demo" upgrades apply is the owner's call. The owner said no gateway
     upgrade for now (3 Dec 2026). The texts are left as they are (plan §10 note 1).

**Decided at this task, from its evidence:**
- **The loopback WebSocket self-check** (BACKLOG §4 B30a): **not built now.** No "101 then nothing" and no stuck spell
  on 4 Dec: every socket opened 0.35–0.6 s after its ticket. It stays at "the next occurrence".
- **`LOBBY_TICK_MS` as a setting:** **not triggered.** No stall, so nothing to track (§2.4). The row goes back to "the
  next task that changes the gateway's settings".

## 6. Criteria ↔ evidence, runs, deviations, reviews

| # | Criterion | Evidence |
|---|---|---|
| 1 | Every slow event in the visible drops in one table; replaced sockets counted | §2.1 (CPU column: not collected, §2.5 says why) |
| 2 | Each B30 §4 candidate confirmed, ruled out or open | §3 |
| 3 | MINOR 2 and NIT 3 measured or not seen; K owed with its reason | §4 |
| 4 | Each recommendation: evidence, who, before what | §5 |
| 5 | No ticket, token, phone number, handle, IP address or raw line in the repo | Runs, below |
| 6 | The runbook row | `docs/runbooks/render-staging.md`: the "live room shows offline" row and the "drops after a quiet spell" row above it |
| 7 | `make check` | Runs, below |

**Runs.** This Mac was on battery (17 %) at load 3.3, with 16 GiB of disk free. None of these is a timing run.
- **`make check`,** on the working tree with the review's fixes: ruff clean, 1,074 files formatted, mypy on the
  changed files clean, import-linter 6 kept / 0 broken. **5,099 passed, 1 skipped,** 0 failed (98 s).
- **`make gate DRY=1`:** 3 changed paths; **0 of 191 slow files**; "no perf path changed". So `make gate` would add
  nothing over `make check`, and there is no §3 row.
- **Privacy grep over the plan, the report and the runbook diff:** nothing found. It looked for UUID-shaped ids from
  the logs, `+251`, `ticket=`, dotted IP addresses, `eyJ`, `session_id`, `user_id`, `request_id` and Render instance
  ids.
- **Not run:** `make gate`, `make perf` and `make verify` (the owner's rule of 27 Nov 2026; nothing for them to select
  here), and K (§4).

**Deviations and corrections:**
- **Plan §3 item 1 was wrong.** Pongs under 1 s don't show that the tab's network or page was fine (§2.2), so the reads
  stay open.
- **Plan §3 item 2's figure:** `max_ms` ≥ ~2,000 is corrected to ≥ ~1,400 (≥ ~1,600 for a single hold), per
  concurrency-clock's MINOR 2. The verdict is unchanged.
- **Plan §3's places outside the gateway** missed the tab itself (concurrency-clock's MAJOR 1). It is added, with the
  Mac's use by another task as a weak lead (§2.4).
- **Not collected:** Metrics and the health check path (§2.5), so criterion 1's CPU column is empty.
- **The runbook:** the plan named one row. The sleep went into the "quiet spell" row above it, instead of the
  "offline" row (review NIT 12).

### Reviews
**concurrency-clock**, read-only, on the report and the runbook diff before these fixes (no tests run): 0 BLOCKER,
1 MAJOR, 5 MINOR, 6 NIT. All fixed in the report commit.

**Re-read** by concurrency-clock, read-only on the fixed working tree: **all 12 closed.** It raised one new MINOR and
4 NITs, all fixed in the report commit. Its final check is in the next paragraph.
- **New MINOR:** the tab lead overclaimed.
  - Load 3.5–4.7 on a 12-core Mac is about a third of its CPU, and macOS counts cache as used memory.
  - B25e's runs fell in about 23:00–23:20 EAT (not 22:50–23:32), with no exact times.
  - "That is exactly what these logs show" ignored that the path fits too.
  - No B25e commit falls near the first spell.

  **Fixed:** "the Mac was in use", a weak lead, "that fits these logs, but so does the path", B25e's run window and
  the first spell stated (§1 item 2, §2.4, §3), and the same tone in §7 and §8.
- **NITs, fixed:**
  - "outside both servers' processes" (§1 item 4);
  - "a paid gateway plan wouldn't change the slow pongs" (§1 item 5);
  - §2.2's two-thirds sentence;
  - "our runbook's figure" (§2.5).

**Final check** by concurrency-clock: **all closed**, no BLOCKER, MAJOR or MINOR open. Its two optional NITs were
applied:
- "in the same 20 minutes, exact times unknown" in place of "at the time" and "then" (§3, 7.1, §8);
- §8's "Where" line made consistent, with the slow screen loads named as still unexplained.
- **MAJOR 1:** "the network path" left out the tab itself, which times its own pongs (`client.ts`'s
  `Date.now() - message.t0`). **Fixed:**
  - "outside the gateway's process", with four places named (§1, §2.2, §3, the runbook);
  - the stale estimate made conditional (§2.3);
  - the tab-lag meter and `performance.now()` added to the note for drop-frontend (§5 item 3).

  This session added the Mac's use by B25e's runs as a lead (§2.4). The re-read toned it down to a weak lead.
- **MINOR 2:** the `max_ms` bound. **Fixed** (§2.2, §6).
- **MINOR 3:** the "no blip" claim was too broad, and the line list incomplete. **Fixed:** worded as outages over about
  1 s (Key Value) and 5 s (database), with the faster samplers and their lines (§2.5, §4).
- **MINOR 4:** rec 2's nginx reason was backwards. **Fixed:** uvicorn's ping keeps nginx's 60 s read timeout from
  cutting idle sockets.
- **MINOR 5:** the runbook's "a paid instance would help" was too broad. **Fixed:** check Metrics' CPU for that
  minute; at the 0.1 limit paid helps, otherwise a code task.
- **MINOR 6:** "40–50 s" wasn't measured from a visitor's request. **Fixed:** "up to about a minute", with 39 s from
  stop to serving.
- **NITs 7–12, fixed:**
  - "2 h 12 min of uptime, including three drops";
  - the pong queues behind earlier frames;
  - "not for 1 s or more";
  - the watch task's liveness;
  - "not exercised";
  - the runbook row: where slow pongs are seen, the sleep moved to the "quiet spell" row, and "no `live_stuck` since
    its start, and no deploy in Events".
- **Confirmed by the review:**
  - the core inference;
  - the startup order as proof of B30's code;
  - the uvicorn defaults on the sans-I/O protocol;
  - no contradiction with `/livez`.

security-privacy: not run. Nothing is quoted (criterion 5), as plan §8 says.

## 7. Board changes for the merge (for /pm's board commit)

This is the project-lead's close (`close B30a`, text only; it edited no file), with this session's changes after the
review:
- the wording "outside the gateway (the tester's tab or the network path)" in place of "the network path";
- "up to about a minute" in place of "40–50 s";
- the tab-lag option in E10;
- E11 dropped, since concurrency-clock re-read its fixes (§6).

How to apply it:
- Write B30a's merge sha for `<merge>`.
- BACKLOG line numbers are main `bad44d1`'s (2,706 lines), and each edit also quotes its old text.
- Apply the edits bottom-up.
- The branch touches neither BACKLOG, README nor B30a's spec.

```
BACKLOG: +3 rows (§2 drop-frontend: B30a's note on the 3 s "stale" rule and the tab's own lag; §4 ### B12a the API's
  own timing; §4 No task yet "paid before a demo" vs "for now", the owner's call), 4 moved (### B30a → No task yet
  with B30a's verdicts: the idle-pool drain, LOBBY_TICK_MS, the loopback self-check; No task yet → a new ### B32:
  `closed` with the winner's bids and spend, B32 criterion 1), 4 amended in place (§3 B30 staging row: deployed,
  /livez likely but not confirmed, closes at the owner's look at Settings; §3 K row: staging didn't test the storm;
  §1 B30 row's two "§4 B30a" pointers), 2 ticked (§2 the socket log; §4 ### B30a the storm probe's staging half),
  3 removed (§3 B31's staging row and §4 No task yet's ingress and socket's-order rows, all ticked at B25e's close,
  "remove at the next close"), §1 row: no (concurrency-clock re-read its fixes), §3: none new (docs only; make gate
  DRY=1 picks no slow test and no perf path)
NEW TASKS: none (no BLOCKER or MAJOR open; nothing touches money, locking, clock or security; the API's own timing
  is S and folds into B12a, or into B28b's plan gate if the owner wants the reads settled sooner)
```

### 7.1 B30a's spec: the Done line

`docs/tasks/B30a/spec.md` keeps its Status (lines 3–4) and the owner's paragraph (lines 5–7). Insert after line 7
("…whatever this task recommends for now must work on the free plan."), before `**Depends on:** B30 (merged
`de36489`).`:
```
Done: merged into main `<merge>` (5 Dec 2026). Measured from drop-frontend's two 4 Dec room logs and the owner's
Render logs for 3–4 Dec (the gateway's unfiltered, the API's; Metrics and the health check path not collected). No
socket was replaced by the network or the server. The 7 slow pongs (1.0–2.9 s) were delayed outside the gateway, not
in it: no `live_loop_stalled` in 2 h 12 min of uptime through three drops, so the free plan's 0.1 CPU did not hold it
up for 1 s or more. Outside it: the tab itself (its Mac was running another task's tests in the same 20 minutes,
exact times unknown: a weak lead, not proof) or the network path; the logs can't tell which. The slow reads (1.1–1.3 s,
20:14:30Z) stay open (the tab's Mac, the path, or the API's side; the API can't time itself). No code change:
uvicorn's WebSocket ping keeps its defaults; the runbook's "live room shows offline" and "drops after a quiet spell"
rows say what the measurement showed. The reviews' residuals were not seen on staging and stay in BACKLOG §4 (plan
D2); K stays owed (§3); the API's own timing is a new §4 row (B12a); a note on the 3 s "stale" rule and the tab's own
lag went to drop-frontend (§2). No contract, migration, golden file or flag.
```
No Parked line.

### 7.2 BACKLOG edits (bottom-up)

**E1. §4 No task yet: insert after line 2664.** That is the row "Render's edge caching for the API stays off…", which
ends "…— the owner, before Render's edge caching is turned on". Insert before the `_route_path` row:
```
- [ ] "Paid before a demo" vs the owner's "for now": render.yaml's comments (the API and the gateway "→ 0.5c-512mb
  ($7/month) before a demo") and render-staging.md's "From free to paid" ("Before a demo": the API, the gateway, Key
  Value) say to upgrade before a demo; the owner said no gateway upgrade for now (3 Dec 2026). B30a's evidence: the
  free CPU didn't cause 4 Dec's slow pongs (no stall in 2 h 12 min, three drops), so paid buys no sleep (a free
  service stops after 15 idle minutes and the next visitor waits up to about a minute: three stops on 4 Dec, between
  sessions, 39 s from stop to serving; the API sleeps too) and untested headroom (K, §3), not faster pongs — B30a plan
  §10 note 1, report §5 item 6 — the owner's call before the demo; then the next task that touches render.yaml aligns
  both texts with it
```

**E2. §4 No task yet: remove lines 2657–2659.** E6 moves this row under the new ### B32 heading. Old:
```
- [ ] `closed` carrying the winner's bids and spend, so live viewers skip the result read: not taken at B31's scope
  (B31 shares an ended drop's `/result`; the viewer's own outcome is already on the client) — drop-frontend's cost
  proposal 4, B31 spec — if the close's result reads still show in measurements
```

**E3. §4 No task yet: insert after line 2543.** That is the row "The gateway's recheck answers by session id…", which
ends "…`app/modules/auth/sessions.py` (no spec names it today)". Insert before "Hunt B23d's slow-run hang":
```
- [ ] Drain the gateway's idle pool at the first dead connection, so a pool of dead connections (up to 10 on staging)
  no longer keeps the probe failing about a minute (now about 8 s each: 5 s ping, 2 s close, 1 s retry) and shutdown
  no longer closes them one by one at 5 s each (a stuck gateway's restart may meet Render's 30 s SIGKILL); how is
  that task's plan — B30 concurrency-clock MINOR 2 (partly fixed in `ecc97a1`) and MINOR 4's residual, report §6.
  Not seen on staging (B30a report §4: no `live_probe_failed` in 2 h 12 min, about 1,580 probes; the 4 Dec shutdowns
  took about 0.1 s) — its own task after the demo, before the pilot (B30a plan D2), or B12g's plan if it takes the
  gateway's engine (`app/entrypoints/gateway.py`) with the API's; before the demo only if a `live_probe_failed` spell
  shows during a drop
- [ ] `LOBBY_TICK_MS` as a setting (`GATEWAY_LOBBY_TICK_MS`; a module constant now). Its trigger (the next task that
  changes the gateway's settings) fired in B30, which didn't take it: not on the stuck path (B30 plan §2). B30a found
  nothing for it to fix (no `live_loop_stalled` on 4 Dec, report §2.4) — B21a report §8 — the next task that changes
  the gateway's settings
- [ ] A loopback WebSocket self-check in the gateway's probe (open `ws://127.0.0.1:$PORT/v1/live` with no ticket,
  expect 4401 within 2 s), so `/livez` covers uvicorn's WS path and, partly, a starved loop; it can't see Render's
  proxy. S–M (~1.5–2 h: the port, a direct `websockets` client dependency, tests). Not built at B30a (report §5): no
  "101 then nothing" and no stuck spell on 4 Dec, every socket open 0.35–0.6 s after its ticket — B30 follow-up (3 Dec
  2026), B30a spec — the next occurrence (the runbook's "live room shows offline" row captures it before a restart)
```

**E4. §4 No task yet: remove lines 2402–2410.** These are the two rows B25e ticked (B25e merged `01d1d37`; "remove at
the next close"):
- the row starting `- [x] The contract's ingress paragraph (`contracts/openapi.yaml`, "The ingress in front of the
  API answers some`;
- the row starting `- [x] The socket's order after `sub`, in words (`contracts/ws-events.schema.json`, the top
  description) —`, which ends `  next close)`.

Line 2411 ("- [ ] A shared helper module for the settings tests…") stays.

**E5. §4 ### B12a: insert after line 2167** ("  (assumed; before the pilot at the latest)"), before the blank line and
`### B12b`:
```
- [ ] The API's own timing, so a next staging measurement can split the API from the players' side (B30a couldn't:
  the API runs no stall meter and logs no request time, `--no-access-log`): (1) the gateway's loop-stall meter
  (`run_loop_watch`, `app/modules/live/health.py`, already in `live`'s interface) in the API's lifespan too; (2) a
  slow-request line for a request over 1 s: the route template, the status and the ms, never an id, a query or an IP;
  (3) optionally `STALL_MS` 1 s → 0.5 s in both processes, for sub-second spells. S; the middleware is on the HTTP
  stack, so `make perf AB=main` — B30a report §2.2, §5 item 4 — with B12a's metrics, before the pilot; sooner only if
  the owner wants 4 Dec's slow reads settled (then B28b's plan gate may take it: the same `api.py` middleware stack)
```

**E6. §4: replace lines 2106–2125** with the text below.
- **Old:** the heading `### B30a (B30's part B: measure on staging, then recommend)`, a blank line, then four rows:
  - "Drain the gateway's idle pool…" (2108–2112);
  - "The probe against a connect storm…" (2113–2115);
  - "`LOBBY_TICK_MS` as a setting…" (2116–2119);
  - "A loopback WebSocket self-check…" (2120–2125, ending "…at B30a with its measurements, or at the next
    occurrence").
- **Stays:** line 2126 (blank) and `### B12a`.
- **New:**
```
### B30a (done: its three open rows moved to No task yet; remove this heading and its ticked row at the next close)

- [x] The probe against a connect storm on the free plan's 0.1 CPU: whether a reconnect burst ever reaches
  `live_stuck` (Render restarting a busy gateway) despite `storm_served` — B30 security-privacy NIT 3,
  concurrency-clock MINOR 3, report §6 — **B30a** (staging's half, 4 Dec 2026: not exercised, a handful of sockets is
  no storm; no `live_stuck`, no restart while players were on, every stop the free plan's idle sleep; the load half
  is §3's K row; remove at the next close)

### B32

- [ ] `closed` carrying the winner's bids and spend, so live viewers skip the result read: not taken at B31's scope
  (B31 shares an ended drop's `/result`; the viewer's own outcome is already on the client) — drop-frontend's cost
  proposal 4, B31 spec — B32 criterion 1 (`closed`'s optional `winnerBidsUsed`, `winnerSpentSantim`; request 026);
  moved from No task yet at B30a's close
```

**E7. §3 K row, line 1763.** Old:
```
  AC power, alone (`tools/heavy.py`) — B30 report §6, B30a — before the pilot
```
New:
```
  AC power, alone (`tools/heavy.py`). Staging didn't test it: B30a saw no `live_stuck` and no restart with up to three
  players on 4 Dec, and a handful of sockets is no storm — B30 report §6, B30a report §4 — before the pilot
```

**E8. §3: remove lines 1674–1680.** This is the row B25e ticked (B31 merged `589980a`; "remove at the next close"). It
runs from `- [x] **B31, at its staging deploy** (**done 4 Dec 2026:** /pm saw `s-maxage=5`, `cf-cache-status:
DYNAMIC` and` to `  B30 redeploy — B31 report §6 — closes at the owner's check`. Line 1681 (B25d's staging row) stays.

**E9. §3 B30 staging row (1666–1673): replace its last two lines, 1672–1673. Don't tick it.** Old:
```
  checklist's `/livez` and `/readyz` lines — render-staging.md's B30 note, security-privacy NIT 4 — before B30a and a
  demo on Render; closes at the owner's deploy
```
New:
```
  checklist's `/livez` and `/readyz` lines — render-staging.md's B30 note, security-privacy NIT 4 — before a demo on
  Render. **Deployed** (B30a report §2.5, the owner's Render logs): B30's startup order (`live_feed_up` before
  "Application startup complete") in the 3 Dec 20:40 deploy and every 4 Dec start. The health check path is likely
  `/livez` (inferred: the 3 Dec 12:59 deploy, still pre-B30 code, "Timed Out" after 15 minutes, as the order above
  warns), not confirmed — closes at the owner's one look at the gateway's **Settings** → Health Check Path
```

**E10. §2 socket-log row (656–678): tick it, then add one row after it.**

Line 656:
- old: `- [ ] drop-frontend: the live client's socket log for one live drop on staging after B30's deploy: each replaced`
- new: `- [x] drop-frontend: the live client's socket log for one live drop on staging after B30's deploy: each replaced`

Line 678. Old:
```
  CPU): one shared cause or capacity — enough for B30a's plan; their wasted Home ticket is theirs
```
New:
```
  CPU): one shared cause or capacity — enough for B30a's plan; their wasted Home ticket is theirs. **Done: B30a**
  (both logs used, report §1–§2; whether pongs kept arriving during the 2 Dec stuck spell: not kept, F62 came after
  2 Dec; remove at the next close)
```

Then insert after it, before "- [ ] Ethio Telecom accepts the proposal and the demo…" (line 679):
```
- [ ] drop-frontend (their call; /pm relays B30a report §5 item 3 at the merge): 4 Dec's slow pongs (1.0–2.9 s) were
  delayed outside the gateway (in the tester's tab, or on the network path; the logs can't tell which), so a
  paid plan won't remove them. The only client rule they could reach is 3 s without a frame → "stale" (the bid button
  off, "reconnecting"): about 1–2 s, three times in 8 minutes on a quiet room, if the delay was on the path (if the
  tab itself stalled, the page froze instead); the replace rules had 1.4–2× headroom. Options: log the tab's own lag
  beside slow pongs (a 0.5 s timer-drift meter or a long-task observer; round trips by `performance.now()`); log the
  stale state in F62; the next staging drop on a quiet machine or a phone, with `?livelog=1` on every tester's device
  and one tester on a second network; a wider stale window if they propose one. Widening loosens TDD §9's 3 s: the
  owner's call, and drop-backend amends TDD §9 if the owner agrees — B30a report §2.3, §5 item 3 — before the demo
```

**E11. §1 B30 row: update two pointers.**

Line 526:
- old: `  s per dead idle connection; draining the pool at the first dead one: §4 B30a); MINOR 4's residual (dead idle`
- new: `  s per dead idle connection; draining the pool at the first dead one: §4 No task yet); MINOR 4's residual (dead
  idle` (keep it one line if it fits; the wrap doesn't matter)

Line 529. Old:
```
  staging, nginx denies them in production: no change); NIT 3 (the probe against a storm on 0.1 CPU: §4 B30a).
```
New:
```
  staging, nginx denies them in production: no change); NIT 3 (the probe against a storm on 0.1 CPU: not exercised
  on staging by B30a; its load half is §3's K row).
```

### 7.3 README "## Next up" (replace the whole section, lines 22–75 of main `bad44d1`, up to `## Parked`)

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 5 Dec 2026, main `<merge>` (contract 0.13.40, migration head 0024; 0025 kept for B12e). B30a merged: in the
4 Dec staging drops no socket was dropped by the network or the server; the slow pongs (1–3 s) were delayed outside
the gateway (the tester's tab or the network), not by the free gateway's CPU, so a paid plan wouldn't remove
them; the slow API reads stay unexplained (the API can't time itself yet). No code change. Staging: on Render since
1 Dec (B28), redeployed 4 Dec with everything up to B28a. M1 built: your AfroMessage test send left (B16b). M2: V14 /
F11 builds on B26c. M3: B23f (the photo). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B28b](B28b/spec.md) — a request-body cap in the app where no nginx stands (Render staging): 413 over
  16 KiB (public) / 64 KiB (admin) (S–M, ~1–1.5 h + `make perf AB=main`, owed). A security MAJOR on staging, before a
  demo with anyone outside the team; B32 waits on your go.
- **Then:** [B32](B32/spec.md) — the close and the cancel on the socket with no read per player (drop-frontend's 026,
  F75; additive contract; M, or L split at its plan gate; perf: engine and gateway), once you say go;
  [B21j](B21j/spec.md) — the leave's in-progress rule, after your D1 and the quiet slot's perf; [B12h](B12h/spec.md) —
  503s in the contract, after B21j. Each contract change takes the next free patch (0.13.41 the first).
- **Alongside, own session:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks (S–M, ~1–1.5 h; its
  `make gate` in the quiet slot). No file, contract or migration shared with B28b.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — needs your go for every
  perf test (0025); [B12f](B12f/spec.md) after it; [B12g](B12g/spec.md) — the timeout value, perf if it lands in
  `api.py`; [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
- **Your asks:** (1) Render → `drop-staging-gateway` → Settings: is the Health Check Path `/livez`? (closes B30's
  staging row). (2) Your go for B32 (drop-frontend's F75 waits). (3) B25e on staging: push main, Blueprint sync,
  `drop-staging-admin` → Deploy latest commit, re-import Postman, one drop 6 minutes out. (4) The 4 Dec redeploy's
  checks: B31a's postpone check, the invariants once, and did 0024's pre-check and the 6–8-phase query run? (5) B21j's
  D1. (6) A quiet slot when you choose: `make gate DIFF=c6e974d..<main's head>` (`EXTRA=` the 7 fixture files), then
  `make perf AB=788b43c`. Later, no rush: when "paid before a demo" (render.yaml, the runbook) applies: B30a found it
  buys no wake-up of up to a minute after 15 idle minutes and headroom, not faster pongs (BACKLOG §4); the call-desk
  number; where DROP's media lives → B23f; the rest in BACKLOG §2–§3.
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c, B27c, B12c, B12d, B16g, B31a, B28a and B25e, perf
  B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b, B25, B25a, B30, B31, B31a, B25d, B25e, B12c's two `_due_now` tests
  and B12d's `check_all` perf tests, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`;
  hosted phone demo: B16b's am/om sends; staging: the smoke checklist (B28), asks (1), (3) and (4), the day-30
  Postgres, 0017, 0020–0024 (`MEDIA_HOST` placeholder), break count; paid production: B20e, KYC,
  `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee (with B30's K), B18a's MINORs 3/4; launch: B12 (S3, S4 →
  B12f, S2, K), B16b's M1 share, the gate's old-row code (B25a), the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: B30a's note on the 3 s "stale" rule and the tab's own lag (their call; a wider
  window is yours, then TDD §9), their sync of 0.13.39 and 0.13.40, their 024 → `in-contract`, F75's merge (026's
  file); F64's smoke keeps its 6 s wait until B31a's postpone check. Your admin UI design → V14's plan. AfroMessage's
  sender name → production SMS. The media host → B23f. drop-frontend's host and its /d/ forward → share links on
  staging.
```

### 7.4 The lead's picks and drift

```
NEXT: B28b — a request-body cap in the app where no ingress stands (Render staging): 413 VALIDATION over 16 KiB
  public / 64 KiB admin, by Content-Length and by stream, before any dependency · S–M (~1–1.5 h + gates): 3 criteria;
  app/shared/json_body.py (73 lines) or one middleware in app/entrypoints/api.py (581), the cap settings in
  app/shared/config.py, a descriptions-only contract patch (0.13.41 if it goes first), one runbook row; no migration;
  make perf AB=main required (HTTP stack), owed in §3 under the owner's no-gate rule · why: rules 2, 4 and 5. B32
  (first under Then) waits on the owner's go (drop-frontend's board, 5 Dec: "waits for the owner's go there"), so
  B28b is the ready pick: a security MAJOR for the staging deployment, before a demo with anyone outside the team ·
  start: /task B28b
THEN: 1. B32 — once the owner says go (rule 4: drop-frontend's request 026, F75). The spec sizes it M with design
  (c) and one batched cancel path, L with a final `you` per registrant: split at its plan gate if L. Contract: the
  next free patch after B28b's; perf: engine and gateway.
  2. B21j — after D1 (the owner's, payments) and the quiet slot's perf; B12h after its bump.
ALONGSIDE: B12i criterion 1 — app/modules/invariants/service.py and its tests; no file, contract or migration shared
  with B28b; neither runs a slow gate now. Risk: both sessions rewrite README's Next up (/pm merges the board text).
  B32 can't run beside B28b: both bump the contract.
ASKS FOR THE OWNER:
- One look at drop-staging-gateway → Settings → Health Check Path (/livez?) → closes §3's B30 staging row (E9)
- Your go for B32 → B32 (drop-frontend's F75)
- B21j's D1 → B21j, then B12h
- B25e on staging (push, Blueprint sync, drop-staging-admin deploy, Postman re-import, one 6-minute drop) → B25e
  criterion 4, `--start-in 6`
- The 4 Dec redeploy's open checks (B31a's postpone check, the invariants once; did 0024's pre-check and the
  6–8-phase query run?) → the B31a, B12c, B25a, B25d and B26c staging rows
- When render.yaml's and the runbook's "paid before a demo" applies (B30a: paid buys no wake-up of up to a minute and
  headroom, not faster pongs) → E1's row; the texts then follow your word
- A quiet slot, when you choose → most §3 gate and perf rows
- Via /pm: B30a report §5 item 3 to drop-frontend's PM → their call; a wider stale window comes back to you (TDD §9)
OWED (before the demo, BACKLOG §3): the gates and perf rows listed in README's "Owed" line, B25's and B30's timed
  entries with the full verify, rule 2/11, PRD, B27b's make dev, the staging checks in README asks 1, 3 and 4. K
  after B30 is owed before the pilot, not the demo.
WAITING ON OTHERS: the owner's go → B32; the owner's D1 → B21j (→ B12h); the media host → B23f. drop-frontend's
  stale-rule answer blocks no candidate.
DRIFT (for /pm's board commit, already in the edits above unless marked):
- README's Next up names B30a, now finished → 7.3.
- §3 B31 staging row and §4 No task yet's ingress and socket's-order rows: ticked at B25e's close, tasks merged
  (589980a, 01d1d37) → removed (E8, E4).
- §4 No task yet's "`closed` carrying the winner's bids and spend" is B32's criterion 1 → moved under ### B32 (E2,
  E6).
- §3 B30 staging row said "before B30a" → E9. §1 B30 row's "§4 B30a" pointers → E11.
- Not edited: "B21j's 0.13.41" in §4 ### B21j (line 2084). If B28b bumps first it takes 0.13.41; fix the number at
  B28b's close. README now says "the next free patch".
- Not edited: render.yaml's and render-staging.md's "before a demo" upgrades vs the owner's "no gateway upgrade for
  now": the owner's call (E1, ask), left as B30a's plan §10 note 1 says.
- Not edited: §3's five ticked rows in the 28 Nov run block (1176, 1298, 1883, 1890, 1896) stay as that block's
  record, as B25e's close left them.
- Tooling note, not drift: in this worktree `make board` prints "drop-frontend not found (set DROP_FRONTEND_DIR)", so
  the contract-request line was empty in this close.
```

## 8. In plain words (for the owner)

- **What we learned:** on 4 Dec's staging drops, nothing broke.
  - No live connection was dropped by our servers or the network, and every API call worked.
  - The 2 Dec problem (the live room stuck "offline") didn't come back.
- **What was slow:** a few of the app's checks on its live connection took 1–3 seconds instead of a tenth of a
  second, and one burst of screen loads took about a second.
- **Why:** the live server itself was never held up. It watches its own responsiveness twice a second and saw nothing
  in over two hours. So the free plan's small CPU was not the cause.
- **Where the delay was:** in the tester's browser or on the route to the server. The browser's Mac was running
  another task's tests in the same 20 minutes (exact times unknown), but that alone proves nothing. The logs can't
  tell which. The slow screen loads stay unexplained: the API can't time itself yet.
- **What it cost:** nothing that failed. At most, the bid button may have greyed out ("reconnecting") for a second or
  two, three times in eight minutes.
- **What to do now:** nothing on the server. A note goes to drop-frontend's PM:
  - have the app record when the browser itself is slow;
  - test the next staging drop from a phone, or from a Mac that isn't running tests.
- **The paid plan, later:** upgrading wouldn't have fixed these delays. What it buys is no "sleep". A free server
  stops after 15 quiet minutes, and the first person back waits up to a minute. That happened three times on 4 Dec,
  never during a drop. When to upgrade is your call.
- **For you:** one look at Render → `drop-staging-gateway` → Settings: is the Health Check Path `/livez`? Nothing else
  from this task.
