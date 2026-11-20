# app/core — pure domain rules

Filled in **B02**: `clock.py fees.py limits.py hashchain.py money.py phone.py refunds.py`.

Rules (import-linter enforces): imports nothing from `app.*`, no I/O libraries (sqlalchemy, asyncpg,
redis, fastapi, starlette, httpx), no `datetime.now()`. Must reproduce every row in `contracts/golden/`.
