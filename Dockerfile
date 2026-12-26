# syntax=docker/dockerfile:1

# Stage 1: Build Vite/React frontend aligned with .nvmrc (Node 24)
FROM node:24-slim AS web-builder
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Stage 2: Build locked production Python virtualenv (no dev/Playwright/Chromium)
FROM python:3.12-slim AS py-builder
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
COPY src/ ./src/
RUN uv sync --locked --no-dev --no-editable \
    && find /app/.venv/lib/python3.12/site-packages/pandas -type d -name tests -prune -exec rm -rf {} + \
    && find /app/.venv/lib/python3.12/site-packages/numpy -type d -name tests -prune -exec rm -rf {} + \
    && find /app/.venv/lib/python3.12/site-packages -type d -name "__pycache__" -prune -exec rm -rf {} + \
    && find /app/.venv/lib/python3.12/site-packages -name "*.a" -delete \
    && /app/.venv/bin/python -m compileall -q /app/.venv/lib/python3.12/site-packages/scheduling

# Stage 3: Minimal non-root runtime (< 450 MB, zero Chromium/CJK fonts/dev deps)
FROM python:3.12-slim AS runtime
WORKDIR /app
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin appuser
# Keep /app/.venv and /app/web/dist root-owned & read-only for appuser; only /app/data is writable.
COPY --from=py-builder /app/.venv /app/.venv
COPY --from=web-builder /web/dist /app/web/dist
RUN mkdir -p /app/data && chown appuser:appuser /app/data

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SCHEDULING_WEB_DIST_DIR="/app/web/dist" \
    SCHEDULING_DATA_DIR="/app/data"

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]

CMD ["uvicorn", "scheduling.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--timeout-graceful-shutdown", "75"]
