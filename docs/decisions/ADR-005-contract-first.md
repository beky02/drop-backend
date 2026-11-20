# Contract-first API owned by the backend

**Status:** accepted · 19 Nov 2026

## Decision
contracts/openapi.yaml + ws-events.schema.json are the source of truth; CI fails on drift; the frontend syncs a copy and generates types.

## Why
Two repos need a single, reviewable interface.

## Consequences
Every API change starts with a contract PR and a CHANGELOG entry.
