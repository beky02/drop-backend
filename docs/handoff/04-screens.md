# 04 · Screen-by-screen spec

**How to read this file**

- **Board** is the artboard name on the design canvas (open it there to see the pixels). Each board also has an `EN` twin, e.g. `V2HomeEN`.
- **Route** is a suggested URL. Every screen must be deep-linkable because share links, notifications and SMS open them directly.
- **Layout** lists blocks from top to bottom. Component names are defined in `05-design-system.md`.
- **Copy** keys live in `i18n/en.json` and `i18n/am.json` under the namespace given here.
- Frame: **360 px wide** mobile. Tab screens have the `AppHeader` and the `BottomNav` (64 px, fixed). Pages without tabs have a `BackBar` (56 px).
- Sample values (ETB 85, Selam_42…) are mockup data; see `01-product.md §10`.
- Anything marked *new copy* or *Suggested* is not in the mockups yet. It's a gap the developer will hit, with a proposed answer. Keep it, or ask the founder.

---

## A. Account

### A1 · Welcome (inside telebirr)
| | |
|---|---|
| Board | `V2Auth` · Route `/welcome` · Copy `auth` |
| Purpose | One-tap entry for players opening DROP inside telebirr |

**Layout**
1. Top bar: language toggle `አማ | EN` (segmented, right). No back button.
2. DROP logo (indigo tile with a mint drop mark + "DROP").
3. Hero illustration (product on a stage panel) with a white `0:30` clock chip.
4. H1 "Win real prizes in live drops".
5. 3 facts, each with a green check: "Join a drop from ETB 5" · "The last bid before 0:00 wins the prize" · "Every bid is on public record".
6. Bottom block (pinned):
   - **Primary** mint button: `[telebirr]` badge + "Continue with telebirr".
   - Note: "One tap. telebirr shares your name and number with DROP, so no code is needed."
   - Outlined button "Use a different number" → A2.
   - Text link "▶ Try a free practice first ›" → D3 Practice.
   - Legal line: "18+ only. By continuing you accept the Terms · Privacy" (both links → Help/legal pages).

**States:** default · loading (button shows spinner, others disabled) · telebirr error (banner above the button; *new copy:* "telebirr couldn't sign you in. Try again or use your number.").
**On success:** existing account → B1 Home; new → A4 New account.

### A2 · Phone number
| | |
|---|---|
| Board | `V2AuthPhone`, `V2AuthPhoneError` · Route `/login/phone` · Copy `auth` |

**Layout:** BackBar (→ A1) with the language toggle → H1 "Log in or sign up" → sub "Enter your phone number. We'll send you a 6-digit code by SMS." → label "Phone number" → **PhoneField** (`+251` prefix cell | input `911 234 142` | clear ×) → help line → pinned bottom: mint "Send code" → "New to DROP? The same steps create your account." → legal line.

| State | Field | Help line | Button |
|---|---|---|---|
| Empty | placeholder `9•• ••• •••` | "Ethio Telecom and Safaricom numbers both work." | disabled |
| Valid | indigo 2 px ring | same | **enabled** → A3 |
| Error (`91234`) | red ring, red tint | **red bold**: "Enter 9 digits starting with 9 or 7, for example 911 234 142." | disabled |
| Sending | — | — | spinner |
| Rate-limited | — | *new copy:* "Too many codes for this number. Try again in 10 minutes." | disabled |

Input: `inputmode="tel"`, `autocomplete="tel-national"`, format as `### ### ###` while typing.

### A3 · Enter code
| | |
|---|---|
| Board | `V2AuthCode`, `V2AuthCodeError`, `V2AuthCodeResend` · Route `/login/code` · Copy `auth` |

**Layout:** BackBar (→ A2) → H1 "Enter the 6-digit code" → "We sent it by SMS to **+251 911 234 142** · Change" → **OtpInput** (6 boxes, 56 px tall) → help line → resend area → pinned bottom: mint "Verify" + 🔒 "DROP will never ask for your telebirr PIN."

