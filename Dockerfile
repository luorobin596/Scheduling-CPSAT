# syntax=docker/dockerfile:1

# Stage 1: Build Vite/React frontend aligned with .nvmrc (Node 24)
FROM node:24-slim AS web-builder
RUN --mount=type=bind,source=web,target=/web,rw --mount=type=secret,id=build_ca \
    cd /web && if [ -f /run/secrets/build_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/build_ca; fi \
    && npm ci --no-audit && npm run build && cp -r dist /dist

# Build in the runtime base so the venv uses the same Python ABI.
FROM python:3.12-slim AS py-builder
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
RUN --mount=type=bind,from=ghcr.io/astral-sh/uv:0.13.9,source=/uv,target=/usr/local/bin/uv \
    --mount=type=bind,source=src,target=/app/src \
    --mount=type=bind,source=uv.lock,target=/app/uv.lock \
    --mount=type=bind,source=pyproject.toml,target=/app/pyproject.toml \
    --mount=type=secret,id=build_ca \
    cd /app && if [ -f /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --locked --no-dev --no-editable \
    && find /app/.venv/lib/python3.12/site-packages/pandas -type d -name tests -prune -exec rm -rf {} + \
    && find /app/.venv/lib/python3.12/site-packages/numpy -type d -name tests -prune -exec rm -rf {} + \
    && find /app/.venv/lib/python3.12/site-packages -type d -name "__pycache__" -prune -exec rm -rf {} + \
    && find /app/.venv/lib/python3.12/site-packages -name "*.a" -delete \
    && /app/.venv/bin/python -m compileall -q /app/.venv/lib/python3.12/site-packages/scheduling

# Stage 3: Minimal non-root runtime (< 450 MB, zero Chromium/CJK fonts/dev deps)
FROM python:3.12-slim AS runtime
RUN --mount=type=bind,from=py-builder,source=/app/.venv,target=/venv \
    --mount=type=bind,from=web-builder,source=/dist,target=/dist \
    useradd --create-home --uid 10001 --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/data /app/web && chown appuser:appuser /app/data \
    && cp -a /venv /app/.venv && cp -a /dist /app/web/dist
WORKDIR /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SCHEDULING_WEB_DIST_DIR="/app/web/dist" \
    SCHEDULING_DATA_DIR="/app/data"

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; os.getenv('SCHEDULING_ROLE') == 'solver_job' or urllib.request.urlopen('http://127.0.0.1:' + (os.getenv('PORT') or '8000') + '/healthz', timeout=3)"]

CMD ["sh", "-ec", "case ${SCHEDULING_ROLE:-web} in web) target='scheduling.api:create_app --factory';; guest_worker) target=scheduling.guest_worker:app;; solver_job) exec python -m scheduling.job_worker;; *) exit 64;; esac; exec uvicorn $target --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --timeout-graceful-shutdown 75"]
