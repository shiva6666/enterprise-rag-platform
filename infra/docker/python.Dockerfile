# One Dockerfile for both Python services; PACKAGE picks which one to install.
FROM python:3.14-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /usr/local/bin/uv
ARG PACKAGE
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_HTTP_TIMEOUT=300 UV_CONCURRENT_DOWNLOADS=4
WORKDIR /app

# Dependencies first, so editing source code does not reinstall them.
COPY pyproject.toml uv.lock ./
COPY packages/contracts/pyproject.toml packages/contracts/
COPY apps/api/pyproject.toml apps/api/
COPY services/ingest-worker/pyproject.toml services/ingest-worker/
COPY services/evals/pyproject.toml services/evals/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-workspace --package "$PACKAGE"

COPY packages/contracts packages/contracts
COPY apps/api apps/api
COPY services/ingest-worker services/ingest-worker
COPY services/evals services/evals
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable --package "$PACKAGE"

# Runtime image: only the virtualenv, no build tools, non-root user.
FROM python:3.14-slim
RUN useradd --system --uid 10001 app
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER app
