# Return-to-telebirr via refunds

**Status:** **superseded by [ADR-016](ADR-016-no-returns.md)** (22 Nov 2026: no returns to telebirr) · was accepted 19 Nov 2026

## Decision
Unused balance is returned by refunding the user's own top-up orders, newest first.

## Why
Avoids needing a disbursement licence; money only goes back to where it came from.

## Consequences
Old orders beyond telebirr's refund window need manual finance handling.
