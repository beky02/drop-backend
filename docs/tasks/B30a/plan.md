# B30a plan — staging's slow pongs and slow reads on the free plan: measured, then recommended

**auto-approved.** Started by /pm with `/task B30a auto`. The decisions below take the recommended answers under the
owner's standing approval (27 Nov 2026). None touches money, a golden file, the contract or a protection.

Branch `task/B30a`, cut from main `bad44d1` (contract 0.13.40, migration head 0024). **Documents only:** no code, no
migration, no contract change, no golden file, no flag. The project-lead scoped it on 5 Dec 2026: READY TO PLAN yes,
size S on the client log alone, M with Render's side.

## 1. The goal, restated (the spec is stale)
The spec was written for the 2 Dec drops, where sockets were replaced. Those drops didn't reproduce:
- On 4 Dec 2026 no socket was replaced by the network or the server, across three drops on staging.
- DR-81ZPF (19:15–19:26Z, page hidden) had 7 sockets. Every close was the app's own: 5 hidden, 1 done.
- DR-6ZJXH and DR-QHTV0 (20:05–20:18Z, page visible) had 3 sockets. Every close was `done`.

What the visible run did show (drop-frontend's `docs/tasks/F75/staging-run-2026-12-04.txt`):
- **Slow pongs in DR-QHTV0:** 7 over 1 s (1.03–2.86 s), in 20:10:53–20:11:21Z and 20:15:52–20:17:07Z.
- **Slow API reads:** around 20:14:30Z, 1.09–1.29 s, against a normal 130–300 ms.

**The question now:** is there one shared cause, or is it the free plan's capacity (0.1 CPU)? What should we do now,
on the free plan (the owner, 3 Dec 2026: no gateway plan upgrade for now), and what later?

## 2. Inputs
- **In hand:**
  - drop-frontend's run file for the visible drops (F62's live log and the F75 request list). Times are UTC, as the
    file gives them.
  - BACKLOG §2's summary of DR-81ZPF's log (no raw file).
  - The code: `app/modules/live/health.py` (`StallMeter`), `connection.py` (the pong), `tools/render_launch.py`,
    `render.yaml`.
  - drop-frontend's `packages/live/src/client.ts` (`LIVE_TIMING`, the stale timer, the ping rule).
- **Asked of the owner** (5 Dec 2026, in this session):
  - the gateway's `live_` lines, 19:00–20:30Z, with any start or stop lines;
  - the API's lines, 20:13–20:16Z;
  - Metrics screenshots (CPU and memory) of the gateway and the API for 20:00–20:20Z, and the database's page if it
    shows CPU or connections;
  - the gateway's health check path on Render (`/livez`?).

  Render keeps logs and metrics 7 days on a Hobby workspace (render.com/docs/logging and /service-metrics), so these
  are there until about 11 Dec.
- **Not available:**
  - Render's HTTP request logs: render.com/docs/logging says they need a Pro workspace or higher.
  - The API's own request times. The API runs with `--no-access-log` (`tools/render_launch.py`, `api_command`), and
    nothing in `app/` logs a duration.

## 3. Method: what decides what

| # | Question | Evidence | How it decides |
|---|---|---|---|
| 1 | Were the slow reads the tab's own network or page? | The pongs on the same tab during 20:14:30–20:14:47. F62 logs every pong over 1 s, and the tab pings every 2 s while a followed drop runs. | No pong over 1 s in 20:11:21–20:15:52 means the tab's network and main thread were fine while the reads were slow. So the slowness was beyond the browser: Cloudflare to Render, the API, or the database. |
| 2 | Were the slow pongs the gateway's event loop, or the path to it? | `live_loop_stalled` in the 10 s after each of the three pongs over 2 s: 20:11:14 (2,859 ms), 20:15:52 (2,273 ms), 20:16:00 (2,739 ms). | `StallMeter` runs a 0.5 s ticker, counts a wake-up 1 s late as a stall, and logs at most one line per 10 s. A frozen process wakes the ticker late too. A line with `max_ms` ≥ ~2,000 means the gateway's process. No line means the path: Render's proxy, Cloudflare or the network. The pongs of 1.03–1.31 s are below the meter's threshold once the normal round trip is taken off, so they decide nothing. |
| 3 | Did our own work burst at those moments? | The run file: bids, lifecycle events, reconnects, visibility. The code: the gateway's periodic work. | A burst of ours at a slow moment points at our code. None points at the platform. |
| 4 | Was it the API's CPU or the database? | Metrics for 20:14, and the API's lines. | A CPU peak at 20:14 points at the API. A database peak points at the database. Render's metrics are likely per minute (granularity not stated), so a 1–3 s spike may not show. They can confirm, never rule out. |
| 5 | One shared cause? | Overlap in time, and a shared resource. | The API and the gateway share only the database, Key Value and Render's network. A pong touches neither the database nor Key Value (`connection.py`: `ping` → `hub.pong` → the socket's queue). |

Item 1 and item 3 are decided by the client log and the code alone. Items 2 and 4 need the owner's export.

## 4. Acceptance criteria → evidence (the spec's draft, made exact)

