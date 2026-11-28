# DROP V2 — joint backend + frontend plan

**Status:** final draft (draft 4), 25 Nov 2026. Draft 2 was agreed by both sessions (drop-frontend: "draft 2 OK").
Drafts 3 and 4 hold **the owner's answers to every decision** (§3) and change the plan where they differ from the
recommendations: no starter drop for now; no hard stop (a "Last call" phase resetting to 0:10 instead); postpone by
an admin with entries carried over; no refund when nobody bids; English by default; **safer play (limits, breaks,
self-exclusion, reality check) switched off in phase 1**; AfroMessage for SMS. Written by drop-backend after a
topic-by-topic discussion with drop-frontend (10 topics). Open only for later phases: §3.4. Next: the board picks up
B17–B26, and each task gets its own spec and `/task` run, as usual.

**Sources:** `docs/handoff/` (V2.3 design handoff, 25 Nov), the V2 design canvas, TDD v1.3, contract 0.12.2,
`docs/tasks/B16/spec.md`, drop-frontend's contract requests 001–020 and its ADR-F08/F09/F10.

---

## 1. In one page

- **What V2 is for the API:** the money rules stay as they are. V2 adds a login without telebirr, user-chosen
  nicknames, join while live, no watching without paying, drop codes, a notifications inbox, My drops, winners, a share page and one `/config`. It also needs CORS so a phone browser can
  reach the API at all.
- **Phase 1 = phone login + demo money** (the owner, 25 Nov). telebirr login and top-ups are phase 2. Every V2
  screen that hands over to telebirr needs a phase-1 behaviour and copy from the owner (§3, O30).
- **Contract:** **one contract-first bump (0.13.0)** (decided, O12) holding every phase-1 shape, with the
  operations not built yet marked as such (the drift tool already supports this; their tests xfail). drop-frontend
  then builds every V2 screen against mocks while the backend implements task by task. Implementation tasks flip
  operations to "implemented" and fix shapes with patch bumps.
