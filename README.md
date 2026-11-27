# drop-backend

Backend for **DROP** — live product drops as a telebirr mini-app. FastAPI · PostgreSQL · Redis.

- Start here: [KICKOFF.md](KICKOFF.md) · rules for Claude Code: [CLAUDE.md](CLAUDE.md)
- Design: [docs/tdd.md](docs/tdd.md) · Product: [docs/prd.md](docs/prd.md) · API: [contracts/](contracts/)

## Setup
Needs [uv](https://docs.astral.sh/uv/) and Docker (Docker Desktop on macOS).

```bash
make install    # uv sync (Python 3.12 + all deps)
make dev        # postgres, redis, telebirr-mock, sms-sink + api :8000, gateway :8001, engine, worker
```

`make dev` creates `.env` from `.env.example` if it's missing. Ctrl-C stops the four processes;
`make down` stops the containers.
Before Docker starts it checks that the settings load and every `*_KEY_PATH` names a readable file
(`tools/dev_preflight.py`); a failure names the variable and the fix (`make keys`). A local Postgres already on
5432? Set `POSTGRES_HOST_PORT=5433` in `.env` and the same port in its four database URLs.

## Gates
```bash
make check      # ~5 s: ruff, mypy (changed files), unit + golden + contract tests, import-linter
make verify     # full: + mypy all, Testcontainers integration, gate self-tests, contract drift, bandit, pip-audit
make golden     # regenerate contracts/golden and fail if anything changed
make openapi    # dump build/openapi.generated.json and diff routes vs contracts/openapi.yaml
```

`make help` lists every target.
