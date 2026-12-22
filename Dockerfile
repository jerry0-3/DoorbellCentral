# =====================================================================
# Multi-stage ARM64-ready Dockerfile for DoorbellCentral
# Stage 1: Node 25 builds the 100% offline/LAN React + TypeScript Admin UI
# Stage 2: Python 3.12 runs FastAPI + SQLite and serves the built SPA
# =====================================================================

FROM node:25-alpine AS frontend-builder
WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install

COPY frontend/ ./
RUN npm run build


FROM python:3.12-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_PATH=/data/central.db \
    STATIC_DIR=/app/app/static

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY --from=frontend-builder /frontend/dist ./app/static

RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
