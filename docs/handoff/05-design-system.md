# 05 · Design system: tokens, components, copy rules

Tokens are in `tokens/tokens.css` (CSS variables) and `tokens/tokens.json` (same values). **Use tokens only**, with no raw hex values in components.

---

## 1. Colour roles

| Role | Token | Hex | Use it for | Never use it for |
|---|---|---|---|---|
| Main action | `--c-mint` | `#22DDB0` | The one primary button per screen, active nav dot, success accents | Text, backgrounds of big areas |
| Ink | `--c-indigo` | `#1B1A3A` | Text, UPCOMING pill, selected toggle, "Top up & join" (secondary strong action) | — |
| Link | `--c-link` | `#067A5C` | Text links: "See all ›", "Change", "Bid prices" | Buttons |
| Page | `--c-paper` | `#F5F6FA` | Screen background, inner rows | — |
| Card | `--c-white` | `#FFFFFF` | Cards, sheets, bars | — |
| Stage | `--c-stage` | `#EEF1F6` | Behind product illustrations | — |
| Live / final | `--c-red` | `#D62F33` | LIVE pill, **final-phase** clock panel | Errors (use `--c-red-text` + tint), decoration |
| Error text | `--c-red-text` | `#B4262A` | Field errors, final phase line, Log out | — |
| Leading / success | green tint + text | `#E3F7EC` / `#11793F` | "You're leading", checks, + amounts | — |
| Outbid / warning | amber tint + text | `#FFF3DC` / `#8A5A00` | Outbid block, low balance, limit warnings | — |
| Winners | yellow tint + text | `#FFF6CC` / `#8A6A00` | Winners, won result, "Claim your prize" | Anything else |
| Selected | indigo tint | `#E9E8FF` | Selected preset/chip with a 2 px indigo ring | — |

**Countdown colour rule:** clock chips and panels are **white with indigo digits**. They turn **red with white digits only in the final phase**. Phase is always written as a word (Warm-up / Heating / Hot / Final), never shown by colour alone.

