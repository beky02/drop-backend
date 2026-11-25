# DROP V2 · Developer handoff

**DROP** is a telebirr mini-app for scheduled product drops. Players pay ETB 10 to join, every bid costs a little more and resets the clock, and the last bid before 0:00 wins the prize. This folder describes the **V2 design**: product, rules, flows, every screen, the design system and all copy in Amharic and English. It does not choose a framework.

- Design canvas (source of truth): https://claude.ai/artifact/HrUPZnUf5jjBGAEtbKzqjW, pages **"V2 · Amharic"** and **"V2 · English"**
- Version: V2.3 (25 Nov 2026). V1 is retired.

## Files

| File | What's inside | Read it when |
|---|---|---|
| `01-product.md` | What DROP is, users, core loop, trust values, design principles, navigation, screen inventory, glossary, test data | First |
| `02-rules.md` | Every rule and number: entry fee, bid ladder, clock phases, join rules, starter drop, wallet, limits, claim, login/OTP, privacy, notifications, dates, **open decisions** | Before building any logic |
| `03-flows.md` | Step-by-step flows with Mermaid diagrams and state machines (login, join, live bidding, result, claim, top-up, smart button, share, safer play) | Before building a flow |
| `04-screens.md` | Screen-by-screen spec: route, layout top to bottom, states, where each button goes | While building each screen |
| `05-design-system.md` | Colour roles, type scale, layout, component list with props/states, accessibility, copy rules, en↔am terms | Before the first component |
| `06-acceptance.md` | "Done" checklist per feature, edge cases, analytics events | Before you call something finished |
| `tokens/tokens.css`, `tokens/tokens.json` | Design tokens (colours, type, spacing, radius, shadows, sizes, motion) | Set up once |
| `i18n/am.json`, `i18n/en.json` | 669 strings each, same keys, grouped by screen | Wire up copy |
| `screens.json` | Machine-readable screen map: id, route, design boards, copy namespaces, states, links | Routing and navigation |

## Suggested build order

1. **Foundation**: tokens, fonts (Inter + Noto Sans Ethiopic), i18n with Amharic default, the 360 px frame, AppHeader, BackBar, BottomNav, Button, BottomSheet, Toast, Banner, EmptyState, Skeleton.
2. **Account**: Welcome (telebirr one tap), Phone, Code, New account, Log out.
3. **Browse**: Home (both modes), Drops, DropCard, Drop detail, Bid prices sheet, Winners, Result, Bid log.
4. **Money**: Wallet, telebirr hand-over, Transactions, balance everywhere.
5. **Join**: Join sheet (pay / live / low / starter), Joining, You're in, Waiting room.
6. **Live room**: server clock sync, bid button state machine, leader block, feed, edge states.
7. **After the drop**: result variants, claim (confirm → call back → status), share sheet.
8. **Me**: profile + smart button, My drops, Notifications, language sheet.
9. **Learning and safety**: stories, practice (3 steps + live practice), starter drop, limits, breaks, self-exclusion, reality check, fairness, help.
10. **Polish**: empty, loading and error states everywhere, accessibility pass, Amharic layout pass, analytics.

## Ground rules (summary)

- Entry **ETB 10**, non-refundable (unless cancelled). Bids **2, 3, 5, 8, 10, 15, 20, 25, 30, 40**. Max **10 bids**, max **ETB 168** per drop.
- Each bid resets the clock to **5:00 / 3:00 / 1:00 / 0:30** by phase. Last bid at 0:00 wins. **The server owns the clock.**
- Join is open before and **during** live. **No watching without paying.** **No free bids.**
- One mint button per screen. Red only for LIVE and the final phase. Amharic first.
- DROP never asks for the telebirr PIN.

---

## Paste-ready prompt for Claude Code

Copy everything in the box into Claude Code from the root of the project, after you put this folder at `docs/handoff/`.

```text
You are building the DROP V2 mobile web app (a telebirr mini-app) from the handoff in docs/handoff/.

Read these files fully before writing code, in this order:
1. docs/handoff/README.md
2. docs/handoff/01-product.md
3. docs/handoff/02-rules.md
4. docs/handoff/03-flows.md
5. docs/handoff/05-design-system.md
Then read docs/handoff/04-screens.md and docs/handoff/06-acceptance.md for the part you are building.

Rules you must follow:
- Use the stack already set up in this repository. Do not add a new framework.
- Use only the tokens in docs/handoff/tokens/tokens.css (or tokens.json). No raw hex values in components.
- All user-facing text comes from docs/handoff/i18n/am.json and en.json (same keys). Amharic is the default language. When a string contains a sample value (like "ETB 85" or "Meron_19"), turn it into a placeholder in BOTH files.
- Put every number from 02-rules.md (entry fee, bid ladder, phases, limits, OTP timings) in one config module. Never hard-code them in screens.
- Treat the server as the owner of the clock, the bid order and the balance. The UI only shows server state.
- The bid button must be locked while a bid is sending, and every bid request must carry an idempotency key.
- Build mobile-first at 360 px wide; check every screen in Amharic.
- Use the routes in docs/handoff/screens.json.
- Where the spec says "TO CONFIRM", use the suggested default from 02-rules.md §16 and leave a TODO comment that names the decision number.

Work in this order and stop after each step to show me what you built:
Step 1: foundation (tokens, fonts, i18n, layout frame, AppHeader, BackBar, BottomNav, Button, BottomSheet, Toast, Banner, EmptyState, Skeleton).
Step 2: account screens A1–A4 with mocked telebirr and OTP services.
Step 3: browse screens B1, G1, C1, C1b, G3, G4, G5 with mock data from 01-product.md §10.
Then continue with the build order in README.md.

For each screen, use the matching checklist in 06-acceptance.md as your definition of done.
```

## Open decisions

These need the founder's answer; the details are in `02-rules.md §16`:

1. Phase schedule and the starting clock value
2. Late join when the clock hits 0:00 during payment
3. Refunds when nobody bids
4. Claim deadline, delivery outside Addis, unclaimed prizes
5. Whether the daily limit also caps top-ups
6. Account closure and dormant balances
7. Nickname rules
8. Ties in the server queue
