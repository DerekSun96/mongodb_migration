FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN groupadd --system appuser && useradd --system --gid appuser --create-home --home-dir /home/appuser appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY mongo_migrator ./mongo_migrator
COPY mongo_to_postgres_migrator ./mongo_to_postgres_migrator
COPY config ./config
COPY README.md .
COPY docker-entrypoint.sh ./docker-entrypoint.sh

RUN mkdir -p /app/logs \
    && chmod +x /app/docker-entrypoint.sh \
    && chown -R appuser:appuser /app /home/appuser

USER appuser

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["--help"]
