# DROP — Product Requirements Document v2.0

2026-11-18 · Bereket · Telebirr mini-app · Status: Draft for review

> **Status note (19 Nov 2026):** the design review (TDD §0) introduced an **ETB 10 entry fee**, a **one-tap bid button**, a **practice drop**, and **prize claim by phone call**. These are not yet reflected below. Until this PRD is updated, follow TDD v1.2 §0 for these points (now in v1.3). **22 Nov 2026:** there are no returns to telebirr (ADR-016); this PRD says so below. The entry fee is configurable per drop (`entry_fee_santim`, 0 = free), so both versions can be built. **26 Nov 2026:** paid bids only (O36, ADR-F09, request 018): there are no free bid tokens, in any phase; every bid is paid from the DROP balance. Where a section below mentions free tokens (§1.1, §4.6, §6, §7.3, §10.1, §11.2), this wins. **26 Nov 2026 (B16c):** the way in is a phone number and an SMS code, permanently and in production too (ADR-018); §1.1 (Channel), §5.1 (principle 1), §7.1 (item 6) and §7.2 (18+) are rewritten to it. **27 Nov 2026 (B26a):** no maximum drop length and no safety stop; the clock's last phase is "Last call", 0:10 from 60 min, and the shortest reset is 10 s (ADR-020, the owner's O4/O18); §1.1 (Clock), §4.1 (rule 5), §4.3 and §8 (the drop scheduler) are rewritten to it. The funding gate (§9) is B25's. **29 Nov 2026 (B20c):** safer play is off in phase 1 (O20, ADR-021); §7.2 and S7 are rewritten to it (the owner's wording). **3 Dec 2026 (B25a):** there is no funding gate (O6, ADR-020 §4): a drop starts at its time however many joined, an admin postpones a drop by hand (two admins; entries carry over, nothing is refunded), and an entry fee is refunded only when the drop is cancelled; a drop that ends with no bid refunds nothing. Where §9 (items 2–3, the funding gate) and §11's "≥ funding gate" metric say otherwise, this wins; §9's break-even maths still guide which drops to run.

## 1. Product summary

**DROP** is a scheduled, live product auction that runs as a **telebirr mini-app**. Users join an upcoming auction for free, then place a limited number of paid bids while it is live. Each bid restarts the countdown. When the countdown reaches zero, **the last person who bid wins the product, free of charge**.

**One-line pitch (for users):** *"Join a drop, bid at the right moment, and be the last one standing to take the product home."*

### 1.1 Decisions locked for v2 (replace all earlier versions)

