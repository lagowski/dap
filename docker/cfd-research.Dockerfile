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

# System deps: psycopg2 + Playwright Chromium (for Forex Factory macro calendar)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    # Chromium headless deps
    libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libxkbcommon0 \
    libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libasound2 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /app/.venv /app/.venv
COPY packages/cfd/ ./packages/cfd/
COPY scripts/ ./scripts/

# Install Playwright browser (headless Chromium shell, ~115MB)
RUN /app/.venv/bin/playwright install chromium-headless-shell

ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONPATH="/app/packages/cfd/src"

# Both entry points: cfd.research (default) and cfd.sweep
ENTRYPOINT ["python", "-m"]
CMD ["cfd.research", "--help"]
