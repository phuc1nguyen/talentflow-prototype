# The image Dokku builds and runs: the web app and the screening worker (Procfile), migrated by
# app.json's predeploy step. Setup steps: docs/deploy.md.
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev
COPY alembic.ini Procfile app.json ./
COPY migrations ./migrations
COPY scripts ./scripts
COPY deploy ./deploy

# uid 32767 owns Dokku's persistent storage directories, mounted at .data (telemetry) and .keys.
RUN useradd --uid 32767 --user-group --no-create-home --home-dir /app talentflow \
  && mkdir -p .data .keys && chown talentflow:talentflow .data .keys
USER talentflow

ENV PATH=/app/.venv/bin:$PATH PORT=5000 FORWARDED_ALLOW_IPS=*
EXPOSE 5000