**Contrast:** all body text pairs above pass WCAG AA. `--c-muted` (#8C8BA8) is for icons and placeholders only.

## 2. Typography

- Font stack: `Inter, 'Noto Sans Ethiopic', system-ui, sans-serif`. Inter draws Latin and digits; Noto Sans Ethiopic draws Ge'ez script. Load both; set `lang="am"` or `lang="en"` on `<html>`.
- Weights: 400 / 600 / 700. **Max text weight is 700.** Weight 800 is only for clock digits.
- **Minimum size 12 px**, anywhere.
- All numbers that change (clocks, balances, counts) use `font-variant-numeric: tabular-nums` so they don't jump.
- Amharic runs longer than English, often 20–30% wider. Every label must wrap to 2 lines without breaking layout; buttons must fit at 360 px in Amharic.

| Style | Size / line | Weight | Used for |
|---|---|---|---|
| Clock (live) | 60 / 64, −1 px tracking | 800 | Live room clock |
| Clock (card) | 30 / 34 | 800 | Live clock on drop cards |
| H1 | 26 / 33 | 700 | Auth titles, page heroes |
| H2 | 22 / 28 | 700 | Sheet titles, big numbers |
| H3 | 20 / 26 | 700 | Section titles, balance |
| Title | 18 / 24 | 700 | Card titles, product names |
| Body L | 16 / 22 | 700 | Primary button labels |
| Body | 15 / 20 (22 for paragraphs) | 400–700 | Row titles, paragraphs |
| Body S | 14 / 20 | 400–700 | Secondary buttons, lists |
| Caption | 13 / 18 | 400–600 | Helper text, meta lines |
| Micro | 12 / 16 | 600–700 | Pills, legal, units under countdown boxes |

## 3. Layout

- Mobile frame **360 px**. Design for 360 first, then let it stretch to 420 px max on wider phones (center the content).
- Page padding 16 px (tab screens) / 20 px (auth, sheets).
- **Fixed elements:** AppHeader or BackBar (56 px) on top; BottomNav (64 px) at the bottom on the 4 tab screens; sticky action bars sit above the nav or at the bottom on non-tab screens. Content gets bottom padding so nothing hides under them.
- Respect safe-area insets (`env(safe-area-inset-bottom)`) inside the telebirr webview.

## 4. Components

Each row: **name** · purpose · props · states. Build these first; every screen is made of them.

### Navigation and chrome
| Component | Props | States / notes |
|---|---|---|
| **AppHeader** | `title?` (logo when empty), `unread`, `balance` | Bell with a red count badge; **WalletChip** "ETB 85 +". Tap the chip → Wallet |
| **WalletChip** | `balance`, `hidden?` | White pill, 1 px ring, indigo bold amount, mint `+` circle. Amber ring when the balance is under ETB 10 |
| **BackBar** | `title`, `backTo`, `right?` | 44 px back hit area; optional right slot (Share, Mark all read, language toggle) |
| **BottomNav** | `active` ∈ home/drops/winners/me | 4 items with icon + label; active = indigo with a mint indicator; `aria-label="Main"` |
| **LanguageToggle** | `value` am/en | Segmented, 32 px; `role="radiogroup"` |

### Buttons and inputs
| Component | Variants | States |
|---|---|---|
| **Button** | `primary` (mint, 56 px, r 18) · `strong` (indigo bg, white text; "Top up & join") · `secondary` (white, 1.5 px indigo ring, 48 px) · `quiet` (white, 1 px line ring) · `link` (text, `--c-link`) · `danger-text` (red text) | default · pressed · loading (spinner + label, locked) · disabled (`#ECEEF5` / `#5E5E7A`) |
| **PhoneField** | `value`, `error?` | `+251` prefix cell, formatted input, clear ×; 60 px; error = red ring + red tint |
| **OtpInput** | `length=6`, `value`, `error?`, `active` | Boxes 56 px, r 14; filled = white + indigo ring; error = red; one hidden `one-time-code` input |
| **TextField** | `label`, `help`, `error?`, `trailing?` | 56 px; focused ring indigo 2 px |
| **Checkbox card** | `checked`, `text` | Whole card is the hit area; `role="checkbox"` |
| **Switch** | `checked` | 52 × 32 px, indigo when on |
| **AmountChips / PresetGrid** | `options[{amount, covers, tag?}]`, `selected` | Selected = indigo tint + 2 px indigo ring; tag badge ("Full drop") |
| **FilterChips** | `options[{label, count}]`, `selected` | 36 px pills; selected = indigo bg, white text |
| **Tabs** | `options`, `value` | Segmented (Active / Finished; All / Unread) |
| **SearchField** | `placeholder` | Leading search icon |

### Drops
| Component | Props | States |
|---|---|---|
| **StatusPill** | `kind` live/upcoming/ended/starter | LIVE: red + white dot; UPCOMING: indigo; ENDED: grey; 28 px, 12 px bold caps |
| **CountdownBoxes** | `target` | days : hrs : min : sec with unit labels; hide days when 0 |
| **ClockPanel** | `seconds`, `phase`, `final` | White floating panel (`--e-float`), card clock 30 px; final → red panel, white digits |
| **PhaseLabel** | `phase` | "Hot · resets to 1:00" chip (grey) → final: white chip, red text |
| **DropCard** | `drop`, `myState` (none/joined/live-joined/live-not-joined) | Stage with illustration + StatusPill + ClockPanel or CountdownBoxes; name; "Prize worth ETB 35,000"; meta "1,284 players · 312 bids" / "Bids ETB 2–40"; CTA: "Join · ETB 10" / "You're in · waiting room" / "Enter live drop" / "Join live · ETB 10"; upcoming has a bell "Remind me" button. Whole card → Detail; CTA → its own target |
| **MiniDropCard** | `drop`, `stateLine` | For the Home "Your drops" strip; 1 line of state ("Outbid · bid back ETB 10") |
| **CostCard** | `entry`, `range`, `max` | One line + "See every bid price ›" |
| **StickyActionBar** | `left`, `button`, `note` | White, top shadow; balance on the left; see Detail variants |

### Live room
| Component | Props | States |
|---|---|---|
| **LeaderBlock** | `leader`, `bids`, `tone` info/amber/green, `line` | One card; avatar + nickname + masked phone + bid count; divider; tone strip with the "what it means for you" line |
| **BidFeedRow** | `bid` | Avatar, nickname (+ "(you)"), masked phone, `#312`, relative time; new rows slide in from the top (150 ms) |
| **BidBar** | `clock`, `phase`, `left`, `spent`, `button`, `hint` | Pinned; clock 60 px; final phase = red panel |
| **BidButton** | `state` (see `03-flows.md §6b`), `price`, `nextPrice` | Single tap; locked while sending; label always includes the price |
| **Toast** | `title`, `body`, `tone` | Top-anchored, auto-hide 4 s, `role="status"` |
| **Banner** | `tone` info/warn/error/offline, `text`, `action?` | Full-width under the app bar (reconnecting, final phase soon) |

### Lists, money, people
| Component | Props | Notes |
|---|---|---|
| **RowLink** | `icon`, `title`, `sub`, `badge?`, `href` | 60 px min; icon tile 36 px on `--c-line-soft`; chevron |
| **Group** | `title`, `rows` | Card with a small caps title |
| **Avatar** | `nickname` | Initial letter on a palette colour (hash of the nickname) |
| **MaskedPhone** | `last2`, `hidden` | `+251 9•• ••• •42` / "Verified · number hidden" |
| **ProfileCard + SmartButton** | `user`, `smartAction` | One action only, priority from `03-flows.md §9` |
| **TransactionRow** | `type`, `title`, `meta`, `amount` | − amounts indigo, + amounts green |
| **NotificationRow** | `type`, `title`, `sub`, `unread`, `href` | Unread dot; type icon |
| **Timeline** | `steps[{title, sub, status}]` | Claim status, Joining progress |
| **ChecklistCard** | `items[{title, sub, done, href}]` | Get started (Home), Get ready (Waiting room) |
| **ShareCard** | `drop` or `result` | Must look right as a screenshot / OG image |
| **EmptyState** | `icon`, `title`, `body`, `cta`, `secondary?` | Every list has one |
| **BottomSheet** | `title`, `onClose` | r 24 top corners, grab handle, overlay `--c-overlay`, focus trapped, Esc/back closes |
| **Skeleton** | — | For cards and rows while loading |

## 5. Iconography and imagery

- Line icons, 2 px stroke, round caps/joins, 24 px grid (shown at 13–22 px). Use one consistent set (e.g. Lucide) that matches the mockups.
- Product imagery sits on the `--c-stage` panel with a soft floor shadow. Use real product photos with transparent backgrounds, cut out the same way.
- No dark gradients, glows or neon. Light, calm surfaces.

## 6. Accessibility

- Touch targets ≥ 44 × 44 px; primary buttons 56 px.
- Every icon-only button has an `aria-label` (back, bell "Notifications, 2 new", wallet "Wallet, top up", close, clear).
- Live clock: `role="timer"`. **Don't** announce every tick. Announce with `aria-live="polite"`: phase changes, "You were outbid", "You're leading", "Too late", the final-phase banner and the result.
- Never use colour alone for meaning: phases are words, tones always have a text line.
- Respect `prefers-reduced-motion` (no slide-ins or pulses).
- Mark mixed-language strings with `lang` (e.g. the Amharic subtitle under an English story line).

## 7. Copy rules

1. **Amharic is the default language.** English is a full second language. Every string exists in both (`i18n/am.json`, `i18n/en.json`; same keys).
2. **Gender-neutral Amharic** for other people: use neutral or passive forms ("አሸናፊ፦ Hana_08", "አሸናፊው Hana_08 ነው"). Avoid gendered verb endings such as "አሸንፏል".
3. Address the player politely (እርስዎ forms: "ይቀላቀሉ", "ይሙሉ").
4. **Say the price on the button.** "Join · ETB 10", "Bid back · ETB 10".
5. **Say the worst case before the pay button:** "max ETB 168", "The entry fee is non-refundable".
6. Never use the words "free bid", "bonus", "guaranteed" or "easy money". Practice is "free practice", with "no money, no prize".
7. Always "telebirr" in lower case. Always "ETB 1,000" (code first, comma thousands).
8. Dates: relative word + 12-hour time + Ethiopian date: "Tomorrow, 7:30 PM · Hidar 17, 2019 E.C.".
9. Keep sentences short: one idea per line, with a full stop.

### Core terms (en ↔ am, from the design copy)

| English | Amharic |
|---|---|
| Home · Drops · Winners · Me | መነሻ · ጨረታዎች · አሸናፊዎች · እኔ |
| Drop / Drops | ጨረታ / ጨረታዎች |
| Bid / Latest bids | ቢድ / የቅርብ ቢዶች |
| LIVE · UPCOMING · ENDED | ቀጥታ · የሚመጣ · አልቋል |
| Entry fee | የመግቢያ ክፍያ |
| Balance | ቀሪ ሂሳብ |
| Wallet · Transactions | ዋሌት · ግብይቶች |
| Prize worth | የሽልማቱ ዋጋ |
| You're leading · Leading now | እየመሩ ነው · አሁን እየመራ ያለው |
| Warm-up · Heating · Hot · Final | ማሟሟቂያ · እየሞቀ · ሞቃት · መጨረሻ |
| Full bid log | ሙሉ መዝገብ |
| Verified · number hidden | የተረጋገጠ · ቁጥር ተደብቋል |
| My drops · My limits | የኔ ጨረታዎች · ገደቦቼ |
| Starter drop | ጀማሪ ጨረታ |
| Claim your prize | ሽልማትዎን ይቀበሉ |
| No house bidding | ቤቱ አይጫረትም |
| Send code · Verify · Nickname | ኮድ ላክ · አረጋግጥ · ቅጽል ስም |
| Log out | ውጣ |

> The Amharic copy should get one review by a native copywriter before launch.

## 8. i18n file format

- `i18n/en.json` and `i18n/am.json`: **669 strings each, identical keys**, grouped by screen namespace (`auth`, `home`, `join`, `liveRoom`, …), plus `common` (nav, header, units) and `dropCard`.
- Arrays are ordered lists (e.g. `starter.rules`, `waitingRoom.c`, `liveRoom.phases`).
- `{braces}` are template slots: `{price}`, `{nextPrice}`, `{left}`, `{spent}`, `{time}`, `{seconds}`, `{step}`.
- Many strings still contain **sample values** from the mockups (e.g. "Balance ETB 85 · telebirr", "Outbid by Meron_19"). When you build a screen, turn those into slots (`"Balance ETB {balance} · telebirr"`) in **both** files.
- Ethiopian month names for dates: መስከረም, ጥቅምት, ኅዳር, ታኅሣሥ, ጥር, የካቲት, መጋቢት, ሚያዝያ, ግንቦት, ሰኔ, ሐምሌ, ነሐሴ, ጳጉሜ (English: Meskerem, Tikimt, Hidar, Tahsas, Tir, Yekatit, Megabit, Miyazya, Ginbot, Sene, Hamle, Nehase, Pagume).