| State | Boxes | Help line | Resend area | Verify |
|---|---|---|---|---|
| Filled (auto-fill) | 6 digits, indigo rings | "Filled in from your SMS. Tap Verify." | "You can ask for a new code in 0:42" | **enabled** |
| Typing | filled + active box ring | — | timer | disabled until 6 digits |
| Wrong code | all red | **red**: "That code isn't right. You have 2 tries left." | timer | disabled |
| Resend / expired | empty | "The code expired." | "Didn't get a code?" + buttons **Send SMS again** · **Call me with the code** + "Codes work for 5 minutes. After 3 wrong tries, wait 10 minutes." | disabled |
| Locked | disabled | *new copy:* "Too many wrong tries. Try again in 9:41." | hidden | disabled |

Use one hidden `<input autocomplete="one-time-code" inputmode="numeric" maxlength="6">` behind the boxes so paste and SMS autofill work. Auto-submit on the 6th digit.

### A4 · New account (nickname + 18+)
| | |
|---|---|
| Board | `V2AuthProfile` · Route `/signup/profile` · Copy `auth` |

**Layout:** top bar (no back, language toggle) → H1 "Welcome! One last step" → "Pick a nickname. This is what other players see in bid lists." → label "Nickname" → field with value + **Suggest** button (⇄) → help "Your number is never shown in full. Others see +251 9•• ••• •42." → settings card: **Language** (segmented አማ/EN) · **Drop alerts by SMS** (switch, default on; sub "When a drop starts and when you are outbid") → **checkbox card**: "I'm 18 or older, and I accept DROP's Terms and Privacy." → pinned: mint "Create account" (disabled until ticked) → "You can change all of this later in Me."

**Validation (inline under the field):** taken · too short/long · not allowed characters (*new copy needed*). Suggest fills a free nickname.
**On success:** B1 Home in first-visit mode.

---

## B. Home and learning

### B1 · Home
| | |
|---|---|
| Board | `V2Home` (returning), `V2HomeFirst` (first visit) · Route `/` · Copy `home`, `dropCard`, `common` |

**Layout**
1. **AppHeader**: DROP logo · bell (badge count) → H3 Notifications · **WalletChip** "ETB 85 +" → H1 Wallet.
2. *(first visit)* **Get started checklist** card: title "Get started" + "1 of 3 done" + fold chevron.
   - ✓ "Signed in with telebirr" / "Your telebirr number is verified"
   - 2 "Try a free practice drop" / "1 minute · nothing to pay" → **Go** → B3
   - 3 "Join the starter drop" / "ETB 10 at most · win ETB 1,000 airtime" → B4
   - Text button "Don't show on Home".
3. *(returning)* **Your drops** strip: header + "See all ›" (→ H2 My drops). Horizontal mini cards, each: product thumb, status pill + time, name, a state line. Examples: LIVE · "Outbid · bid back ETB 10" (→ Live room) · Tonight · "You're in" (→ Waiting room) · Sat · "You're in".
4. *(first visit)* **Starter drop card** (→ B4): tag "Starter · new players only", airtime art "ETB 1,000 airtime", "Today, 8:30 PM", title "Your first drop: ETB 10 at most", 3 stats (ETB 5 Entry · ETB 1 Each bid · ETB 10 Most you spend), body text, mint "Join starter · ETB 5" (→ C2 join sheet, starter mode).
5. **Stories row**: 3 round tiles: "How it works" · "Bid prices" · "Claiming a prize" (→ B2).
6. **Live now** section: title + count + "See all ›" → **DropCard** (live).
7. **Starting soon** section: title + count + "See all ›" → **DropCard** list (upcoming) → "See all 5 drops" button.
8. **Recent winners** strip: header + "See all ›" (→ G3). Cards: status, product, "Won for ETB 20", avatar initial, nickname, masked phone (→ G4 Result).
9. **BottomNav** (Home active).

**States:** loading (skeleton cards) · no drops (*empty copy* from Drops: "New drops every Monday · Turn on drop alerts in Me to hear first.") · offline banner.

### B2 · Story explainer
| | |
|---|---|
| Board | `V2Story` · Route `/stories/:id` · Copy `story` |

Full-screen story: progress indicator ("2 of 3"), close ×, illustration of a live bid ("Sara bids · ETB 3", "Hot phase · back to 0:30"), big line **"Every bid puts the clock back."** with the **other-language subtitle** under it (Amharic under English and vice versa), body text, buttons **Next** (mint) · Skip. *(Suggested: tap the right/left half to move.)* 3 stories: How it works · Bid prices · Claiming a prize.