| # | Criterion | Evidence |
|---|---|---|
| 1 | A table covers every slow event in the visible drops. That is the 7 slow pongs and the three read bursts (20:14:30, 20:14:32–33, 20:14:46). Each row gives: its time, its size, what the tab and the drop were doing, the server line within its window, the CPU that minute, and a verdict. Replaced sockets are counted as none, with the counts per drop. | report §2 |
| 2 | Each candidate in B30 report §4 is confirmed, ruled out, or left open with its reason. | report §3 |
| 3 | Concurrency MINOR 2 (draining the idle pool) and security NIT 3 (the probe against a storm) are each measured, or stated as not seen with the lines that show it. K stays owed in BACKLOG §3, with the reason. | report §4 |
| 4 | Each recommendation names its evidence, who acts (the owner, drop-frontend, or a new task), and before what (the demo or the pilot). | report §5 |
| 5 | No ticket, token, phone number, handle, IP address or raw log line goes into the repo. Excerpts are summarized as times, counts and line names. | report §6: a grep over the diff |
| 6 | render-staging.md's "live room shows offline" row is updated with what the measurement showed. | the diff |
| 7 | `make check` is green. | report §6 |

## 5. Decisions (recommended, taken)
- **D1: no new drop.** We measure the 4 Dec drops already logged: DR-6ZJXH and DR-QHTV0 with the page visible, and
  DR-81ZPF (hidden) as the control. Render's side for that window is added.
  - Only if Render no longer has 4 Dec: one more free-plan drop, page visible, with Render's log and Metrics saved
    right after.
  - Why: the spec's "two drops" separated the CPU from a stuck read by comparing free against paid. The owner ruled
    out paid for now (3 Dec), and the stuck read didn't reproduce.
- **D2: residuals after the demo**, as BACKLOG §4 rows.
  - The exception: if the window shows `live_stuck`, a restart, or a `live_probe_failed` spell during a drop, that
    residual's task goes before the demo.
  - Why: no socket was replaced across three drops, and the owner's order is features first (30 Nov 2026).
- **D3: if the export doesn't come,** the report gives what the client log and the code decide (items 1, 3 and 5 of §3).
  - Items 2 and 4 stay open, naming the exact lines that would decide them.
  - The runbook's capture step stays.
  - BACKLOG §2 keeps a row for the export.

## 6. Files
- `docs/tasks/B30a/plan.md` and `report.md` (new).
- `docs/runbooks/render-staging.md`: the "live room shows offline" row only. Its "From free to paid" rows are not
  touched (§10).
- BACKLOG and README's Next up change only through the project-lead's close.

## 7. Backlog rows taken
- **§2, drop-frontend's socket log:** both rounds are used. It is ticked at the close. Its "pongs during the 2 Dec
  spell" part can't be answered: F62 came after 2 Dec, so it closes as "not kept".
- **§4 "### B30a", all four rows, each with a verdict in the report:**
  1. the idle-pool drain;
  2. the probe against a storm;
  3. `LOBBY_TICK_MS` as a setting;
  4. the loopback WebSocket self-check.
- **§3, B30's staging deploy row:** the `/livez` check. It closes on the owner's answer.
- **Left as they are:**
  - §3: B30's `make gate`, `make perf AB=main` and the 13 timed entries;
  - §3: K after B30. Its harness row is open (§4 No task yet: the load viewers' tickets answer 401 since B21a), and
    long runs wait for the owner;
  - §4 No task yet: the load viewers on session tickets.

## 8. Gates and review panel
- **`make check` only.** The diff is documents only, and the owner's rule of 27 Nov 2026 holds: no `make gate`,
  `make perf` or `make verify` for now.
  - `make gate DRY=1` only prints its selection. It should pick no slow test here.
  - `tests/integration/test_b25d_migration.py` reads render-staging.md's 0024 block only. The "offline" row doesn't
    reach it.
- **No perf path.**
- **Reviews:**
  - concurrency-clock, read-only, on the stall and probe analysis, the uvicorn ping and the runbook's restart rule;
  - security-privacy is not needed while nothing is quoted (criterion 5);
  - no ledger-money, no contract-keeper.

## 9. Risks
- **One tab.** The client numbers come from one browser tab on one Mac on one network.
- **A blind spot below 1 s.** `live_loop_stalled` misses lags under 1 s (`STALL_MS`). Only the three pongs over 2 s
  can decide item 2.
- **No server-side request time.** Without it, the reads' 1.1–1.3 s can't be split between server and network,
  except through item 1.
- **Minute-level metrics.** A 1–3 s stall barely moves a minute's average CPU, so the Metrics screenshots are weak
  evidence either way.
- **Retention.** The export must come before about 11 Dec.

## 10. Doc notes (none stops the task)
1. **"Before a demo" vs "for now".**
   - render.yaml's comments (the API and the gateway "→ 0.5c-512mb ... before a demo") and render-staging.md's "From
     free to paid" (the API, the gateway and Key Value paid "Before a demo") say to upgrade before a demo.
   - The owner's 3 Dec word is "no gateway plan upgrade for now".
   - These are not two docs ruling differently on what B30a does: B30a changes neither, and it recommends for later
     only. When "before a demo" applies is the owner's call. The report names it for the owner and leaves both texts
     as they are.
2. **The spec is stale.** Its goal, inputs 1–3a, criterion 1 and D1's premise were written around replaced sockets.
   §1 and §4 restate them. This is a stale spec, not two sources disagreeing.
3. **TDD §9's stale rule.** TDD §9 says "the bid button is disabled when the socket has been stale for more than 3
   s". If drop-frontend widens its stale window after this task's note, TDD §9 changes with it. That is flagged in
   the report, not done here.
