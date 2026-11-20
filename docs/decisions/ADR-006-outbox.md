# Transactional outbox for realtime

**Status:** accepted · 19 Nov 2026

## Decision
State changes write an outbox row in the same transaction; a relay publishes to Redis.

## Why
Never broadcast uncommitted state; survive crashes.

## Consequences
Small delay (<100 ms) and an extra table.
