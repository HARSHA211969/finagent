# ---- 1. build the React app ----
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- 2. Python runtime (API + MCP server) ----
FROM python:3.13-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data DB_PATH=/data/ledger.sqlite CHECKPOINT_PATH=/data/checkpoints.sqlite
WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY finagent/ finagent/
COPY evals/ evals/
COPY scripts/ scripts/
COPY --from=web /web/dist frontend/dist
RUN useradd -m -u 1000 app && mkdir -p /data && chown -R app /data
USER app
VOLUME /data
EXPOSE 8000 8001
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import os, urllib.request; urllib.request.urlopen('http://localhost:' + os.getenv('PORT', '8000') + '/api/health')"
# Render / Railway / Fly set $PORT; locally it defaults to 8000
CMD ["sh", "-c", "uvicorn finagent.api:app --host 0.0.0.0 --port ${PORT:-8000}"]
