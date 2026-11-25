# 01 · Product description: DROP (V2)

> The source of truth for this handoff is the **V2 design** (canvas pages "V2 · Amharic" and "V2 · English"). V1 is retired; ignore it.
> Design canvas: https://claude.ai/artifact/HrUPZnUf5jjBGAEtbKzqjW

---

## 1. What DROP is, in one paragraph

DROP is a **telebirr mini-app for scheduled product drops**. Each drop is a live countdown for one real prize, for example a phone, a TV or a blender. To take part, a player pays a small **entry fee** (ETB 10). During the live drop, every **bid** costs a small fee that goes up step by step, and every bid **puts the clock back**. When the clock reaches **0:00 with no new bid, the last bidder wins** the prize and pays nothing extra for it. Every bid is public and time-stamped. Spending is capped: one drop can never cost a player more than **ETB 168**.

## 2. Who it is for

| | |
|---|---|
| **Primary user** | Ethiopian adults (18+) who already use telebirr on their phone |
| **Language** | Amharic first (default); English second. Afaan Oromo, Tigrinya and Somali are shown as "Coming soon" |
| **Device** | Android phones, often mid or low end, often on slow or patchy mobile data |
| **Context** | Opened inside the telebirr super app (main channel). A plain web version with phone + SMS code exists as a fallback |
| **Mindset** | Curious but careful with money; needs to see the worst case before paying; trusts what can be checked |

## 3. The core loop

```
Discover a drop → Join (pay ETB 10) → Wait (waiting room) → Bid live → Win or lose → Claim the prize / next drop
```

1. **Discover**: Home and Drops list live and upcoming drops. Each card shows the prize, its value, the clock and the cost.
2. **Join**: the player pays the ETB 10 entry from their DROP balance. If the balance is too low, they top up from telebirr and join in one step. Joining is open **before the start and while the drop is live**.
3. **Wait**: the waiting room counts down and checks that the player is ready (entry paid, balance covers bids, alerts on).
4. **Bid live**: one big button. Each tap places one bid at the player's next price and resets the clock.
5. **End**: the clock hits 0:00 and the last bidder wins.
6. **After**: the winner claims the prize (confirm name + phone, then the DROP team calls to arrange delivery). Everyone else sees the result, their own spend, and the next drops.

## 4. What makes people trust it (non-negotiable product values)

- **Costs before commitment.** Every join screen shows entry fee, bid range and the maximum a drop can cost (ETB 168) *before* the pay button.
- **No surprises.** The fee is non-refundable, and this is said on the detail screen, in the join sheet, and in a one-time consent tick on the first join.
- **No free bids, no rewards for sharing, no bonus credit.** Nothing is given away to pull people in.
- **No watching without paying.** The live room only opens after the entry fee is paid. This keeps the room fair and simple.
- **Fairness you can check.** DROP and its staff never bid in real drops, and there are no bots in real drops. Every bid is logged with server time, nobody can change it, and anyone can open a drop's bid log. There is a daily SHA-256 fingerprint of all bid logs.
- **Play safe by default.** Daily limit (ETB 300) and monthly limit (ETB 2,000), breaks, 6-month self-exclusion, and a reality check every 30 minutes.
- **Privacy.** Other players see only a nickname and a masked number (`+251 9•• ••• •42`), or no number at all if the player hides it.
- **Never ask for the telebirr PIN.** Payments are approved inside telebirr with the player's own PIN. DROP says this on every payment and login screen.

## 5. Design principles (how every screen behaves)

1. **One main action per screen**, always the **mint** button (`#22DDB0`). Secondary actions are outlined or text links.
2. **Light and calm.** White and paper backgrounds, indigo text. No dark backdrops or glowing effects.
3. **Red means live or final, nothing else.** The `LIVE` pill is red. The countdown chip is light with indigo digits and turns **red only in the final phase**. Phases are shown as words, not colours.
4. **The button tells the price.** "Join · ETB 10", "Bid back · ETB 10", "Top up ETB 100 & join".
5. **Smart defaults.** The app works out the next useful step: the Me smart button, "Top up & join" when the balance is low, and "You're in · waiting room" on joined cards.
6. **Never block the live room.** No pop-up sheets in the live room. Costs are explained in the waiting room and the join sheet beforehand.
7. **Plain words, short sentences.** In Amharic, avoid gendered verb forms about other people (use neutral or passive forms).
8. **Big touch targets.** At least 44 × 44 px; main buttons are 56 px tall.
9. **Every list has an empty state**, and every action that waits on the network has a loading state and an error state.

