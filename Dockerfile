FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    TERMO_HOST=0.0.0.0 TERMO_PORT=8000 \
    TERMO_DB_PATH=/data/catalog.sqlite3 TERMO_BACKUP_DIR=/data/backups \
    TZ=Europe/Minsk

RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system termo && useradd --system --gid termo --home-dir /app termo \
    && mkdir -p /app /data && chown termo:termo /data
WORKDIR /app
COPY server ./server
COPY web ./web
USER termo
VOLUME ["/data"]
EXPOSE 8000
CMD ["python", "-m", "server"]