### B3 · Practice (3 steps)
| | |
|---|---|
| Board | `V2Practice` (watch), `V2PracticeQuiz`, `V2PracticeDone` · Route `/practice`, `/practice/quiz`, `/practice/done` · Copy `practice` |

- **Step 1 · Watch** — "The last bid before 0:00 wins." / "Watch one round first." Animated mini round: Abebe bids → Sara bids → Dawit bids → "Nobody bids for 30 s. Dawit wins". Explanations under each beat. Button "Next: you try".
- **Step 2 · Quiz** — "Who wins?" / "Tap the winner." Same mini round (Hana, Yonas, Meron, the clock runs out). Tapping Meron shows ✓ "Yes! Meron's bid was the last one before 0:00." *(Suggested: a wrong tap shakes and explains why; needs new copy.)* Button "Next: play a round".
- **Step 3 · Done** — "You've got it!" · recommended card "Try it on the real live screen" / "Same clock, same bid button, with practice bots." chips Free · About 1 minute → mint **Practice on the live screen** (→ B3b) · secondary "Try the starter drop · ETB 10 at most" (→ B4) · "In a real drop" summary.
- Top bar: back + Skip. Progress dots 1–3.

### B3b · Practice on the live screen
| | |
|---|---|
| Board | `A5Practice` · Route `/practice/live` · Copy `liveRoomEdgeCases` (practice keys), `resultStates` (practice) |

The real Live room (F1) with: banner "Practice drop · no money, no prize", "Practice · bots are bidding", intro panel ("Bots bid here and nothing is charged. Tap Bid to restart the clock…" · No entry fee · No real prize · Same rules as a real drop · **Start practice**), button "Bid · practice", status "Try a bid. Nothing is charged." Ends with the practice result: "You won the practice!" + Each bid / Most a drop can cost + **See real drops** · Practice again.

### B4 · Starter drop
| | |
|---|---|
| Board | `V2Starter` · Route `/starter` · Copy `starter` |

**Layout:** BackBar + Share → airtime prize art + tag "Starter · new players only" → "Prize worth ETB 1,000 telebirr airtime" → title "Starter drop" / "Your first drop, with a small worst case" → "148 new players in" → date line "Today, 8:30 PM · Hidar 16, 2019 E.C." → countdown boxes "Starts in" → card **How the starter drop works** (6 rules from `starter.rules`) → pinned: balance line + mint **Top up ETB 10 & join** (→ C2 starter) + note "ETB 10 covers the entry and all 5 bids".

Show only to eligible players. Others who open the link see *new copy:* "The starter drop is for new players only" + See real drops.

---

## C. Drop detail and joining

### C1 · Drop detail
| | |
|---|---|
| Board | `V2Detail` (enough balance), `V2DetailLow`, `V2DetailJoined` · Route `/drops/:code` · Copy `dropDetail`, `dropCard` |

**Layout**
1. BackBar (←) + Share (→ G6 share sheet).
2. Prize stage (illustration) with status pill (UPCOMING indigo / LIVE red) and the **clock panel**: upcoming = "Starts in" + countdown boxes; live = "Live clock 0:47" + phase chip.
3. Name "Philips blender, 2 L" · "Prize worth ETB 9,500" · code chip `DR-9QW4E` · "640 players".
4. Date row with Ethiopian date: "Tomorrow, 7:30 PM · Hidar 17, 2019 E.C.".
5. **What it can cost you** card: one line "Entry ETB 10 · bids ETB 2–40 · max ETB 168" + link "See every bid price ›" (→ C1b).
6. **About the prize** bullet list (specs, warranty, delivery).
7. Support row "Problem with this drop?" / "We copy the drop code for you and open support." (→ Help with the code attached).
8. **Sticky bottom bar** (changes with balance):

