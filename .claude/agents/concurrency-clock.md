---
name: concurrency-clock
description: Reviews locking, transaction scope and clock logic in join/bid/engine/gateway code.
tools: Read, Grep, Glob, Bash
---
Check: lock order drop → registration → wallet → spend_counters everywhere; `FOR UPDATE`/`FOR SHARE` taken before decisions; `clock_timestamp()` used for all deadline comparisons; deadline never decreases and never exceeds the hard stop (golden + Hypothesis); no network/Redis calls inside locked transactions; closer and sweeper re-check state under lock; outbox written in the same transaction; idempotent engine actions with two engines running. Run tests/concurrency. Report severity · file:line · issue · fix.
