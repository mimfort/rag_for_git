# Многоступенчатая сборка веб-админки наблюдаемости.
# Stage 1: node собирает React/Vite SPA в dist.
# Stage 2: python-slim отдаёт собранный SPA + FastAPI JSON-API (uvicorn).

# --- Stage 1: сборка фронтенда ---
FROM --platform=$BUILDPLATFORM node:20-alpine AS frontend
WORKDIR /app/web/frontend
COPY web/frontend/package.json web/frontend/package-lock.json ./
RUN npm ci
COPY web/frontend/ ./
RUN npm run build          # → /app/web/frontend/dist

# --- Stage 2: бэкенд, раздающий SPA + API ---
FROM python:3.12-slim AS backend
WORKDIR /app
# Git читает файлы по сохранённым ревизиям подключённого клона.
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir \
    "fastapi>=0.115" "uvicorn[standard]>=0.30" "psycopg[binary]>=3.2" \
    "psycopg-pool>=3.2" "pydantic-settings>=2.3" "neo4j>=6.2,<7" "pyyaml>=6" "httpx>=0.27"

COPY reviewer/ ./reviewer/
COPY --from=frontend /app/web/frontend/dist ./web/frontend/dist
ENV PYTHONPATH=/app
# create_app(Settings()) читает PG_DSN, host и port приходят только из runtime.
CMD ["python", "-m", "reviewer.web.serve"]
