# Practice drop is client-only

**Status:** accepted · 19 Nov 2026

## Decision
Practice drops (bots, no money) exist only in drop-frontend; this repo never simulates bidders.

## Why
Guarantees bots can never reach a real drop; matches 'no house bidding'.

## Consequences
Practice behaviour can't be tuned server-side.
