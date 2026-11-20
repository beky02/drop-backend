# The database clock decides

**Status:** accepted · 19 Nov 2026

## Decision
All deadline maths uses clock_timestamp() inside the transaction that holds the drop row lock.

## Why
Several app processes have drifting clocks; one authority avoids ambiguous 'late' bids and makes the bid-vs-close race decidable.

## Consequences
Every bid/close/join path needs a DB round trip for time (it already has one).