## 6. Channels and sign-in

| Channel | How the player gets in | Notes |
|---|---|---|
| **Inside telebirr (main)** | One tap "Continue with telebirr". telebirr shares the verified name and number after its own consent prompt. No code needed | Fastest path; most players use this |
| **Web / outside telebirr (fallback)** | Phone number → 6-digit SMS code → (new players only) nickname + 18+ | Same flow for log in and sign up |

See `03-flows.md §1` and `02-rules.md §12`.

## 7. Information architecture

**Bottom navigation (4 tabs):** Home · Drops · Winners · Me

**Header on tab screens:** DROP logo or page title on the left; on the right a bell (notifications, with an unread count) and a **wallet chip** showing the balance with a `+` (opens Wallet and top up).

```
Home ─┬─ Your drops strip (returning) ── My drops
      ├─ Get started checklist (first visit) ── Practice / Starter drop
      ├─ Starter drop card (first visit)
      ├─ Stories (How it works · Bid prices · Claiming a prize)
      ├─ Live now cards ── Drop detail / Join live / Live room
      ├─ Starting soon cards ── Drop detail / Join / Waiting room
      └─ Recent winners ── Result
Drops ── all drops (live first, then by start time)
Winners ── latest winner + earlier winners ── Result ── Bid log
Me ─┬─ Profile card + smart button
    ├─ Play: My drops · My wins · Notifications
    ├─ Money: Wallet & top up · Transactions
    ├─ Play safe: My limits · Reality check
    ├─ Account: Language · Drop alerts · Phone visibility · Sound
    ├─ Help: How it works · Practice · Fairness · Help & support
    └─ Log out
```

"My drops" is **not** a tab. It lives on Me, with a "Your drops" strip on Home.

## 8. Screen inventory (V2)

| # | Screen | Design board(s) | Reached from |
|---|---|---|---|
| 1 | Welcome (inside telebirr) | V2Auth | App open, logged out |
| 2 | Phone number | V2AuthPhone, V2AuthPhoneError | Welcome → "Use a different number"; web |
| 3 | Enter code | V2AuthCode, V2AuthCodeError, V2AuthCodeResend | Phone number |
| 4 | New account (nickname + 18+) | V2AuthProfile | First login only |
| 5 | Home | V2Home (returning), V2HomeFirst (first visit) | Tab |
| 6 | Story explainer | V2Story | Home stories, Me → How it works |
| 7 | Practice (3 steps) | V2Practice, V2PracticeQuiz, V2PracticeDone | Checklist, Me, Welcome |
| 8 | Practice on the live screen | A5Practice (live room in practice mode) | Practice step 3 |
| 9 | Starter drop detail | V2Starter | Home (first visit) |
| 10 | Join starter (sheet) | V2StarterJoin | Starter detail, Home card |
| 11 | Drop detail | V2Detail, V2DetailLow, V2DetailJoined | Any drop card |
| 12 | Bid prices (sheet) | A3bPrices | Drop detail, Stories |
| 13 | Join (sheet) | V2Join, V2JoinLive, V2JoinLow | Drop detail, cards |
| 14 | Joining (after telebirr) | V2Joining | Top up & join |
| 15 | You're in | V2Joined | Join |
| 16 | Waiting room | V2Waiting | You're in, cards, My drops |
| 17 | Live room | V2LiveJoined, V2Live, V2LiveLeading, V2LiveLoading, V2LiveFinal, V2LiveLowBal (+ edge states, see 03-screens) | Join live, cards, waiting room at start |
| 18 | Result | V2Result (+ won / cancelled / no winner states) | Drop end, Winners, notifications |
| 19 | Bid log | A8BidLog | Live room, Result, Winners, Fairness |
| 20 | Share sheet | V2Share | Detail, You're in, Starter, Result |
| 21 | Drops | V2Drops | Tab |
| 22 | My drops | V2MyDrops, V2MyDropsFinished, V2MyDropsEmpty | Me, Home strip |
| 23 | Winners | V2Winners | Tab |
| 24 | Me | V2Me, V2MeLanguage, smart-button states (V2MeStates) | Tab |
| 25 | Wallet & top up | V2Wallet | Header chip, Me |
| 26 | telebirr hand-over | B3Telebirr | Any top-up |
| 27 | Transactions | V2Transactions, V2TransactionsEmpty | Wallet, Me |
| 28 | Notifications | V2Notifications, V2NotificationsEmpty | Header bell, Me |
| 29 | Claim: confirm name & phone | E1Confirm | Win result, Me smart button, notification |
| 30 | Claim: we'll call you | E2CallBack | Claim confirm |
| 31 | Claim: prize status | E3Status | Claim, My wins |
| 32 | How it works (full rules) | F3HowItWorks | Drops header link |
| 33 | Fairness | F4Fairness | Me, Winners |
| 34 | My limits (+ break, self-exclude) | F5Limits | Me, Join sheet, Live room |
| 35 | Reality check | F7RealityCheck | Timer / loss streak |
| 36 | Help & support | F6Help | Me, "Problem with this drop?" rows |