- **Backend work:** 13 tasks (B17–B26 plus B16, B16a and B16b, rewritten): about 30–35 h plus gates. Three of them
  (B26 the clock without a hard stop, B20 join while live, B21 live gateway) touch the engine, the bid path or the
  gateway, so they need `make perf AB=main`; B21 also re-measures the gateway's capacity knee with lobby
  connections. **B26 changes golden files** (`clock_cases.csv`, `phase_cases.csv`): drop-frontend runs the same
  files and is told first. **Frontend work:** about 19 tasks, 50–70 h plus gates (§6). The owner chose (in drop-frontend's session) to
  build the V2 look first, with no interim demo on today's screens: M1 is checked on the backend alone, and the
  first phone-in-hand demo is M2.
- **Breaking for clients (0.13.0):** spectator tickets are gone (a session and a paid entry are needed for the live
  room); `JOIN_CLOSED` changes meaning (a LIVE drop takes joins); drops have no hard stop (`maxDurationS` null);
  a postponed drop stays SCHEDULED with a new start (POSTPONED is no longer produced). Free-token fields are
  deprecated, not removed.
- **Critical path outside code:** the owner opens the **AfroMessage** account and registers the sender ID (the
  owner's choice, 25 Nov). Approval time is unverified and may take days; real codes can't be sent without it.
  Ask the questions at the end of `sms-providers.md` when opening it.
- **Owner decisions:** all answered (§3.1–3.3). What waits for later phases is in §3.4: telebirr top-ups, starter
  drops, B16 D1/D4 after the demo, and safer play before real money.
- **Safer play is off in phase 1** (O20, demo money only): one server setting turns off limits, breaks,
  self-exclusion and the reality check; the code stays, the screens are hidden. It must be decided again before real
  money (P5).

---

## 2. Rules both sides keep (unchanged by V2)

1. Money is integer santim. The server owns the clock, the bid order, the balance and the winner. The UI only
   shows server state.
2. The database clock decides every deadline (`clock_timestamp()`, B15's never-earlier rule).
3. One serialized write path per drop, lock order drop → registration → wallet → spend_counters.
4. Every write that moves money or state is idempotent on `Idempotency-Key`. A key's first decision is final for
   bids.
5. Commit first, broadcast second (outbox). No network calls inside a money transaction.
6. Feature flags are enforced on the server, default OFF. `/config` only drives what the app shows; `FLAG_OFF` on
   a write is the truth.
7. No bots, no house bidding, no free bids (ADR-F09). Practice runs only in the app.
8. Privacy: no other user's full number, ever. Masks only if opted in. No phone, code or token in any log.
9. DROP never sends money to telebirr, in any phase (ADR-016; restated by the owner on 25 Nov 2026).
10. Golden CSVs are law. **One golden change in this plan, by B26 only:** no hard stop and a fifth default phase
    change `tools/gen_golden.py`, so `clock_cases.csv` and `phase_cases.csv` are regenerated (never hand-edited) and
    drop-frontend is told first. `Phase.kind` is never hashed: `hash_0` keeps `phases` as `[[fromS,resetS],…]`, so
    every genesis hash and `hash_chain_cases.csv` stay as they are.

---

## 3. Owner decisions

Every decision below was answered by the owner on 25 Nov 2026, in this session or (where marked) in drop-frontend's.
This merged list replaces drop-frontend's own O-numbers (Appendix C maps them).

### 3.1 Tier 1: decided by the owner, 25 Nov 2026

| # | Decision | The owner's answer | What changes in this plan |
|---|---|---|---|
| O1 | Money back to telebirr (V2's self-exclusion and closure copy) | "There is no refund to telebirr in this phase" and, asked about later phases: **never, in any phase** | ADR-016 stands for good. The balance stays in DROP; spendable when an exclusion ends; closure is a finance case outside DROP. F5's copy and 06-acceptance §6 change |
| O2 | Starter drop's airtime prize | **No starter drop for now** | All starter work leaves phase 1: no `kind`, no eligibility, no `starterDrop` config, no starter card or "Get started" step 3. Kept for later in §5's parked list |
| O3 | Join while live | **Open until the end**; closed only while paused | B20 as planned |
| O4 | Hard stop | **No maximum length.** Drops are forced to end by the clock instead: a last phase after Final that resets to **0:10** (the owner first suggested 3 s; 10 s was chosen so a bid on slow 3G still arrives in time). **No safety stop at all**; admins can still pause or cancel | New task **B26**: `maxDurationS` removed (null), the clamp taken out of the clock maths, a fifth phase kind, the 30 s minimum reset lowered to 10 s, golden regenerated. Every drop still ends: each player has at most 10 bids |
| O5 | Bid log while LIVE | **Only players in the drop** while LIVE/PAUSED; public once it ends | B21 as planned |
| O6 | Funding gate | **No automatic gate.** An admin postpones a drop by hand, any time before it starts, to any later date; everyone who joined gets a message; **entries carry over and aren't refunded** | New task **B25**: the T−30 gate and its refunds removed; `POST /admin/drops/{id}/postpone {startAt}`; the drop stays SCHEDULED with `postponedFromStartAt`; DROP_POSTPONED notice (SMS + inbox) |
| O7 | Refund entries when nobody bids | **No refund** | The old B25 (NO_WINNER refunds) is dropped. The entry stays non-refundable, as the join screens say |
| O8 | Default language | **English** (keeps the owner's 22 Nov request, ADR-F08) | The OTP SMS before sign-up, the share page's default for crawlers and `users.locale`'s column default become `en` (B16, B23) |
| O9 | Age check at sign-up | **The 18+ tick** | B16 takes `isAdult: true`; ADR-018 makes telebirr KYC (or another real check) a condition for paid flags in production |
| O10 | OTP tries | **3 wrong tries, then a 10-minute lock** | B16 as planned |
| O11 | B16 D1 (the phone number is the account), D2 (SMS provider), D4 (cap ETB 1,000) | D1 and D4: **"we will revisit this after demo."** D2: **research the providers** (the owner wants a seamless integration); after the comparison ([`sms-providers.md`](sms-providers.md)): **AfroMessage** | B16 builds what phone login needs: `msisdn` unique, accounts created by phone. How a telebirr login links to them is decided after the demo (parked). The cap stays at ETB 1,000 for the demo. B16b builds the AfroMessage adapter once the owner has the account and sender ID |
| O12 | Contract strategy | **All at once, up front** (0.13.0) | §4 as planned |
| O37 | Practice drop | **Yes, in the last milestone** (M3) | drop-frontend's V12; step 2 and the Welcome link hidden until then |
| O38 | First-bid cost sheet vs V2's "no pop-ups in the live room" | **V2: no sheet in the room** | drop-frontend amends its CLAUDE.md rule 7 |

### 3.2 Tier 2: copy and design, decided by the owner, 25 Nov 2026

The owner also said (relayed by drop-frontend, then confirmed here): the V2 handoff replaces drop-frontend's V1
design spec, and its suggested copy is used as written except money copy.

| # | Decision | The owner's answer |
|---|---|---|
| O13 | Nickname rules | **Amharic or English**: 3–16 characters, Ethiopic or Latin letters (one script per name), digits, `_`; starts with a letter; unique ignoring case; no run of 6+ digits; a blocked-words list from the owner. Rename once per 30 days, never while in a live drop |
| O14 | A4's "Drop alerts by SMS" switch | **Drop-start SMS reminders, on by default**; the sub-line drops "outbid". The OTP SMS template stays ≤ 70 characters |
| O15 | Phone masks | **Off by default.** Others see the last 2 digits only if the player turns it on, otherwise "Verified · number hidden"; your own screens show the last 3 |
| O16 | Claim name for phone-login players | **Typed at claim, editable** until delivery is agreed (3–60 letters, Ethiopic or Latin, spaces . ' -) |
| O17 | Claim deadline, delivery, unclaimed prizes | **14 days; a courier outside Addis at DROP's cost; an unclaimed prize is re-dropped** as a new drop |
| O18 | The 0:10 phase | **Starts from 60 minutes; called "Last call"** (red like Final). Defaults: Warm-up 5:00 from 0, Heating 3:00 from 20 min, Hot 1:00 from 35, Final 0:30 from 45, Last call 0:10 from 60 |
| O19 | Reality-check rule | **The PRD's: 3 lost drops in a row with over ETB 100 spent.** Applies when the reality check comes back (O20) |
| O20 | Safer play in phase 1 | **Off in phase 1: no reality check, no breaks, no self-exclusion, no daily or monthly limits** ("we will add if Ethio Telecom asked us"). **Switched off by one server setting; the code stays**, the screens are hidden, and it's decided again before real money |
| O21 | Reminders | **One SMS 15 minutes before**; no reminder chips in phase 1; screens say what's true ("We'll text you 15 minutes before"); chips come with push in phase 2 |
| O22 | "Remind me" / "Tell me when it drops again" | **Later**; those buttons point to drop alerts |
| O23 | Winners page | **Forfeited wins are listed** (no delivery photo for them); **no search by phone** |
| O24 | Delivery photos | **A second, publishable photo, opt-in**, withdrawable any time; the ID-check photo is never published |
| O25 | Share-link preview | **No sharer name** in the link preview (cacheable page); the sharer line stays in the app's own sheet |
| O26–O30, O42 | New copy the handoff doesn't have (demo-money label and low-balance text, "Still checking your bid…", the entry-fee tick without an amount, paused/postponed/forfeited lines, the postpone SMS, "Last call", the 2-step Get started, share preview text, phase-1 screens without telebirr) | **drop-frontend drafts every line in English and Amharic; the owner approves the lines about money, entry fees and refunds** before they ship |
| O39–O41 | Fonts, sizes, V2's contradictions | **drop-frontend's rules win** (the phone's Ethiopic font, Amharic ≥ 13 px, targets ≥ 48 px); the five contradictions are fixed on the canvas before those screens are built |

### 3.3 Tier 3: confirmations, decided by the owner, 25 Nov 2026

| # | Decision | The owner's answer |
|---|---|---|
| O31 | Late join when the clock hits 0:00 during payment | **Confirmed:** refused under the lock, nothing charged |
| O32 | Does the daily limit cap top-ups? | Moot in phase 1 (no limits, O20) |
| O33 | Ties | **Confirmed:** the server's order is final |
| O34 | Session length | **30-day sliding refresh, 90-day absolute cap** |
| O35 | Voice codes ("Call me with the code") | **Not in phase 1** (only Twilio has it; data would leave Ethiopia) |
| O36 | Free bids | **Locked for good:** the switch can't be turned on; CLAUDE.md rule 9 and ADR-009 are amended |

### 3.4 Still open (not blocking phase 1)

| # | Decision | When |
|---|---|---|
| P1 | Top-ups in a final phase (V2 offers one; the server refuses with TOPUP_CLOSED_FINAL_PHASE) | Phase 2, with telebirr |
| P2 | "Use a different number" inside telebirr | Phase 2 (AML/KYC) |
| P3 | Starter drops | Parked (O2) |
| P4 | B16 D1 (how a telebirr login links to a phone account) and D4 (the cap) | After the demo (O11) |
| P5 | Safer play (limits, breaks, self-exclusion, reality check) back on | Before real money, or when Ethio Telecom asks (O20) |

---

## 4. Contract plan

**Decided (O12): one contract-first bump.** B17 writes every phase-1 shape from Appendix A into
`openapi.yaml` and `ws-events.schema.json` as **0.13.0**, with a CHANGELOG entry per client (mini-app, admin).
Every operation and every WS message not built yet carries a machine-readable `x-implemented: false`. The drift
tool reads it (instead of keeping its own list) and their tests xfail. drop-frontend's live mode and e2e read the
same mark, so they skip what isn't built instead of chasing 404s. drop-frontend syncs 0.13.0 once (one PR on the
owner's yes, per its `contracts/SYNC.md`) and builds against MSW mocks. Each backend task then implements its slice
and removes its marks; a shape that changes on the way is a patch bump (0.13.x) with a changelog line, synced as a
small PR.

**Conditions both sides agreed:** every breaking item below is in the CHANGELOG's Frontend notes; and **M2 lands
B21 and drop-frontend's V5 together**, on both mains, because today's mini-app can't read lobby views.

**Fields not built yet:** a new field in a response that no task has built yet is optional in 0.13.0 and carries
`x-implemented: false` on the property; the task that builds it makes it required in a patch. So the client
tolerates its absence until then (e.g. `Phase.kind` before B26, `code` before B19). **The same mark goes on
request fields and query parameters** not built yet: request bodies are exact (an unknown field → 422), so the
client doesn't send a marked field in live mode until a patch removes the mark (e.g. `acknowledgeNonRefundable`
before B20). **Unknown query parameters are ignored, not refused** (FastAPI's default; nothing in the app checks
them): a not-built parameter such as `order=desc` before B19 silently does nothing, which is one more reason the
client gates on the mark. The 0.13.0 CHANGELOG lists every marked field and parameter with the task that builds it
(field → task), so each patch says which client fallback it retires.

**Golden files:** 0.13.0 keeps today's golden files. B17 writes shapes only (`maxDurationS` nullable, `LAST`
allowed); the server keeps sending today's values until B26. **B26 moves the CSVs** in a 0.13.x patch named in its
report; drop-frontend pairs that sync with its V5a (core-ts without the hard stop) in one PR, because its `pnpm
check` runs the same files.

**Breaking changes in 0.13.0** (the mini-app syncs before the backend deploys B21):
- `POST /live/ticket` needs a session; `sub` to a LIVE/PAUSED drop without a registration gets the lobby view, not
  the room.
- `JOIN_CLOSED` no longer covers "already started": a LIVE drop takes joins until its deadline.
- `GET /drops/{id}/bids` and `log.csv` are refused while the drop is LIVE to anyone not registered.
- No hard stop: `DropDetail.maxDurationS` is null (deprecated), and a drop's last phase may reset to 0:10. Admin
  create refuses `maxDurationS` and accepts resets down to 10 s.
- Safer play off (O20): `PUT /me/limits` and `POST /me/break` answer 409 FLAG_OFF while the server setting is off;
  joins and bids never answer LIMIT_REACHED_* or ON_BREAK then (EXCLUDED, set by DROP operations, still applies).
  `/config` says `flags.saferPlay: false`.
- A postponed drop stays SCHEDULED with a new `startAt` and `postponedFromStartAt`; the WS `postponed` message
  carries the new start instead of ending the drop. POSTPONED stays in the enum but is no longer produced.

**Deprecated (removed only in a major bump):** `BidRequest.useFreeToken`, `BidAccepted.paidWith = FREE_TOKEN`,
`freeTokens` on Me, Wallet and WS `you`, the token report fields, `GET /drops/{id}/share`'s `text`,
`maxDurationS`.

**Not chosen:** a contract bump per task (today's pattern). Simpler reviews, but the frontend waits on each
backend task in turn, and the order of the tasks becomes the order of the screens.

`minAppBuild` in `/config` is the safety valve for these breaks: a cached WebView build below it reloads.

---

## 5. Backend tasks

Sizes follow the board: S ≈ 1–1.5 h, M ≈ 2–3 h, L ≈ 3–4 h, plus gates. Reviewers are the project's agents.

| ID | Task | Size | Depends | Gates and reviewers |
|---|---|---|---|---|
| **B17** | **V2 contract 0.13.0** (contract only): every phase-1 shape in Appendix A, CHANGELOG, `x-implemented: false` on every operation and WS message not built (the drift tool reads it) with xfail tests; ADR-018 (phone login, demo money, sign-up token, "a replay mints") and ADR-019 (join while live, no spectators, lobby) and ADR-020 (no hard stop, the 10-second phase, admin postpone) drafted (moved to B17a by the owner, 25 Nov 2026); TDD/PRD conflict notes | M | tier 1 (answered); O13 for the handle pattern | contract-keeper, security-privacy; `make verify` |
| **B18** | **Config, CORS, server time, paid bids only:** `GET /config` (public, `max-age=60`, ETag, validated at startup: the default ladder and phases pass the guardrails; `flags.saferPlay`); CORS middleware with an origin allowlist from settings and `Access-Control-Expose-Headers: Retry-After, X-Server-Time`; `X-Server-Time` on every response; free-token fields deprecated, the flag locked OFF (the admin flags route refuses it); shared 401/403 responses, `$defs/base.type` | S | B17 | contract-keeper, security-privacy. **Phase-1 demo blocker** |
| **B16** | **Phone login (rewritten):** otp/request (sms; voice → CHANNEL_UNAVAILABLE), otp/verify (tagged result, sign-up token), signup (handle, locale, alerts, tick, consent in the same transaction), handle check/suggest, `PATCH /me/handle`, logout, admin session revoke; `msisdn` unique, `telebirr_open_id` and `display_name` nullable; a `lower(handle)` unique index, Ethiopic handles; lockout, limits, replay-mints; the WebOTP line in the SMS template; 30/90-day refresh; `users.locale` default `en` (O8). How telebirr login links to phone accounts stays out (after the demo, O11) | L | B17, O13 | security-privacy; PII log test |
| **B16a** | **Demo money:** the sign-up ETB 1,000 TEST_CREDIT (once per account, in the sign-up transaction); admin test-credit and user search; ledger label "Demo money" | S | B16 | ledger-money |
| **B16b** | **Real SMS adapter** (**AfroMessage**, the owner's choice after the comparison in [`sms-providers.md`](sms-providers.md)), behind SmsPort: POST only, a callback confirmed by a status lookup, retries through the notifications worker | S | B16, the owner's AfroMessage account and sender ID | security-privacy |
| **B19** | **Drop catalogue and results:** `code` (DR- + 5 Crockford), `GET /drops/by-code/{code}`, `Product.category`, `imageSmall`/`imageMedium`, `referencePriceSantim` and `category` on summaries, the DropStatus → V2 mapping text; result `winningBid`, `bidderCount`, winner's bids and spend, `endedAt`, `code`; bid log `order=desc` + `beforeSeq`; admin create takes all of it | M | B17 | contract-keeper; migration (drops.code, product fields) |
| **B26** | **The clock without a hard stop:** `Phase.kind` WARMUP / HEATING / HOT / FINAL / LAST (validated: in order, each at most once, the last phase FINAL or LAST, so 1–5 phases; **never hashed**: `hash_0` keeps `[[fromS,resetS]]`); `maxDurationS` removed (null; the `min(…, hard_stop)` clamp leaves `core.clock`, the engine and the sweeper); the minimum reset 30 s → 10 s (PRD line changed); a fifth default phase, "Last call", resetting to 0:10 from 60 min (O18); `tools/gen_golden.py` changed and `clock_cases.csv` / `phase_cases.csv` regenerated, drop-frontend told first; the regenerated files ship as a 0.13.x patch named in B26's report (drop-frontend syncs it together with V5a) | M | B17 | **`make perf AB=main`** (engine); concurrency-clock; golden; property tests that every drop still ends (10 bids per player) |
| **B20** | **Join while live and the entry-fee tick:** LIVE joins under FOR SHARE with the deadline check on the B15 clock, wallet NOWAIT with two retries then 503; `joinOpen`; the check order (FLAG_OFF → JOIN_CLOSED → ON_BREAK/EXCLUDED → ENTRY_FEE_ACK_REQUIRED → INSUFFICIENT_FUNDS → LIMIT_*); `users.entry_fee_ack_at`; `maxBids` and NO_BIDS_LEFT at the ladder's length; **the safer-play setting** (`SAFER_PLAY_ENABLED`, off in phase 1): when off, join and bid skip the limit and break checks but still count spend in `spend_counters` (so history exists when it's turned on), and the limits and break routes answer FLAG_OFF; `app/core/limits.py` and its golden cases don't change | M–L | B19, B26 | **`make perf AB=main`**; concurrency-clock, ledger-money; new tests: join vs closer at the deadline, join vs bid, both settings of the safer-play switch |
| **B21** | **Live gateway V2:** session-only tickets; registered → room, else lobby snapshot + `lobby.tick` (≤ 1/s, only on change) + lifecycle messages; SCHEDULED lobby = lifecycle only; `paused` gets `pausedAt` + `remainingMs`; times with ms; client pings ≥ 2 s; bid log and log.csv refused while LIVE to non-registered; the bid decision ceiling (`statement_timeout`, "decided within 3 s or 503, nothing stored"); 020's in-progress rule written for every keyed route | L | B19, B20 | **`make perf AB=main`**; the capacity knee (B12 scenario K) re-measured with lobby connections, or owed in BACKLOG §3; concurrency-clock |
| **B22** | **Me and the inbox:** `GET /me/drops`, `GET /me/notifications` + read + unread count (an IN_APP channel; OUTBID is one row per drop, updated by the worker from the outbox, never inside the bid transaction; winner notices go to participants only; 90-day retention); Me fields (stats, onboarding, pendingClaim, phoneMaskedOwn, verification, entryFeeAcknowledged, handleChangeableAt, unreadNotifications); `homeChecklistHidden`; **reminders suppressed during a break or exclusion** (checked when sent; matters again once breaks return); `smsReminders` on by default for new accounts (O14) | L | B19, B20 | security-privacy |
| **B23** | **Winners, claim, share page:** `GET /winners`; `publicPhotoUrl` (admin) and the winner's photo consent; claim `recipientName`, `nameEditable`, `detailsEditable`, `confirmedAt`; `MyDropState.bids` (receipts); the share page `https://<share host>/d/{code}` (OG HTML, 302 to the app, cached 60 s; new public ingress route). The reality check (015) waits with safer play (O20, P5) | M | B19 | security-privacy; ingress config (ADR-017); the share page's default language `en` (O8) |
| **B24** | **Ledger presentation:** `group`, `reference`, `dropCode`, `productName`, `bidNumber` on LedgerEntry; `?group=` and `?q=` filters | S | B19 | ledger-money |
| **B25** | **Admin postpone, no funding gate:** the engine's T−30 funding gate and its entry refunds removed; `POST /admin/drops/{dropId}/postpone {startAt}` (SCHEDULED only, any later date, the drop's row locked like the other admin commands; whether it needs two admins is in its spec); registrations and entries carry over, nothing refunded; `postponedFromStartAt`; the WS `postponed` message with the new start; DROP_POSTPONED to every registrant (SMS by their settings + inbox); the genesis hash uses the start the drop actually starts at | M | B19, B22 | concurrency-clock, ledger-money (no money moves; the old refund path goes) |

**Stays as planned:** B12a (observability), B12b (security hardening; its rate-limit work now includes the OTP
routes), B12c (money and capacity). BACKLOG §3's owed runs are unchanged, plus B21's capacity re-measure if it isn't
run in B21.

**Parked:** the starter drop (O2: `kind`, eligibility, its config, Home card, its prize). **After the demo:** B16
D1 (how telebirr login links to phone accounts) and D4 (the cap), O11. **Phase 2 (until telebirr):** telebirr login,
top-up rules (minimum ETB 10, whole birr, presets), `TopupOrder.reference`, request 014 (`mayStillBePaid`), P1, push
and per-drop reminders, the follow feature, inbox updates over the socket.

### Order and parallel runs

```
B17 (contract 0.13.0)                              frontend V0 (sync 0.13.0 + mocks), V1a can start earlier
 ├─ B18 (config, CORS)  ─┐
 ├─ B16 → B16a → B16b*   ├─ M1 "phone login"  backend only (curl / tools); frontend V0, V1a, V1b, V2 in progress
 ├─ B19 → B26 → B20 → B21┼─ M2 "V2 core loop" + V2, V3, V4, V5, V5a: the first phone demo (B21+V5, B26+V5a together)
 └─   B22 → B25, B23, B24┴─ M3 "V2 complete"  + V6–V15
 * B16b waits for the SMS provider choice and its sender ID
```

- Backend tasks run one at a time per area. Each new migration chains on the last one (no two Alembic heads), so
  B16, B19, B26, B20, B22, B23 and B25 merge in order even if written in parallel.
- B18 and B16 can run alongside B19, since they touch other modules (auth, users, config vs drops, products,
  admin).
- B26, B20 and B21 never run alongside each other or another bid-path or engine task (perf comparison against
  `main`).

---

## 6. Frontend work (drop-frontend's list, in its own terms)

Provisional names; drop-frontend assigns F-IDs at planning and splits at the gate. Sizes as in §5.

| Name | Work | Size | Needs |
|---|---|---|---|
| V0 | Sync 0.13.0 + MSW handlers for every new route and WS message (lobby, tick, config) | M–L | B17 |
| V1a | Foundation 1: token migration (renames; the `--c-text-2/3` value swap is the trap), the handoff's 669 strings merged into `packages/i18n` (samples → placeholders, key parity), `/config` at boot + fallback + the `minAppBuild` reload | M–L | can start before B17 |
| V1b | Foundation 2: AppHeader, BackBar, 4-tab BottomNav, WalletChip, Button variants, StatusPill, CountdownBoxes, ClockPanel (phase words, red in FINAL and LAST, "Last call", O18), Sheet, Toast, Banner, EmptyState, RowLink. Inter self-hosted + the phone's Ethiopic font (ADR-F07; O39: the phone's font) | L | V1a |
| V2 | Account: A1 phase-1 variant (Welcome's "Join a drop from ETB 5" → ETB 10, O42), A2 phone, A3 code (WebOTP, triesLeft, lock), A4 new account (check/suggest, one-script rule), session changes for otp/signup/logout, consent for returning users | L | V0; M1 needs B16 + B18 |
| V3 | Browse: Home (first visit = "Get started" with 2 steps, keyed on `Me.onboarding {dropJoined, checklistHidden}`, O42; returning: Your drops, recent winners), Drops tab (chips), Detail by code (sticky variants, postponed line), Bid prices sheet, lobby mode in `packages/live` for cards | L ×2 | V1b, B19, B21 |
| V4 | Join V2: pay / live sheets (starter parked, O2; no limit meter while `flags.saferPlay` is off, O20), on a postponed drop the line that the entry carries over and isn't refunded (O28), the account-wide tick, the check order, live join into the room (takes over F14), demo low-balance variant | M | B20 |
| V5 | Live room + waiting room V2: no first-bid max-spend sheet (O38); no near-limit / daily-limit states while safer play is off (O20); ClockPanel, LeaderBlock with mask, BidBar spend line; PhaseBadge/ClockPanel keyed on `kind`, not the index (5 kinds, LAST red like FINAL, its label from O18); the `phase.soon` banner before LAST; the waiting room handles WS `postponed` (new countdown, "Moved to …" banner, O28); maxBids, "Still checking" from `bid.decisionCeilingMs`, pings 2 s / 5 s, no-spectator handling | L | B26, B21 (lands with it) |
| V5a | core-ts without the hard stop: `hardStop()` and the `min(…, hardStop)` clamp removed, tested against B26's regenerated clock_cases / phase_cases (live-clock-reviewer). Until then V0 only makes the client accept `maxDurationS: null` (MSW fixtures, the demo sim, core-ts called without a clamp) | S–M | B26 (its golden patch, synced in the same PR) |
| V6 | After the drop: result variants (winningBid, bidderCount, winner stats, PAUSED/FORFEITED copy; the no-winner variant says the entry isn't refunded, O7; no POSTPONED variant, the enum value is still tolerated), bid log newest first (moves out of /settings/fairness), share sheet with the server URL (no sharer in the link, O25); reality check F7 waits with safer play (O20) | L | B19, B23 |
| V7 | Winners tab + claim changes (name for phone users, detailsEditable, confirmedAt, photo consent) | M | B23 |
| V8 | Me: profile, smart button, stats, the "Play safe" group hidden while safer play is off (O20), My drops (Active/Finished, postponed rows), language sheet, preferences, handle change, logout | L | B22 |
| V9 | Notifications inbox + bell badge (refetch on focus and every 60 s); DROP_POSTPONED {startAt, previousStartAt} | M | B22 |
| V10 | Money: wallet (demo variant; takes over F10c), transactions (groups, references, search, bid grouping) | M | B24 |
| V11 | Safer play under Me (limits, breaks, self-exclusion, the reality check): **waits for P5** (O20). What already exists on drop-frontend's main is hidden behind `flags.saferPlay` in V1a (config at boot), not deleted: F5 My limits (`/settings/limits`), the limit meter in today's join sheet, the live room's near-limit and daily-limit states, the Settings "My limits" row | S–M | later |
| V12 | Learning: 3 stories, practice 3 steps + practice live (F08b, un-deferred by O37); starter detail + join parked (O2) | L | — |
| V13 | Help & support (F10d), How it works / Fairness copy | M | — |
| V14 | Admin app (F11): image URLs, category, phase kinds (5, resets down to 10 s, no max length), postpone with a new date, publicPhotoUrl, test credit, user search, session revoke | L ×2 | B16a, B19, B23, B25, B26 |
| V15 | V2 acceptance pass (am/en screenshots at 360 px, a11y, the 300 KB budget) + F12 hardening | L | all |

drop-frontend confirmed these rows for O2/O4/O6/O7/O38/O42 (25 Nov).

**"Needs" is what a task needs to run against the real backend** (and for its milestone check), not what it waits
for to start. With the contract first, every V-task can be built on MSW mocks as soon as V0 is in.

About 19 tasks (V11 waits), 50–70 h plus gates (about 70–95 h of session time with gates), drop-frontend's estimate from its per-task sums. drop-frontend's F04f part 1 (session 401 resend hardening) stays as planned; F04g
(the top-up order) moves to phase 2 with request 014.

---

## 7. Docs and decision records

- **New ADR-018** (B17a/B16): phone login is permanent; the sign-up token; a replay of verify or sign-up mints a
  fresh session and never re-sends a secret; demo money only where TEST_CREDIT is allowed; a stronger age check
  before paid flags in production.
- **New ADR-019** (B17a/B20/B21): join while live (ADR-F10), no watching without paying, the lobby stream, the bid
  log while live.
- **New ADR-020** (B17a/B26/B25): no hard stop, the 10-second "Last call" phase and why every drop still ends;
  admin postpone with entries carried over (replaces the funding gate and its refunds).
- **New ADR-021** (B17a/B20): safer play is switched off in phase 1 (demo money only), by one server setting; the
  code and its golden cases stay; it is decided again before real money or when Ethio Telecom asks (P5).
- **Amend:** ADR-016 (never, in any phase, O1), ADR-009 (free tokens never, O36), ADR-003 (the entry-fee tick;
  no refund when nobody bids, O7; entries carry over on a postpone, O6), ADR-012 (the join's hold on a live drop;
  no hard stop; no funding gate), ADR-008 (paused time without a hard stop).
- **TDD v1.4:** §0 row per change, §2.1 (phone login), §3.2 (lifecycle: postpone, no funding gate), §3.3 (codes),
  §5.1 (clock maths without the hard stop), §5.3 (engine), §5.5 (live join), §6 (lobby, no spectators), §7 (new
  routes), §11.2 (the safer-play setting). **PRD:** zero sign-up → phone login, joining, the 10 s minimum reset,
  starter parked, winners, safer play off in phase 1.
- **CLAUDE.md** (the owner approves the wording): rule 5's replay exceptions gain "a replayed OTP verify or sign-up
  mints a new session"; rule 9 drops `FREE_TOKENS_ENABLED` from the switchable flags; rule 11's copy "Verified
  telebirr user" becomes "Verified · number hidden".

- **drop-frontend** (written in its own tasks): design-spec v2 (from handoff 04/05 with its corrections) replaces
  design-spec v1; its CLAUDE.md rule 7 amended (O38), rule 4's golden note names B26, rule 9's copy (O15/O29),
  rule 11 (join while live, once built); rule 8 and ADR-F08 unchanged (O8 = English); ADR-F07 kept per O39;
  contract requests marked per Appendix B.

---

## 8. Risks

| Risk | Where | Mitigation |
|---|---|---|
| The gateway's capacity with lobby sockets (every browsing user may hold one) | B21 | Lobby is a projection of the existing feed (no new Redis traffic); ≤ 10 subs per socket; clients close the socket when hidden; re-measure knee K |
| Live joins slowing bids on the hot row | B20 | Same hold as a bid (NOWAIT on the wallet); `make perf AB=main` |
| SMS cost (OTP, reminders, Amharic UCS-2 segments) | B16, B16b | Per-number and per-IP caps; resend 60 s; same-202 repeats send nothing; ≤ 70-character template |
| OTP lockout used to annoy a known number | B16 | Per-IP limit; the lock lasts 10 min only |
| Recycled phone numbers inheriting an account | B16 | Written in ADR-018; handled in phase 2 with telebirr KYC |
| Refresh tokens in localStorage | B16 | 90-day absolute cap; reuse detection; support can revoke all |
| No hard stop: a drop with many late joiners can run long (bounded only by 10 bids per player) | B26, B20 | The 0:10 last phase; admins can pause or cancel; a metric and alert on drop length (B12a) |
| A 0:10 reset on slow 3G: bids that arrive late | B26 | 10 s instead of 3 s; the server-synced clock; the 3 s decision ceiling; watch the TOO_LATE rate per phase |
| A player who can't make a postponed drop's new date loses the entry | B25 | The owner's rule (O6); the postpone message and the join sheet say so plainly (O28) |
| Safer play off (no limits, breaks, self-exclusion or reality check) | B20 | Phase 1 is demo money only (the database refuses TEST_CREDIT in production); spend is still counted; one setting turns it back on; ADR-021 makes it a condition before real money (P5). A regulator or Ethio Telecom may require it sooner |
| Golden files change (B26) | B26 | Regenerated from `tools/gen_golden.py`, never hand-edited; drop-frontend told before the merge |
| Phone accounts built before the telebirr-link decision (O11 after the demo) | B16 | Accounts keyed on `msisdn` with `telebirr_open_id` nullable, so either later answer stays possible |
| The SMS provider not ready for the demo | B16b | The comparison first, then open the account at once; dev keeps the sink |

---

## 9. How we check it

- Each task: its spec's criteria, `make verify` green, the reviewers above, `make perf AB=main` where marked.
- **M1 check (backend only):** on `make dev`, with curl or the dev tools from another machine on the network: request
  and verify a code by real SMS, sign up, get demo money, join a drop, bid, see the result; a cross-origin request
  from the web host gets the CORS headers, `X-Server-Time` and `Retry-After` are exposed.
- **M2 check (the first phone demo):** two phones on the same network log in by SMS, get demo money, join a drop,
  bid against each other and see the result in the V2 look; a third phone joins while live and lands in the room; a fourth that hasn't joined sees only the
  card's clock (lobby), and the bid log is refused to it until the end; the drop reaches the 0:10 phase and ends
  by itself.
- **M3 check:** V2's 06-acceptance list, screen by screen, in Amharic and English, at 360 px, except §7 (safer
  play, P5) and the starter rows (P3).

---

## Appendix A — agreed shapes (the brief for B17)

### A1. Config (`GET /config`, public, `Cache-Control: public, max-age=60`, ETag)
`flags {otpLogin, telebirrLogin, topup, paidBidding, saferPlay}` · `money {demo}` · `consent {currentVersion, termsUrl {am,en},
privacyUrl {am,en}}` · `phone {countryCode "+251", nationalLength 9, leadingDigits ["9","7"]}` · `otp {codeLength,
ttlS, resendAfterS, maxTries, lockoutS, voice}` · `handle {minLength, maxLength, pattern}` (Unicode regex) ·
`claimName {minLength, maxLength, pattern}` · `topup {presetsSantim, defaultSantim, minSantim, stepSantim}` ·
`flags.saferPlay` (false in phase 1; the `limits`, `breakOptions`, `selfExclusion` and `realityCheck` keys
come back with it, P5) · `bid {decisionCeilingMs 3000}` · `live {minPingIntervalMs 2000}` ·
`support {phone, callsFrom, chatUrl}` · `links {webHost, shareHost}` · `defaultDrop {entryFeeSantim, ladderSantim,
phases [{fromS, resetS, kind}], maxSpendSantim}` (no `maxDurationS`: no hard stop, O4) · `minAppBuild`. No strings
apart from the per-locale URLs. The server validates the drop default at startup with the admin guardrails; admin
create defaults to it; a real drop's own terms always win. (`starterDrop` is parked with the starter drop, O2.)

### A2. Login and account
- `POST /auth/otp/request {phone, channel: sms|voice, locale}` (the SMS's language; the app sends `en` by default, O8) → 202 `{expiresAt, resendAvailableAt, channel}`. The
  same answer whether or not the number has an account; a repeat before `resendAvailableAt` → the same 202 and no
  SMS. Errors: 422 VALIDATION reason PHONE_INVALID; 409 CHANNEL_UNAVAILABLE; 429 RATE_LIMITED + Retry-After;
  429 OTP_LOCKED `{lockedUntil}`.
- `POST /auth/otp/verify {phone, code}` + Idempotency-Key → 200 `{result: SIGNED_IN, session}` |
  `{result: PROFILE_REQUIRED, signupToken, signupExpiresAt}` (15 min, single use, hashed, bound to the number). A
  replay with the same key + phone + code within 2 min: SIGNED_IN mints a fresh session and revokes the first
  family; PROFILE_REQUIRED returns a new token and voids the old one. Errors: 400 INVALID_CODE `{triesLeft}`;
  400 CODE_EXPIRED (also: no live code, or a used code with another key); the 3rd wrong try → 429 OTP_LOCKED.
  **Never 401.**
- `POST /auth/signup {signupToken, handle, locale, smsReminders, isAdult | dob (O9), consentVersion}` +
  Idempotency-Key → 201 Session; consent and the demo credit in the same transaction. A replay with the same key,
  token and body within 15 min → 201 with a fresh session; the same key with another body → 422 VALIDATION.
  Errors: 400 SIGNUP_TOKEN_INVALID; 409 HANDLE_TAKEN; 422 HANDLE_INVALID `{reason: TOO_SHORT | TOO_LONG |
  BAD_CHARACTERS | MIXED_SCRIPTS | NOT_ALLOWED}`; 422 VALIDATION for a `consentVersion` that isn't current; 403
  AGE_RESTRICTED (if DOB); 429 RATE_LIMITED (per IP) + Retry-After. Verify has the same per-IP 429.
- `GET /handles/check?handle=` → `{available, reason}` (reason: TAKEN or one of HANDLE_INVALID's); `GET /handles/suggest` → `{handles: [3]}`. Both need a
  `Signup-Token` header or a session; rate limited.
- `PATCH /me/handle {handle}` + Idempotency-Key → 200 `{handle, handleChangeableAt}`; 409 HANDLE_CHANGE_TOO_SOON `{nextChangeAt}` | 409 HANDLE_LOCKED_LIVE (registered
  in a LIVE/PAUSED drop). Past bids keep the handle they were hashed with.
- `POST /auth/logout {refreshToken}` → 204, idempotent. `POST /admin/users/{userId}/sessions/revoke` (served at
  `/v1/admin/…` like every admin route; SUPPORT, OPS; one admin; audited). B16a's admin routes follow the same
  convention (`/admin/users/search`, `/admin/users/{userId}/test-credit`).
- `Problem.reason` becomes one field whose enum is documented per code.
- The OTP SMS ends with a blank line and `@<webHost> #<code>` (WebOTP).

### A3. Drops
- DropSummary: `code`, `joinOpen`, `postponedFromStartAt` (null unless an admin moved the start), `product {name,
  image, imageSmall, imageMedium, category, referencePriceSantim}`. `category`: PHONE | TV | APPLIANCE | AIRTIME |
  OTHER.
- DropDetail and the snapshot: `phases[].kind` (WARMUP | HEATING | HOT | FINAL | LAST; in order, each at most once,
  the last phase FINAL or LAST, so 1–5 phases; resets ≥ 10 s). **`kind` is not hashed:** `hash_0` keeps `phases` as
  `[[fromS,resetS],…]`. `maxDurationS` null and deprecated (no hard stop). `registrationClosesAt` is re-described (a
  LIVE drop takes joins until its deadline).
- Admin: `POST /admin/drops/{dropId}/postpone {startAt}` + Idempotency-Key (SCHEDULED only; any later date;
  entries carry over, nothing refunded; DROP_POSTPONED to every registrant). Admin create: phase kinds, resets down
  to 10 s, no `maxDurationS`; the T−30 funding gate (`min_registrations`) is gone.
- `GET /drops/by-code/{code}`: case-insensitive, with or without "DR-". Every link we send uses `/drop?code=`.
- DropStatus → V2 words, written in its description: SCHEDULED → upcoming; LIVE → live (LIVE past `deadlineAt` =
  "result coming" until `closed`); AWARDED/FULFILLED/FORFEITED → settled; NO_WINNER (no refund, O7); CANCELLED;
  PAUSED → paused; a postponed drop is SCHEDULED with `postponedFromStartAt`; POSTPONED and CLOSED are never
  produced.

### A4. Join
- Accepted while SCHEDULED with registration open (also past `startAt` before the engine flips it) or LIVE before
  `deadlineAt`. Closed while PAUSED, CANCELLED or over. A postponed drop keeps taking joins until its new start.
- Optional body `{acknowledgeNonRefundable: true}`; 409 ENTRY_FEE_ACK_REQUIRED until the account has acknowledged
  once; `Me.entryFeeAcknowledged`.
- 409 order: FLAG_OFF → JOIN_CLOSED → ON_BREAK / EXCLUDED → ENTRY_FEE_ACK_REQUIRED →
  INSUFFICIENT_FUNDS → LIMIT_REACHED_DAILY / _MONTHLY. ALREADY_JOINED and replays answer 200 first.
- A live join can answer 503 + Retry-After when the wallet is busy: retry with the same key.

### A5. Live socket
- Tickets need a session. `sub`: registered → room snapshot (as today, plus `maxBids`); not registered and
  LIVE/PAUSED → `lobby {status, deadlineAt, phase {index, kind, resetS}, nextPhaseAt, registeredCount,
  bidCount, joinOpen}` then `lobby.tick` (the same fields, ≤ 1/s, only on change) and the lifecycle messages;
  SCHEDULED → lifecycle messages only (`started`, `cancelled`, `postponed` with the new `startAt`). After a join,
  `sub` again.
- `lobby` and `lobby.tick` carry the base fields: `seq` (the drop's latest bid seq) and `serverTime` (for the clock
  offset). **The gap rule applies to room subs only**: a lobby sub never gets bid messages, so a lifecycle message
  whose seq is ahead of the last lobby seq is not a gap and needs no re-sub. The root description says so.
- `paused` gains `pausedAt`, `remainingMs`; `postponed` carries `startAt` and `postponedFromStartAt` and no longer
  ends the drop. All times are RFC 3339 UTC with milliseconds. Clients may ping every 2 s or more.
- `you.freeTokens` deprecated (always 0); `you.maxBids` added.

### A6. Bids and the bid log
- A bid is decided within 3 s of arriving, or answered 503 with nothing stored. A same-key repeat while the first is
  running gets the first's decision (UNIQUE on the key). Other keyed routes answer 503 + Retry-After at once while
  their first request runs.
- `GET /drops/{id}/bids?order=asc|desc&afterSeq|beforeSeq&limit` (mixing afterSeq with desc → 422). While
  LIVE/PAUSED: 401 without a session, 403 NOT_REGISTERED without a registration. `log.csv` → 409 INVALID_STATE until
  the drop ends.
- `MyDropState.bids [{bidId, seq, bidNumber, feeSantim, paidWith, acceptedAt}]` (≤ 10) and `maxBids`.

### A7. Results, winners, claim, share
- DropResult: `code`, `endedAt`, `winningBid {seq, handle, acceptedAt}` (no `endReason`: with no hard stop every
  drop ends on the clock),
  `bidderCount`, `winnerBidsUsed`, `winnerSpentSantim`, `winnerPhoneMask` (only if the winner opted in). (`mine.realityCheck` waits with safer play, P5.)
- `GET /winners?cursor&q=` (q = product name or code) → `{dropId, code, productName, imageSmall, imageMedium,
  referencePriceSantim, category, winnerHandle, winnerPhoneMask, winnerBidsUsed, winnerSpentSantim, closedAt,
  deliveryPhotoUrl}` (mask only if opted in; photo only if consented).
- Claim: `POST /awards/{dropId}/claim {contactPhone, recipientName?}` (422 NAME_REQUIRED / NAME_LOCKED);
  re-POST until DELIVERY_AGREED, then 409 INVALID_STATE; `Claim.recipientName` nullable while UNCLAIMED,
  `nameEditable`, `detailsEditable`, `confirmedAt`, `showDeliveryPhoto`; `PUT /awards/{dropId}/photo-consent {show}` + Idempotency-Key → 200 Claim.
  Admin: `publicPhotoUrl`, separate from `proof.photoUrl`.
- Share: `GET https://<shareHost>/d/{code}` (OG HTML, 302 to `<webHost>/drop?code=`); `GET /drops/{id}/share`'s
  `url` has `pattern: ^https://`.

### A8. Me, inbox, preferences
- Me adds: `phoneMaskedOwn`, `verification` (SMS | TELEBIRR_KYC), `stats {dropsJoined, wins, monthWins}`,
  `onboarding {dropJoined, checklistHidden}`, `pendingClaim {dropId, code,
  productName, status, claimDeadline} | null`, `entryFeeAcknowledged`, `handleChangeableAt`, `unreadNotifications`.
  `displayName` nullable; `freeTokens` deprecated.
- `GET /me/drops?tab=active|finished&cursor` → rows `{dropId, code, status, postponedFromStartAt, startAt, deadlineAt, product {name,
  imageSmall, category, referencePriceSantim}, mine {bidsUsed, maxBids, spentSantim, isLeader, nextFeeSantim},
  leaderHandle, outcome {won, refundedSantim, claimStatus}}`. Active: live first, then soonest start; finished:
  newest end first.
- `GET /me/notifications?cursor&unread=true` → `{items, nextCursor, unreadCount}`; item `{id, type, createdAt,
  readAt, dropId, dropCode, productName, params {handle, amountSantim, startAt, nextFeeSantim, status}}`. Types:
  OUTBID (one per drop, updated in place, unread again), PRIZE_WAITING, DROP_STARTING, WINNER_ANNOUNCED (participants
  only), DROP_CANCELLED, DROP_POSTPONED (params `startAt` = the new start, `previousStartAt`), CLAIM_UPDATE, DEMO_CREDIT (TOPUP_RECEIVED in phase 2). Kept 90 days.
  `POST /me/notifications/read {ids} | {all: true, upTo: <newest id the client has seen>}` + Idempotency-Key → 204
  (`upTo` keeps rows that arrived after the user last looked unread).
- Preferences add `homeChecklistHidden`. Sound stays on the device.

### A9. Ledger
- LedgerEntry adds `group` (TOPUP | ENTRY | BID | REFUND | OTHER; TEST_CREDIT → TOPUP, ADMIN_ADJUSTMENT → OTHER),
  `reference` (bid `DRP-7K2Q9-B04`, entry `DRP-7K2Q9-E`, a refund carries the reference it refunds, demo
  `DEMO-xxxxxx`, adjustment `ADJ-xxxxxx`; telebirr `TB-…` in phase 2), `dropCode`, `productName`, `bidNumber`.
  `label` stays as the fallback.
- `GET /wallet/ledger?group=&q=` (q = reference prefix, case-insensitive), on the existing cursor.
- *As built (B24, contract 0.13.12):* `TB-`/`DEMO-`/`ADJ-` end with the last 6 hex of the entry's ref id (the order,
  the demo credit's ref, the approval), and a TOPUP_CREDIT carries `TB-…` now; a DISPUTE_REFUND carries its debit's
  reference and drop (`dropId` too); `q` also reads a whole drop code as by-code does (drop-frontend, 28 Nov 2026:
  nothing else). The five fields are required.

## Appendix B — drop-frontend's contract requests

| Request | Where it lands |
|---|---|
| 001, 002, 003, 004, 007, 016 | done (001's shared responses tidied in B18) |
| 008 | moot |
| 005 | B21 (paused fields, ms, ping rule) |
| 006 | B18 (`$defs/base.type`) |
| 009 | B18 (`/config` consent and links) |
| 010 | B18 (`X-Server-Time`, CORS) |
| 011 | B23 (winners, photo consent) |
| 012 | B19 (imageSmall, imageMedium) |
| 013 | B23 (https share page) |
| 014 | phase 2 |
| 015 | waits with safer play (O20, P5); the shape agreed in topic 4 is kept for then |
| 017 | B23 (bid receipts) and B19 (endedAt) |
| 018 | B18 |
| 019 | B20 (the phase kinds it relies on: B26) |
| 020 | B21 (written for every keyed route) |

## Appendix C — drop-frontend's owner-list numbers → this list

drop-frontend's O1→O30 · O2→O9 · O3→O10 · O4→O35 · O5→O13 · O6/O25/O26→O14 · O7→O34 · O8→O8 · O9→O1 · O10→O2 ·
O11→O15 · O12/O34→O16 · O13→P1 · O14/O31→O23 · O15/O23→O21 · O16→O7 + O3 · O17/O18/O19→O28 (+ O6 for the funding
gate) · O20→O4 · O21→O5 · O22→O27 · O24→O22 · O27→O26 · O28→O19 · O29→O29 (+ O15) · O30→O20 · O32→O24 · O33→O25 ·
its P1→P2. Its F1–F5 are O37–O41 here.
