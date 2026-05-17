# Multi-stage: builder separates deps from runtime
FROM ghcr.io/astral-sh/uv:latest AS uv

FROM python:3.12-slim AS builder
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
COPY packages/cfd/pyproject.toml packages/cfd/pyproject.toml
RUN uv sync --frozen --no-dev

FROM python:3.12-slim AS runtime
WORKDIR /app

# System deps for pandas_ta + psycopg2
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 && rm -rf /var/lib/apt/lists/*

COPY --from=builder /app/.venv /app/.venv
COPY packages/cfd/ ./packages/cfd/
COPY scripts/ ./scripts/

ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONPATH="/app/packages/cfd/src"

# Both entry points: cfd.research (default) and cfd.sweep
ENTRYPOINT ["python", "-m"]
CMD ["cfd.research", "--help"]