| Variant | Left | Button | Note |
|---|---|---|---|
| Enough balance | "Balance ETB 85" | mint **Join · ETB 10** → C2 | "The entry fee is non-refundable" |
| Low balance | "Balance ETB 6" | indigo **Top up & join** → C2 (low) | "You need ETB 4 more · pay with telebirr, then you join" |
| Already joined | "Status · You're in" | mint **Open waiting room** → C5 | "Entry paid · starts tonight at 8:00 PM · we'll remind you" |
| Live, not joined | balance | mint **Join live · ETB 10** → C2 (live) | live warning |
| Live, joined | — | mint **Enter live drop** → F1 | — |
| Ended | — | **See the result** → G4 | — |

### C1b · Bid prices sheet
| | |
|---|---|
| Board | `A3bPrices` · Route `/drops/:code?sheet=prices` · Copy `bidPricesSheet` |

Bottom sheet "Every bid price": intro "Your 1st bid costs ETB 2… never costs you more than ETB 168, entry included." Table of 10 rows: **Bid #** · **Price** · **You've spent** (cumulative incl. entry). Note "Not refunded unless the drop is cancelled." Button "Got it".

### C2 · Join sheet
| | |
|---|---|
| Board | `V2Join` (first time, consent), `V2JoinLive`, `V2JoinLow`, `V2StarterJoin` · Route `/drops/:code/join` (sheet over C1) · Copy `join` |

Bottom sheet over the detail. Header: product thumb, title, date "Tomorrow, 7:30 PM · Hidar 17", close × (→ C1).

| Mode | Title | Rows | Extra | Button | Foot |
|---|---|---|---|---|---|
| `pay` | "Join this drop" | Entry fee ETB 10 · From your balance ETB 85 → ETB 75 · Bids during the drop ETB 2–40 · max 168 | **Limit meter** + **consent tick** (first join only, required) | **Pay ETB 10 & join** → C4 | "Paid from your DROP balance" |
| `live` | "Join the live drop" | Entry fee ETB 10 · From your balance ETB 85 → ETB 75 · Your first bid ETB 2 | Red-tinted **live warning** | **Pay ETB 10 & enter** → F1 (joined toast) | "Paid from your DROP balance" |
| `low` | "Top up to join" | Entry fee ETB 10 · Your balance ETB 6 · You need ETB 4 | **Amount chips** "Top up with telebirr": ETB 50 "6 bids" · **ETB 100 "8 bids"** (preselected) · ETB 200 "all 10 bids", + maths line "ETB 100 in, ETB 10 entry out: ETB 96 left, enough for 8 bids."  | **Top up ETB 100 & join** → telebirr → C3 | "You approve it in telebirr with your own PIN" |
| `starter` | "Join the starter drop" | Entry fee ETB 5 · Each bid · 5 bids max ETB 1 · Most you can spend ETB 10 | Balance line "Your balance is ETB 0. ETB 10 covers the entry and all 5 bids." + chips ETB 10 "covers all" · ETB 20 "extra 10" · ETB 50 "extra 40" + consent tick | **Top up ETB 10 & join** → telebirr → C3 | telebirr PIN line |

**Limit meter:** label "Today's spending limit", bar, "ETB 28 of 300 used", line "Plenty left for this drop (max ETB 168)". When not enough limit is left, the bar turns amber, the button is disabled and a link opens My limits.
**Consent tick:** checkbox card "I understand the ETB 10 entry fee isn't refunded, even if I don't bid." + "(Asked only on your first join.)". Button disabled until ticked.
**Errors:** payment failed (banner, nothing charged) · drop already ended (→ G4) · drop full or closed (*new copy*).

### C3 · Joining (after telebirr)
| | |
|---|---|
| Board | `V2Joining` · Route `/drops/:code/join?step=working` · Copy `join` |

Title "Almost there…", 3-step progress list: ✓ "ETB 100 top-up received" / "telebirr · TB-9A27F1" → ◌ "Paying the ETB 10 entry" / "A few seconds" → ○ "You're in". Note: "Keep DROP open. If anything fails, nothing is lost: your top-up stays in your wallet." Auto-advances to C4 (or to F1 for a live join).

### C4 · You're in
| | |
|---|---|
| Board | `V2Joined` · Route `/drops/:code/joined` · Copy `join` |