Screens 26 and 29–36 were designed in V1 and reused unchanged by V2. They follow the same tokens.

## 9. Glossary (use these words in code and copy)

| Term | Meaning |
|---|---|
| **Drop** | One scheduled live countdown for one prize. Has a code like `DR-7K2Q9` |
| **Entry fee** | ETB 10 (starter: ETB 5) paid to join a drop. Non-refundable unless the drop is cancelled |
| **Bid** | One tap in the live room. Costs the player's next ladder price and resets the clock |
| **Bid ladder** | The fixed price list for a player's 1st to 10th bid in a drop: 2, 3, 5, 8, 10, 15, 20, 25, 30, 40 |
| **Clock** | The live countdown. Server-owned. Each bid puts it back to the current phase's reset value |
| **Phase** | Warm-up (resets to 5:00) → Heating (3:00) → Hot (1:00) → Final (0:30) |
| **Leading** | You placed the latest bid. If nobody bids before 0:00, you win |
| **Outbid** | Someone bid after you |
| **Waiting room** | Pre-start screen for players who joined an upcoming drop |
| **Live room** | The bidding screen. Only for players who paid the entry |
| **Starter drop** | Daily low-stakes drop for new players: ETB 10 maximum, ETB 1,000 airtime prize |
| **Practice drop** | Free simulation with bots. No money, no prize |
| **Bid log** | Public, unchangeable list of every bid in a drop, with server time |
| **Claim** | Winner confirms name and phone; the DROP team calls to deliver |
| **Balance / wallet** | Money the player topped up from telebirr into DROP. Used for entries and bids |
| **Smart button** | The single next-step button on the Me profile card |

## 10. Sample cast used in the mockups (reuse as test data)

| Nickname | Masked phone shown to others | Role in mockups |
|---|---|---|
| **Selam_42** | `+251 9•• ••• •42` (own screens: `+251 9•• ••• 142`) | The signed-in player ("you") |
| Hana_08 | •21 | Latest winner (Tecno Spark, 5 bids) |
| Meron_19 | •07 | Outbids you in the live room |
| Abel_77 | •18 | Leader when you just joined |
| Yonas_12 | •33 | Feed / winners |
| Liya_31 | •56 | Feed / winners |
| Dawit_5 | hidden | Player who hid their number |

Sample drops: Samsung Galaxy A17 128 GB (ETB 35,000, live, `DR-7K2Q9`), LG 55" Smart TV 4K (ETB 85,000, tonight 8:00 PM, `DR-3M8XA`), Philips blender 2 L (ETB 9,500, tomorrow 7:30 PM, `DR-9QW4E`), Tecno Spark 40 128 GB (ETB 18,000, Sat 8:00 PM, `DR-5T2LC`), Air fryer 6 L (ETB 12,000, Sun 7:00 PM, `DR-8HF3N`). The past drop in Result and Bid log is `DR-4P7ZK`.

## 11. Deliberately NOT in this version

- No free bids, bonus credit, first top-up bonus or referral rewards.
- No watching a live drop without paying.
- No "withdraw to telebirr" button (the balance only returns to telebirr on self-exclusion or account closure; see `02-rules.md §9`).
- No hold-to-bid gesture, no auto-bidder.
- No chat between players.
- My drops is not a bottom tab.
