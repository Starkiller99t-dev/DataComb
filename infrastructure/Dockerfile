# Build from the repo root:  docker build -f infrastructure/Dockerfile --target backend .
# Three targets: backend (API and Celery worker share one image), web (nginx + built SPA).

# ---------------------------------------------------------------- backend
FROM python:3.13-slim AS backend
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt
COPY backend backend
# Tests and dev tooling are not shipped. Uploads and the SQLite fallback live in /data (a volume).
RUN rm -rf backend/tests backend/requirements-dev.txt \
 && useradd --system --uid 10001 --home-dir /app tdb \
 && mkdir /data && chown tdb /data
USER tdb
ENV TDB_ENV=production TDB_DATA_DIR=/data
# --forwarded-allow-ips "*" is only safe because port 8000 is not published: nginx is the sole caller (see nginx.conf).
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2).status==200 else 1)"
CMD ["uvicorn", "backend.main:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--no-server-header", "--proxy-headers", "--forwarded-allow-ips", "*"]

# ---------------------------------------------------------------- frontend build
FROM node:22-alpine AS web-build
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

# ---------------------------------------------------------------- web (static files + reverse proxy)
FROM nginx:1.27-alpine AS web
COPY infrastructure/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=web-build /web/dist /usr/share/nginx/html
EXPOSE 80
