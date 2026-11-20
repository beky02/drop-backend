# Backend framework: FastAPI

**Status:** accepted · 19 Nov 2026

## Decision
FastAPI (Python 3.12) over NestJS.

## Why
Bid throughput is bound by a PostgreSQL row lock, not the framework. FastAPI reuses Kelal Sport patterns (ledger, outbox, module boundaries, /task workflow), produces OpenAPI for the frontend's typed client, and has a strong test stack (pytest, Hypothesis, Testcontainers).

## Consequences
Two languages across repos; mitigated by contract-first OpenAPI and shared golden CSVs. Python GIL: scale API and gateway as separate multi-process deployments.