Close × (→ Home). Big title "You're in!" / "We'll remind you before it starts." → product card (thumb, name, date) → "Starts in" countdown boxes → rows: Entry paid ETB 10 · Balance now ETB 75 → **We'll remind you**: 15 min before · 1 min before · By SMS too (chips, toggleable) → mint **Go to waiting room** (→ C5) · outlined **See other drops** (→ G1) · link **Invite a friend** (→ G6).

### C5 · Waiting room
| | |
|---|---|
| Board | `V2Waiting` · Route `/drops/:code/waiting` · Copy `waitingRoom` |

**Layout:** BackBar "Waiting room" (← My drops) + WalletChip → prize card (LG 55" Smart TV · Prize worth ETB 85,000) → "Starts in" big countdown (hrs : min : sec) → "Tonight, 8:00 PM · Hidar 16 · 2,140 people in" → **Get ready** checklist (5 items, see `03-flows.md §5`; the balance item is amber with **Top up ›** when it covers fewer than 10 bids) → link "Practise once more · 1 min ›" → pinned: disabled button "Starts in 4:12" + note "The bid button appears here when the drop starts."
**At start time:** switches into F1 automatically.

---

## F. Live room

### F1 · Live room
| | |
|---|---|
| Board | `V2LiveJoined`, `V2Live` (outbid), `V2LiveLeading`, `V2LiveLoading`, `V2LiveFinal`, `V2LiveLowBal` · Route `/drops/:code/live` · Copy `liveRoom`, `liveRoomEdgeCases` |
| Access | **Only players who paid the entry.** Others are sent to C2 (live mode) |

**Layout (no bottom nav, nothing scrolls under the bid bar)**
1. **App bar:** back (→ My drops) · red `LIVE` pill · "1,284 in this drop" · **WalletChip** (balance + `+`, → top-up then back).
2. **Prize card:** thumb, "Samsung Galaxy A17, 128 GB", "Prize worth ETB 35,000", "DR-7K2Q9 · Details ›" (→ C1 live).
3. **Leader block** (one card): avatar initial, "Leading now", nickname, masked number, "312 bids"; under a divider, one line in a tone colour that says what it means for *you*:

| View | Leader | Tone | Line |
|---|---|---|---|
| Just joined | Abel_77 | info (indigo tint) | "You're in. Your first bid is ETB 2." |
| Outbid | Meron_19 | **amber** | "You were outbid. Bid back to lead." |
| Leading | You · Selam_42 | **green** | "If nobody bids before 0:00, you win." |
| Low balance | Meron_19 | amber | "Top up to bid back. Your next bid is ETB 10." |

4. **Latest bids:** title + "Full bid log ›" (→ G5). Last **3** rows: avatar, nickname (+ "(you)"), masked number, "#312", "now / 6 s ago".
5. **Toast** (just joined, auto-hides after 4 s): "You're in. Entry ETB 10 paid. Tap Bid when you are ready."
6. **Bid bar** (pinned, white):
   - **Clock** 60 px, weight 800, tabular figures, with the phase line under it: "Hot · each bid puts the clock back to 1:00" (template `liveRoom.phases[i]` + `liveRoom.resets`).
   - Counter: "6 of 10 bids left · spent ETB 28 of 168".
   - **BidButton** (56 px), see the state table in `03-flows.md §6b`.
   - Hint line under the button.

**Final phase (`V2LiveFinal`):** the clock panel turns **red with white digits**, and the phase line turns red: "Final · each bid puts the clock back to 0:30". A banner appears one minute before: "Final phase in 1:00. The clock drops to 30 sec."

**Edge states (from `liveRoomEdgeCases`):**

| State | Status line | Button |
|---|---|---|
| Bid placed | toast "Bid #5 placed. ETB 10 · you're leading" | Leading |
| Too late | toast "Too late. The clock hit zero 0.4 s before your bid arrived. You weren't charged." | Ended |
| All bids used | "You've used all 10 bids. Wait for the result." | "All 10 bids used" (disabled) |
| Max reached | "You've reached the ETB 168 max for this drop" | disabled |
| Daily limit | "You've reached your daily limit (ETB 300)" | "Daily limit reached" + "See my limits" |
| Near limit | "Today ETB 28 of your ETB 300 limit" (small line) | normal |
| Reconnecting | banner "Reconnecting… your bids are safe" | "Reconnecting…" (disabled) |
| Ended | "Drop ended · result coming" | disabled → auto-go to G4 |

---

## G. Browse, results and sharing

### G1 · Drops
| | |
|---|---|
| Board | `V2Drops` · Route `/drops` · Copy `drops`, `dropCard` |

AppHeader (title "Drops") → sub "Pay ETB 10 to join a drop, before it starts or while it is live. The last bid before 0:00 wins." + link "How it works" (→ How it works page) → filter chips with counts (All 5 · Live now 1 · Joined 3 · Today 2 · Phones 2 · TVs 1) → "5 drops this week" + "Sort: Starting soon" → **Live now** cards → **Starting soon** cards → end card "New drops every Monday" / "Turn on drop alerts in Me to hear first." → BottomNav (Drops active).
Cards that you already joined show "You're in · waiting room" (→ C5) instead of Join.

### G2 · My drops
| | |
|---|---|
| Board | `V2MyDrops` (active), `V2MyDropsFinished`, `V2MyDropsEmpty` · Route `/me/drops?tab=active|finished` · Copy `myDrops` |

BackBar "My drops" (← Me) → tabs **Active · Finished** → content → BottomNav (Me active).

- **Active**: "Live now" card per live drop — LIVE pill + clock, "Outbid by Meron_19", "4 of 10 bids used", "Spent ETB 28 of 168", mint **Bid back · ETB 10** (→ F1). "Upcoming · entry paid" rows: thumb, name, time, "Entry paid", "Reminder on" (→ C5).
- **Finished**: rows with result: **won** → yellow "Claim your prize" (→ Claim), lost → "See the result" (→ G4), cancelled → "Refunded · See it in transactions" (→ H2).
- **Empty**: illustration, "No drops yet", "Drops you join show up here, with your status and your next bid.", mint **Find a drop** (→ G1), link "Try a free practice first". If a drop is live: card "Live now · you can still join" + "Join live" pill (→ C2 live).

### G3 · Winners
| | |
|---|---|
| Board | `V2Winners` · Route `/winners` · Copy `winners` |

AppHeader (title) → sub "Real people, real prizes. Every bid behind every win is public." → search "Search by prize, code or phone" → **Latest winner** hero (prize image, nickname, masked number, "Won with 5 bids + ETB 10 entry", **See every bid** → G5) → **Earlier winners** list (→ G4) → card **How we keep it fair** / "No house bidding, no bots in real drops, every bid on record." (→ Fairness) → BottomNav.
Yellow (`#FFF6CC`) is used **only** here and for "won" states.

### G4 · Result
| | |
|---|---|
| Board | `V2Result` (lost) · V1 states: won, cancelled, no winner · Route `/drops/:code/result` · Copy `result`, `resultStates` |

BackBar "Result" + Share → ENDED pill + "Ended yesterday, 9:14 PM · Hidar 15, 2019 E.C." → **share card** (looks good as an image: prize, "Hana_08 won", value, "Won for ETB 20", "5 bids + ETB 10 entry · 1,912 bids from 980 people", buttons Copy link · Share) → **How it was won** (3-beat timeline + sentence + "See every bid") → **Your result** card ("3 bids · spent ETB 20 · last bid 9:13:09 PM", "Not this time", **See next drops**) → support row "Problem with this drop?" (copies `DR-4P7ZK`).

| Variant | Headline | Body | Buttons |
|---|---|---|---|
| Won | "You won the Galaxy A17!" | "Your bid was the last one. The phone is yours, and our team will call you to deliver it." Rows: Entry fee · Your bids · You spent · **Extra to pay for the phone ETB 0** | mint **Claim my prize** · See full bid log |
| Lost | (as above) | Your result card | **See next drops** |
| Cancelled | "This drop was cancelled" | "It was cancelled because of a technical problem. ETB 28 (entry + bids) is back in your balance." + Balance now | Back to drops · What happened? |
| No winner | "No bids were placed" | "So there's no winner. This product will drop again soon." | **Tell me when it drops again** |

### G5 · Bid log
| | |
|---|---|
| Board | `A8BidLog` · Route `/drops/:code/bids` · Copy `bidLog` |

BackBar "Every bid" → "DR-4P7ZK · Ended yesterday, 9:14 PM" → "Last 6 of 1,912 bids" / "Newest first · server time" → rows: time to the second, nickname, masked number or "Verified · number hidden", bid #, price; winner row with a yellow "Winner" tag → end note "No one bid in the 30 seconds after this, so Hana_08 won." → "Load earlier bids" (paged) → link "How we keep it fair". Public: works without login.

### G6 · Share sheet
| | |
|---|---|
| Board | `V2Share` · Route `?sheet=share` on any drop route · Copy `share` |

Sheet: title "Share this drop" + "No rewards. Just bring a friend who'd love this prize." + close → "Your friend will see" **preview card** (prize art, "Prize worth ETB 9,500", "Tomorrow, 7:30 PM · entry ETB 10", "Selam_42 shared this with you", "Opens in telebirr · DROP") → editable **Message** field → 4 targets in a row: Telegram · WhatsApp · SMS · Copy link (copied → toast "Link copied").

---

## H. Me and money

### H0 · Me
| | |
|---|---|
| Board | `V2Me` (+ smart-button states `V2MeStates`), `V2MeLanguage` · Route `/me` · Copy `me`, `meSmartButton` |

1. AppHeader (title "Me").
2. **Profile card**: avatar initial, "Selam_42" + edit ✎, `+251 9•• ••• 142`, "✓ Verified with telebirr"; stats row: **ETB 85** Balance (→ H1) · **6** Drops joined (→ G2) · **1** Win (→ G2 finished).
3. **Smart button** inside the card (one only; priority in `03-flows.md §9`), e.g. yellow-accented "Claim your prize / Air fryer, 3.5 L · confirm and we call you".
4. Groups of rows (RowLink: icon tile · title · sub · optional badge · chevron):
   - **Play**: My drops · My wins (badge 1) · Notifications (badge 2)
   - **Money**: Wallet & top up ("Balance ETB 85 · telebirr") · Transactions
   - **Play safe**: My limits ("Daily ETB 300 · breaks") · Reality check ("A reminder every 30 minutes")
   - **Account**: Language (→ sheet) · Drop alerts · Show my phone to others ("Masked, e.g. +251 9•• ••• •42") · Sound effects
   - **Help**: How it works ("3 short stories") · Practice drop ("Free · 1 minute") · Fairness · Help & support
5. **Log out** (red text button) + "Lost your phone? Help can log you out of every device."
6. Footer "DROP v0.2 · Terms · Privacy". BottomNav (Me active).

**Language sheet:** "Choose your language" / "You can change it any time." Options: አማርኛ (Amharic), English, Afaan Oromoo, ትግርኛ, Soomaali. The last 3 are greyed with a "Coming soon" tag. Changing the language re-renders immediately and is saved to the account.

### H1 · Wallet & top up
| | |
|---|---|
| Board | `V2Wallet` · Route `/me/wallet` · Copy `wallet` |

BackBar "Wallet" → balance card (Balance **ETB 85**, eye toggle "Hide balance", "History" link → H2, linked account "telebirr +251 9•• ••• 142 · ✓ Verified") → "How much to top up?" / "Paid from your telebirr. Pick an amount or type your own." → **2×2 preset grid** (amount + what it covers; ETB 200 preselected with the tag "Full drop") → "Other amount" field (placeholder "Amount in ETB · from 10") → "Your daily limit is ETB 300." + "My limits" link → mint **Top up ETB 200 with telebirr** (label follows the selected amount) → PIN line → **Recent** (last 3 transactions + "See all" → H2) → BottomNav.
**Validation:** minimum ETB 10; whole birr only.

### H1b · telebirr hand-over
| | |
|---|---|
| Board | `B3Telebirr` · Copy `telebirrHandover` |

Interstitial "Handing over to telebirr" / "You'll confirm the payment with your telebirr PIN." / "DROP balance top-up". Fail state: "Payment failed. You weren't charged." On success → back to the screen that started the top-up (Wallet, Join, Live room).

### H2 · Transactions
| | |
|---|---|
| Board | `V2Transactions`, `V2TransactionsEmpty` · Route `/me/transactions` · Copy `transactions` |

BackBar → balance summary + "Top up" → search "Search by reference" → filter chips: All · Top-ups · Entry fees · Bids · Refunds → list grouped by day ("Today", "Mon, 23 Nov"…). Row: icon (type), title ("Bid #4 · Galaxy A17", "Entry fee · LG TV", "Top-up · telebirr", "Refund · Samsung 32" Smart TV"), meta "7:58 PM · DRP-7K2Q9-B04", amount (− indigo for spend, **+ green** for top-ups and refunds). Footer: "A top-up shows here within 2 minutes. Still missing?" + **Chat with us**.
**Empty:** "No transactions yet" / "Top-ups, entry fees, bids and refunds will show up here."

### H3 · Notifications
| | |
|---|---|
| Board | `V2Notifications`, `V2NotificationsEmpty` · Route `/me/notifications` · Copy `notifications` |

BackBar + "Mark all read" → tabs All · Unread → "Alerts on this phone: On · Manage" → list (icon by type, title, sub with time, unread dot; tap → deep link, see `03-flows.md §11`).
**Empty:** "No notifications yet" / "We'll tell you when a drop starts, when someone outbids you and when you win." + **Find a drop**.

### H4 · Claim: confirm name & phone
| | |
|---|---|
| Board | `E1Confirm` · Route `/claim/:prizeId` · Copy `claimConfirm` |

BackBar "Claim your prize" → prize card "Your prize" → H2 "Check your name and phone" / "Our team will call this number to arrange delivery. You can change both." → **Full name** field (pre-filled from telebirr) + help "Must match your ID and your telebirr account. We check it when you receive the prize." → **Phone number** field + help "We only use it to call you about this prize." → mint **Confirm & request a call** (→ H5).

### H5 · Claim: we'll call you
| | |
|---|---|
| Board | `E2CallBack` · Route `/claim/:prizeId/called` · Copy `claimCallBack` |

Success illustration → "We'll call you" → body with the name, number and prize → 3 numbered steps (we call you · agree time and place · show ID and receive) → "Calls come from +251 …" → "We'll never ask for your telebirr PIN." → mint **See prize status** (→ H6) · link "Change name or phone" (→ H4).

### H6 · Prize status
| | |
|---|---|
| Board | `E3Status` · Route `/claim/:prizeId/status` · Copy `claimStatus` |

Vertical timeline with done/current/upcoming steps: Claim received (time) → **Our team will call you** ("Keep your phone close. We call +251 …") → Delivery arranged → Delivered ("Show your ID · a photo is taken at hand-over"). Toggle "Show my delivery photo in “Recent winners”". Links: Change name or phone · Help.

---

## I. Rules, safety and help (V1 screens reused in V2)

| Screen | Board | Route | Copy | Content |
|---|---|---|---|---|
| How it works | `F3HowItWorks` | `/how-it-works` | `howItWorks` | 4 steps: Pay ETB 10 to join · Tap Bid to restart the clock (ladder chips) · The clock gets shorter (5:00 → 3:00 → 1:00 → 0:30) · Last bid takes it home. Cost box: Entry ETB 10 · All 10 bids ETB 158 · Most a drop can cost ETB 168. Refund line. "Try a practice drop" |
| Fairness | `F4Fairness` | `/fairness` | `fairness` | Pledge "No house bidding" · How the winner is decided · Every bid is on record (→ Bid log) · "For experts: today's verification code" (SHA-256) |
| My limits | `F5Limits` | `/me/limits` | `limits` | This month (spent, drops won) · Daily limit ETB 300 (ETB 272 left today · Change) · Monthly limit (ETB 1,760 left · Change) · rule "Lowering a limit works right away. Raising it takes 24 hours." · Take a break (hours/days chips) · Self-exclude for 6 months → confirm sheet ("For 6 months you can't join or bid. You can't end it early. Your balance (ETB 85) goes back to telebirr." · **Yes, exclude me for 6 months** · Go back) |
| Reality check | `F7RealityCheck` | full-screen interrupt | `realityCheck` | "Take a short break" · "You've spent ETB X over the last 3 drops without a win." · Total · **Take a 24 h break** · Continue · See my limits |
| Help & support | `F6Help` | `/help` | `help` | Search · "Report a problem with a drop" (pre-filled with the drop, date and your bids) · Chat with us · Call us · Common questions |