| Topic          | v2 decision                                                                                                                                      | Replaces                                                                               |
|----------------|--------------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------|
| Channel        | Telebirr mini-app (H5). **Login with a phone number and an SMS code** (ADR-018: permanent, production too); telebirr login and payments come in phase 2. SMS and telebirr push for notifications only. | Standalone web + OTP + React Native (PRD v1); SMS/VAS channel (Ethio Telecom proposal); telebirr-only login (PRD v2.0 draft) |
| Joining        | Join with the drop's entry fee from registration opening **until the clock runs out**, also while live; closed while paused (ADR-019, O3; B20a). The first join asks once that entry fees aren't refunded (B20b; wording the owner's to approve). | Paid participation fee (proposal)                                                      |
| Bid fee        | **Gentle rising ladder**, 10 bids max per user per auction. Default ETB 2, 3, 5, 8, 10, 15, 20, 25, 30, 40 (**max ETB 158 per auction**).        | Flat ETB 5 (PRD v1); ETB 1 → 3,000 (demo); 1 → 1,280 doubling (proposal)               |
| Clock          | **Step-down timer**: each bid resets the clock; the reset length shrinks in phases (5:00 → 3:00 → 1:00 → 0:30 → 0:10 "Last call"). No safety stop. | 10-second reset (PRD v1, demo); undefined step-down (proposal)                         |
| Winner         | Last valid bidder wins the product **free**. No final price.                                                                                     | Winner pays final price (PRD v1)                                                       |
| Price counter  | Removed. The screen shows *bids placed*, not an "auction price", because nobody pays a price.                                                    | ETB 1 increment per bid                                                                |
| Double bid     | Removed from v1.                                                                                                                                 | PRD v1                                                                                 |
| Currency shown | ETB everywhere. No "coins" or "credits".                                                                                                         | Coins (proposal), credits (PRD v1)                                                     |
| Wallet         | DROP balance topped up from telebirr. It can only be spent on drops. **No returns to telebirr, no withdrawals, no transfers.**                  | "Refund and withdrawal" (proposal)                                                     |
| Free bids      | Every verified user gets free bid tokens that work exactly like paid bids (see §7.3).                                                            | —                                                                                      |

### 1.2 Goals

1.  Live auctions that feel exciting but are **simple enough to understand in 10 seconds**.

2.  **Bounded spend**: no user can lose more than ETB 158 in one auction, and daily and monthly limits apply.

3.  **Provable fairness**: no house bidders, a public bid log, and server time decides.

4.  Pass Ethio Telecom whitelisting and regulator review.

5.  Unit economics where the bid fees across an auction cover the product, delivery and fees.

### 1.3 Non-goals (v1)

Auto-bidding, double bid, multi-winner auctions, user-to-user transfers, cash-out (to telebirr or anyone else), crypto, and a standalone native app.

## 2. Lessons from the market

### 2.1 Who failed and why

| Company                                            | What happened                                                                                                                                                                                         | Lesson for DROP                                                                                                                            |
|----------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------|
| **Swoopo** (Germany/US, 2005–2011)                 | The category pioneer and venture-funded. Profitable per auction, but the parent went bankrupt in March 2011.                                                                                          | Per-auction profit is not a business; retention is.                                                                                        |
| **~150 copycat sites** (2009–2011)                 | Shut down or went bankrupt within about two years.                                                                                                                                                    | Easy to copy, hard to sustain. Differentiate on trust.                                                                                     |
| **MadBid** (UK/EU, 2008–2018)                      | Grew fast, then faced repeated UK advertising-regulator (ASA) rulings against "up to 80% off" savings claims, was reported as the UK's most-complained-about company, and closed in August 2018.      | Never advertise savings you can't prove. Complaints kill you before regulators do.                                                         |
| **PennyBiddr, ArrowOutlet** (US)                   | Shut down by the Washington Attorney General for bot and shill bidding.                                                                                                                               | Zero house bidding, and prove it publicly.                                                                                                 |
| **Dibzees** (US)                                   | Closed partly because Apple wouldn't approve its app.                                                                                                                                                 | The platform gatekeeper (for DROP, telebirr) decides your fate. Build for their compliance team.                                           |
| **China's "one-yuan" product raffles** (2015–2017) | Users paid one yuan per number for a chance at cars and iPhones. Media described them as online gambling rings; one user reportedly spent about 160,000 yuan of savings in a week chasing a Mercedes. | A free-product model with small repeated payments is exactly what regulators call a lottery. Hard spend caps and free entry are essential. |

### 2.2 Who survived and why

| Company                            | What they did right                                                                                                                                                                                                                                                                                                      |
|------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **DealDash** (US, since 2009)      | Still operating; traffic of about 1.2–1.6M visits/month in late 2025–early 2026 (Semrush). Lets losers apply spent bids toward buying the item, offers free shipping, 24/7 support, a 90-day guarantee, and runs heavy TV advertising. It still faces gambling and deceptive-marketing complaints, so survival ≠ safety. |
| **QuiBids** (US)                   | Survived the 2011 shake-out by adding Buy-Now (loss recovery), beginner-only auctions, win limits, and auctioning bid packs.                                                                                                                                                                                             |
| **UK prize-competition operators** | A market of about £1.3bn a year that operates legally by offering a genuine **free entry route** or a real **skill** element. Since Nov 2025 they follow a government voluntary code (clear rules, genuine free entry, fair prize awarding).                                                                             |
| **HowLow** (Ethiopia, live now)    | Lowest-unique-bid auctions on telebirr web and mini-app, about 41,000 bids across 16 live auctions (Nov 2026). Shows telebirr will host this category. Weak points: generic terms, no public rules page and no winners list.                                                                                             |

### 2.3 The pattern

**What separates survivors from failures:**

1.  **Bounded loss.** Users never feel they lost a lot (DROP: ladder cap of ETB 158 plus daily and monthly limits).

2.  **A way to not lose.** Loss recovery (Buy-Now) or a free entry route (DROP: free bid tokens in v1, spent-fee credit toward buying the product in v1.1).

3.  **Visible fairness.** Real winners, a public log, no bots, and server time.

4.  **Honest marketing.** No unprovable "X% off" claims.

5.  **Retention mechanics for losers.** Beginner auctions, small frequent prizes, and a friendly loss screen.

6.  **A strong distribution partner** whose compliance team you design for (telebirr).

7.  **Excellent operations.** Real products delivered fast, quick support, and transparent refunds.

## 3. Users and goals

| Persona                                  | Context                                                               | What they need from DROP                                                     |
|------------------------------------------|-----------------------------------------------------------------------|------------------------------------------------------------------------------|
| **Abel**, 23, university student, Addis  | Low-end Android, telebirr Level 1, data bundles, plays in the evening | Understand the rules instantly; small bids; never surprised by a charge      |
| **Selam**, 34, shop owner, regional town | 3G/4G with drops, busy, checks phone between customers                | Reminders before start; generous timer; clear result even if she disconnects |
| **Dawit**, 41, office worker             | Wants a fridge or TV for the family; skeptical of "scams"             | Proof that winners are real, delivery is real, and nobody is cheating        |
| **Ops team** (internal)                  | Runs 1–5 drops per day                                                | Schedule products, monitor live, verify winners, deliver, handle complaints  |
| **Ethio Telecom / regulator** (external) | Reviews and audits                                                    | Rules, limits, logs and reports on demand                                    |

**User jobs, in order:** (1) *See what's dropping and when* → (2) *Join in one tap* → (3) *Get reminded* → (4) *Bid at the right moment without fumbling* → (5) *Know immediately if I won* → (6) *Get my product* → (7) *Trust that it was fair.*

## 4. Auction rules

### 4.1 Rules as the user sees them (must fit on one screen)

1.  **Join** (the drop's entry fee) before the drop starts or while it is live, until the clock runs out.

2.  When the drop is live, **each bid restarts the clock**.

3.  **Each bid costs a little more** than your last one. You get **10 bids max**, so the most you can spend in one drop is **ETB 158**.

4.  **When the clock hits zero, the last bidder wins the product, free.**

5.  The clock gets shorter as the drop goes on: 5 min → 3 min → 1 min → 30 sec → 10 sec ("Last call").

6.  Bid fees are not refunded, but if a drop is cancelled, everyone gets every birr back.

### 4.2 Fee ladder

| Bid \#       | 1   | 2   | 3   | 4   | 5   | 6   | 7   | 8   | 9   | 10  |
|--------------|-----|-----|-----|-----|-----|-----|-----|-----|-----|-----|
| Fee (ETB)    | 2   | 3   | 5   | 8   | 10  | 15  | 20  | 25  | 30  | 40  |
| Total so far | 2   | 5   | 10  | 18  | 28  | 43  | 63  | 88  | 118 | 158 |

**Ladder guardrails (enforced by the system when admins configure a drop):**

- Each step ≤ 1.7× the previous step (no doubling).

- Highest single fee ≤ ETB 50.

- Ladder total ≤ ETB 200 per user per drop (a policy ceiling; changing it requires compliance sign-off).

- One ladder per drop, published before registration opens, and never changed after the first registration.

- A free bid token (§7.3) replaces the fee of whatever bid number it is used on.

Why gentle: in the demo's ladder, 96% of the maximum spend sat in the last four bids. Here the last four bids are 72% of a far smaller total (ETB 115 of 158), so a user who "goes all in" loses at most ETB 158.

### 4.3 Step-down timer

The clock **starts at 5:00** at the scheduled time. Every valid bid **resets** the clock to the current phase's reset length:

| Phase       | Time since start | Reset length | Shown as      |
|-------------|------------------|--------------|---------------|
| 1 · Warm-up | 0–20 min         | 5:00         | 🟢 Warm-up    |
| 2 · Heating | 20–35 min        | 3:00         | 🟡 Heating up |
| 3 · Hot     | 35–45 min        | 1:00         | 🟠 Hot        |
| 4 · Final   | 45–60 min        | 0:30         | 🔴 Final      |
| 5 · Last call | 60 min +       | 0:10         | 🔴 Last call  |

- Phase boundaries are configurable per drop but published before registration.

- **A phase change never shortens a running clock.** The new reset length applies from the next bid.

- The app announces the next phase 60 seconds ahead ("Final phase in 1:00, the clock will drop to 30 sec").

- **No safety stop** (ADR-020, 27 Nov 2026): a drop has no maximum length. Admins can still pause or cancel it (two approvals).

- Because every user has at most 10 bids, every drop is guaranteed to end.

- 10 seconds is the minimum reset ("Last call"), not less, so a bid sent on a slow 3G connection still arrives in time.

### 4.4 Bid validity

A bid is valid only if, **at the moment the server records it**:

- the drop is LIVE and the server clock is before the deadline;

- the user is registered in the drop (before the start or while it is live: ADR-019), is verified, and is not paused by a limit, self-exclusion or suspension;

- the user is **not already the leader** (no outbidding yourself);

- the user has bids left (fewer than 10 used);

- the user has enough balance or a free token for this bid's fee;

- the request has not been processed before (idempotency).

Rejected bids are never charged and never reset the clock. The user always sees why ("Too late: the clock reached zero 0.4 s before your bid arrived").

### 4.5 Winner

- The **last valid bid** recorded before the clock reaches zero wins. No randomness is involved.

- Ties are impossible: the server records bids in a strict sequence.

- The winner gets the product **free**, including delivery in Addis Ababa; elsewhere, pickup at a partner point or delivery at cost (published per drop).

- To claim, the winner's telebirr KYC name must match the delivery recipient's ID. They have 14 days to claim, or the product returns to the pool and this is published.

- **No bids at all:** the drop ends with no winner and the product moves to a later drop.

### 4.6 Cancellation

If a drop is cancelled after it starts (product problem, system fault, regulator instruction), **every bid fee in that drop is refunded automatically to DROP balances within 1 hour**, free tokens are restored, and a public notice explains why.

## 5. User experience

### 5.1 UX principles

1.  **Quick sign-up.** A phone number and a 6-digit SMS code. A new number then picks a handle, ticks 18+ and accepts the rules on one screen (A4), and is signed in. No password and no name: the prize claim asks for a name (ADR-018; this replaces "zero sign-up, no OTP", which assumed a telebirr login).

2.  **One screen, one job, one big button.** Every screen has exactly one primary action.

3.  **The price is always on the button.** "Bid · ETB 5", never just "Bid". No coins, credits or chances.

4.  **Show the worst case first.** Before the first bid in a drop, show the maximum the user can spend (ETB 158) and what they've spent so far.

5.  **The clock and the button never scroll away.** In a live drop they're pinned in a bottom bar.

6.  **Fast, but not accidental.** Bidding is *press-and-hold* (0.5 s, with a filling ring), not a tap and not a pop-up. That stops pocket taps without slowing anyone down.

7.  **Always tell people where they stand:** *You're leading* (green), *You've been outbid* (amber), *Bids left: 6*, *Spent: ETB 28 of 158*.

8.  **Losing gracefully.** The result screen is honest, kind and useful: what you spent, who won (pseudonym), and the next drop.

9.  **Amharic first.** Amharic is the default; English and Afaan Oromo follow. Copy is written by native copywriters, not machine-translated.

10. **Works on bad networks.** Under 300 KB first load, a skeleton screen, an automatic reconnect banner, and the server state always wins.

### 5.2 Core flows

**A. First visit → joined (target: 3 taps, under 20 seconds)**

telebirr home → *DROP* mini-app → one-time consent screen (age 18+, rules summary, privacy) → Home → tap a product → **Join drop (free)** → "You're in! We'll remind you 15 min and 1 min before."

**B. Get ready**

The Waiting room shows a countdown to the start. Below it is a **readiness card**: "Your balance covers 6 of 10 bids. Top up ETB 100 to be ready for all 10." One tap opens the telebirr payment sheet for that amount and returns straight to the Waiting room.

**C. Live bidding**

A reminder push or SMS deep-links to the Live room → the user watches the clock → holds **Bid · ETB 2** → the button ring fills and the screen says *You're leading* → someone else bids and the screen turns amber, *Outbid*, with the next price on the button ("Bid · ETB 3").

**D. Result**

Clock hits 0 → a full-screen result within 1 s. *Win:* "You won the Galaxy A17!", then *Claim my prize*. *Lose:* "Selam_42 won. You placed 4 bids (ETB 18). Next drop: LG TV, tonight 8:00 PM", then *Join*.

**E. Claim prize**

Confirm name (prefilled from telebirr KYC) → choose delivery or pickup → confirm phone → track status (Preparing → Out for delivery → Delivered, with a photo).

### 5.3 Screens

**S1 · Home — "Today's drops"**

- Top: DROP balance (tap → Wallet) and free bids available (🎟 2).

- Tabs: **Live now · Upcoming · Results**.

- Card: product photo, name, "Starts 8:00 PM" or a live clock, number joined, and a **Join** or **Enter** button.

- A "Recent winners" strip with real pseudonymous winners and delivery photos (consented).

**S2 · Product / drop detail**

- Photos, specs, condition, warranty and delivery terms; reference price with source and date.

- "How this drop works": the 6 rules from §4.1 as icons.

- Expandable fee ladder.

- Primary: **Join drop · Free**.

**S3 · Waiting room** (joined, not started)

- A big countdown to start and the number of people joined.

- Readiness card with top-up.

- Toggle: "Remind me by SMS too".

- Secondary: *Leave drop*.

**S4 · Live room** (the most important screen)

    ┌──────────────────────────────┐
    │ ←  Galaxy A17        🟠 Hot  │
    │      [ product photo ]      │
    │  Leader: Abel_77 · 312 bids  │
    │ ── Live feed (last 5) ─────  │
    │  Abel_77     8:41:02 PM     │
    │  Meron_19    8:40:55 PM     │
    │  …                           │
    ├──────────────────────────────┤  ← pinned bar
    │        0:47                  │  big clock, red under 0:10
    │  You've been outbid          │  status line
    │  Bids left 6 · Spent ETB 18  │
    │  [ HOLD TO BID · ETB 10 ]    │  press-and-hold
    └──────────────────────────────┘

- The button is **disabled with a reason** when you're leading ("You're leading"), out of bids ("All 10 bids used"), or short of balance ("Top up to bid", which opens an inline top-up).

- **First bid in a drop only:** a bottom sheet says "You can spend up to ETB 158 in this drop. Bids aren't refunded unless the drop is cancelled." Buttons: *Got it, bid ETB 2* / *Not now*.

- The phase banner slides in 60 s before a phase change.

- Haptic feedback on accepted bids, and a distinct haptic when outbid.

- If the connection drops, a grey banner says "Reconnecting… Your bids are safe", the button is disabled, and the app re-syncs from the server snapshot when it reconnects.

**S5 · Result**

- Won: confetti, *Claim my prize*, share card (optional).

- Lost: name of winner, your bids and spend, **total bids in this drop**, *See the full bid log*, *Next drop*.

- Cancelled: "This drop was cancelled because … ETB X is back in your balance."

**S6 · Wallet**

- Balance; **Top up** (presets: 50, 100, 200, 500 within limits); history in plain language ("Bid \#3 · Galaxy A17 · −ETB 5").

- Before the payment sheet opens, say that **a top-up can't be returned to telebirr**. There is no return action.

- A payment that arrived over the limit shows as *paid, waiting*: "it will be added when your balance has room".

**S7 · My limits** (reachable from Wallet and Profile; hidden while safer play is off, phase 1)

- Daily and monthly spend limits (defaults ETB 300/day, ETB 2,000/month; the user can lower them instantly, and raising them takes effect after 24 h).

- Take a break: 24 h, 7 days or 30 days. Self-exclusion: 6 months.

- "This month you spent ETB 240 and won 0 drops."

**S8 · Fairness & rules**

- The full rules, fee ladders, timer phases, the public bid log per drop, winners list, and the "No house bidding" pledge.

**S9 · Help**

- FAQ, chat or call, and *Report a problem with this drop* (prefills the drop id and your bid receipts).

### 5.4 Notifications

| Trigger                    | Channel             | Copy (EN source)                                              |
|----------------------------|---------------------|---------------------------------------------------------------|
| Joined                     | In-app              | You're in! Drop starts 8:00 PM.                               |
| 15 min before              | Push + SMS (opt-in) | Galaxy A17 drop starts in 15 min. Top up now so you're ready. |
| 1 min before               | Push                | Starting in 1 minute — tap to enter.                          |
| Outbid (app in background) | Push                | You've been outbid on Galaxy A17. 0:28 left.                  |
| Result                     | Push + SMS          | You won! / Galaxy A17 was won by Abel_77.                     |
| Limit near                 | In-app              | You've used 80% of today's limit.                             |

No marketing pushes between 11 PM and 7 AM, and never more than 3 marketing messages a week.

### 5.5 Usability targets

- 90% of first-time testers can explain the rules after reading S2 (5-question test).

- Time from opening the mini-app to joining a drop under 20 s (median).

- Mis-bid complaints ("I didn't mean to bid") under 0.1% of bids.

- Live room is usable at 360 × 640 px with 200 ms+ latency.

- Test with 10 users in Addis and 10 in a regional town before the pilot.

## 6. Wallet, payments and refunds

- **DROP balance** is held in ETB and can only be spent on bids. It has no cash-out and no transfers, and it doesn't expire.

- **Top-up** goes through a telebirr payment order inside the mini-app. Preset amounts are 50, 100, 200 and 500, plus a custom amount. The balance is credited **only after a verified telebirr payment notification**.

- **Maximum DROP balance: ETB 1,000.** This keeps stored value small and sits well under telebirr Level-1 limits.

- **No returns to telebirr:** DROP never sends money back to telebirr, at a user's request or automatically. Exceptional cases (a closed or suspended account, a long self-exclusion, a legal or regulator order) are handled by finance, by hand, outside DROP, and two admins record the debit.

- **A payment over the limit waits:** an open top-up reserves room under the ETB 1,000 limit. A payment that still doesn't fit when it arrives is held as *paid, waiting* and added automatically once the balance has room.

- **Free bid tokens** are not money. They are tracked separately, never convert to ETB, and expire after 30 days.

- **Spend order:** if the user holds a free token, the app asks once per drop, "Use free bids first?" (default yes).

- **Ledger:** every balance change is an append-only ledger entry (top-up, bid fee, refund, adjustment). There is no direct balance editing.

- **Refunds:** always into the DROP balance. Automatic and full when a drop is cancelled. Disputes are reviewed within 48 h, and a bid fee is refunded if the system was at fault (e.g. a server error after a charge).

- **Receipts:** every bid has a receipt id the user can see in history and quote to support.

## 7. Fairness, trust and responsible play

### 7.1 Fairness guarantees (published on S8)

1.  **No house bidding.** DROP, its staff, contractors, suppliers and their households may not register or bid. This is enforced by ID and device checks and audited monthly.

2.  **No bots.** Simulated bidders never exist in production. Automated bidding tools are banned, and rate limits and behaviour checks are enforced.

3.  **Server time decides.** The bid receipt shows the server timestamp and sequence number.

4.  **Public bid log** for every drop: pseudonym, sequence number and server time for every bid (public once the drop ends; while it runs, only its players read it: ADR-019 §4, B21b). A daily hash of all bid logs is published so nobody, including DROP, can edit history after the fact.

5.  **Real winners.** A winners page shows the pseudonym, product, date and delivery photo (with consent).

6.  **One person, one account.** An account is a phone number proved by an SMS code, and a number holds one account (ADR-018); duplicates are detected and blocked. Accounts are tied to the telebirr KYC identity once phase 2's telebirr login links to them (how: decided after the demo).

### 7.2 Responsible play (off in phase 1)

Phase 1 plays demo money only, and one server setting (`SAFER_PLAY_ENABLED`) switches safer play off: no daily or monthly limits, no breaks, no self-exclusion, no reality check, and S7 is hidden. Spend is still counted. It comes back before real money, or sooner if Ethio Telecom asks (P5). Still on in phase 1: 18+, the per-drop cap, no top-ups in the final phase, no "win big" language, exclusions set by DROP operations, monitoring.

- **18+ only**: a tick at sign-up (O9; no date of birth). A real age check (telebirr KYC or another), covering the accounts that only ticked, is a condition before paid bidding or top-ups go on in production (ADR-018 Decision 8).

- **Per-drop cap:** 10 bids and ETB 158.

- **Default limits** (when safer play is on): ETB 300/day and ETB 2,000/month. Users can lower them instantly; raising them takes 24 h.

- **Reality check** (when safer play is on): after every 3 drops lost in a row where the user spent more than ETB 100, show a pause screen: "You've spent ETB X over the last 3 drops without a win. Take a break?"

- **Take a break** (24 h, 7 days, 30 days) and **self-exclusion** (6 months, cannot be undone early) (when safer play is on).

- **No top-ups during the final phase** of a drop. Top up before, not in the heat of the moment.

- **No marketing** to users on a break or self-excluded, and no "win big" language anywhere.

- **Monitoring:** flag users in the top 1% by spend for an ops review; report monthly what share of revenue comes from the top 5% of spenders.

### 7.3 Free bid route

Every verified user receives **1 free bid token per day** (maximum 3 held, valid 30 days). A token can be used for **any** bid number in any drop and works exactly like a paid bid: same clock reset, same chance to win, same 10-bid cap.

The purpose is to give everyone a genuine way to take part without paying. UK prize-competition law uses this kind of free entry route to keep promotions outside lottery rules. Ethiopian counsel must confirm whether a similar route helps here (see §10). Free bids are shown with the same prominence as paid bids, never hidden.

## 8. Admin and operations

| Module               | Must do                                                                                                                                                                                                                   |
|----------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Products**         | Create and edit products, photos, specs, condition, warranty, supplier, acquisition cost, stock, and reference price **with evidence** (3 retailer quotes and dates).                                                     |
| **Drop scheduler**   | Pick a product, start time, ladder, timer phases and registration window (no safety stop: ADR-020). The system calculates the break-even number of bidders (§9) and **blocks scheduling** if the ladder breaks the guardrails in §4.2. |
| **Live monitor**     | Real-time bids/sec, connected users, latency p95, rejected-bid rate, leader, phase and clock. **Pause** (with a reason, two people) and **cancel** (with a reason, two people, automatic refunds).                        |
| **Winner desk**      | KYC match, delivery or pickup booking, proof of delivery with photo, and a 14-day claim timer.                                                                                                                            |
| **Wallet & refunds** | Ledger viewer, finance cases, dispute cases, manual adjustments (reason + second approver, never above ETB 1,000).                                                                                                         |
| **Users**            | Search, KYC level, limits, breaks and exclusions (read-only to ops), suspensions, duplicate-account review.                                                                                                               |
| **Reports**          | Per drop: registrations, active bidders, bids, fees collected, free tokens used, product and delivery cost, net, winner, delivery status. Monthly: compliance pack for Ethio Telecom and the regulator.                   |
| **Feature flags**    | Paid bidding, top-up, free tokens, new channels. Changes need two approvals and a recorded clearance reference.                                                                                                           |
| **Audit**            | Every admin action is logged and tamper-evident (hash-chained) and visible to the compliance role.                                                                                                                        |

**Roles:** Admin, Ops, Finance, Support, Compliance (read-only + flags). Least privilege; nobody can both schedule a drop and approve its cancellation.

## 9. Economics and auction funding rules

With a free product, **all revenue comes from bid fees**. A drop breaks even when:

`active bidders × average spend per bidder × (1 − payment & tax rate) ≥ product cost + delivery`

Average spend depends on how many bids people use: 2 bids = ETB 5, 4 bids = ETB 18, 6 bids = ETB 43, all 10 = ETB 158.

**Break-even active bidders** (assuming 5% for payment fees and tax, ETB 500 delivery; all costs are placeholders to replace with real quotes):

| Product (est. cost)          | Avg spend ETB 18 (4 bids) | Avg spend ETB 43 (6 bids) |
|------------------------------|--------------------------:|--------------------------:|
| Blender (ETB 12,000)         |                      ~730 |                      ~310 |
| Galaxy A17 (ETB 33,000)      |                    ~1,960 |                      ~820 |
| 55" TV (ETB 150,000)         |                    ~8,800 |                    ~3,700 |
| Fridge (ETB 120,000)         |                    ~7,050 |                    ~2,950 |
| Electric car (ETB 5,600,000) |                  ~327,000 |                  ~137,000 |

**What this tells us:**

1.  **Start with small, popular products** (ETB 5,000–40,000). Big prizes need audiences DROP won't have in v1, so **no cars in v1**.

2.  Because joining is free and no money moves until someone bids, DROP can **postpone a drop with zero harm** if registrations are too low.

3.  **Funding gate:** at T−30 min, if registrations \< break-even bidders ÷ expected activation rate (start with 50%), postpone the drop and notify everyone. No one is charged.

4.  **Once a drop starts, it is always awarded.** If fees fall short, DROP absorbs the loss. Track the *funding ratio* (fees ÷ cost) per drop.

5.  Revenue concentration is a health metric. If most revenue comes from a few heavy spenders, the model is failing users even if it makes money.

## 10. Legal gates and risks

*Not legal advice. Every item below needs Ethiopian counsel's sign-off before paid features are switched on.*

### 10.1 Feature gates (backend-enforced flags, default OFF)

| Flag                        | Allows                                              | Needs                                                                                                     |
|-----------------------------|-----------------------------------------------------|-----------------------------------------------------------------------------------------------------------|
| `TOPUP_ENABLED`             | Real telebirr top-ups                               | Telebirr merchant contract, legal opinion                                                                 |
| `PAID_BIDDING_ENABLED`      | Bids charged to DROP balance                        | Written regulator position (Ethiopian Lottery Service and/or Ministry of Trade) and telebirr whitelisting |
| `FREE_TOKENS_ENABLED`       | Daily free bid tokens                               | Can launch first (free-to-play pilot)                                                                     |
| `PRIZE_FULFILLMENT_ENABLED` | Shipping real prizes                                | Tax treatment confirmed                                                                                   |
| `WINNER_PAYS_PRICE`         | Switches to "winner pays final price"               | Kept as a pivot option if the regulator requires it                                                       |
| `SPENT_FEE_CREDIT`          | Losers can use fees spent toward buying the product | v1.1 consumer-protection option                                                                           |

### 10.2 Key risks

| Risk                                          | Why                                                                                                                                            | Mitigation                                                                                                                                                             |
|-----------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Classified as a lottery / game of chance**  | Paying for a chance at a free product is the classic lottery shape. The "free product" choice makes this **the highest-risk version** of DROP. | Free bid route (§7.3); bounded spend; deterministic, published rules; regulator letter before paid launch; `WINNER_PAYS_PRICE` and `SPENT_FEE_CREDIT` ready as pivots. |
| **Telebirr refuses or later removes the app** | Telebirr is under a December 2025 order to block betting flows.                                                                                | Lead with compliance: rules, limits, logs, a monthly report and the regulator letter. Show how DROP differs from betting.                                              |
| **Prize taxation**                            | Proclamation 1395/2025 taxes winnings from games of chance, including prize draws.                                                             | Confirm with the Ministry of Revenue and decide who bears the tax; disclose it in the rules.                                                                           |
| **Data protection**                           | Proclamation 1321/2024: register with the Ethiopian Communications Authority and keep personal data in Ethiopia.                               | Host in Ethiopia; data-protection impact assessment; minimal data collection.                                                                                          |
| **Consumer complaints**                       | Losers feel cheated, the core failure mode of the category.                                                                                    | Clear rules, a loss screen, limits, fast support, public logs.                                                                                                         |
| **Product cost overruns**                     | Too few bidders for the prize.                                                                                                                 | Funding gate (§9), small products first.                                                                                                                               |
| **Fraud**                                     | Multi-accounting, collusion, bots.                                                                                                             | KYC binding, device checks, rate limits, anomaly alerts.                                                                                                               |

## 11. Metrics, launch plan and acceptance criteria

### 11.1 Metrics

| Type       | Metric                                       | Target (pilot) |
|------------|----------------------------------------------|----------------|
| Growth     | Registrations per drop                       | ≥ funding gate |
| Engagement | Activation (registered → placed ≥ 1 bid)     | ≥ 50%          |
| Retention  | Users who join another drop within 7 days    | ≥ 35%          |
| Health     | Share of revenue from the top 5% of spenders | ≤ 30%          |
| Health     | Users hitting their daily limit              | ≤ 5%           |
| Trust      | Complaints per 1,000 bidders                 | ≤ 2            |
| Trust      | Prize delivered within 7 days of claim       | ≥ 95%          |
| Tech       | Bid acknowledgement p95                      | ≤ 500 ms       |
| Tech       | Rejected-bid rate due to system error        | ≤ 0.1%         |
| Business   | Funding ratio (fees ÷ cost)                  | ≥ 1.1 average  |

### 11.2 Launch plan

1.  **Phase 0 – Build & QA (test balance only).** Internal drops and load tests.

2.  **Phase 1 – Free-to-play pilot.** Free bid tokens only, DROP-funded small prizes. This proves the UX, fairness and operations, builds an audience, and gives the regulator and Ethio Telecom something real to review without anyone paying.

3.  **Phase 2 – Capped paid pilot** (after written clearance): 1 drop/day, products under ETB 40,000, 5,000-user cohort, weekly reporting to Ethio Telecom.

4.  **Phase 3 – Scale.** More drops, bigger products, more languages.

### 11.3 Acceptance criteria (excerpt)

- A user can open DROP from telebirr and join a drop with no extra login, in ≤ 3 taps.

- The fee ladder shown on S2 exactly matches the fees charged; the total never exceeds ETB 158 per drop.

- Each valid bid resets the clock to the current phase's length; a phase change never shortens a running clock.

- Users can't bid while leading, after 10 bids, beyond their limits, or with insufficient balance; each case shows its reason.

- A bid that reaches the server after the deadline is rejected, not charged, and doesn't reset the clock.

- The last valid bidder is recorded as winner within 1 s of the deadline and shown to all clients within 2 s.

- Cancelling a live drop refunds 100% of its fees and restores free tokens automatically.

- The public bid log matches the internal bid table, and the daily hash verifies.

- With all paid flags OFF, no ETB can move, even through direct API calls.
