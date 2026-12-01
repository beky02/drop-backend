# One image for api, gateway, engine, worker (and the dev mocks). Pick the process with the command.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /usr/local/bin/uv

WORKDIR /srv
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY tools ./tools
COPY contracts ./contracts
COPY migrations ./migrations
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

# B28 (plan D7): Render mounts secret files at /etc/secrets for group 1000 ("make sure your application user is
# in group 1000", Render's Docker docs); elsewhere the group grants nothing.
RUN groupadd --gid 1000 secrets && useradd --system --uid 10001 --groups secrets drop
USER drop

EXPOSE 8000
CMD ["uvicorn", "app.entrypoints.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log"]
