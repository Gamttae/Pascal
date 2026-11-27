# Review-Agent delivery image: webhook server + worker in one container.
FROM python:3.12-slim

WORKDIR /app

# deps first for layer caching; openai and PyJWT are the runtime third-party deps
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# curl backs the HEALTHCHECK and the entrypoint's readiness wait
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY . .

# data dir for the SQLite ledger (REVIEW_DELIVERY_DB)
RUN mkdir -p data

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -fsS http://127.0.0.1:${GITHUB_WEBHOOK_PORT:-8000}/healthz || exit 1

STOPSIGNAL SIGTERM

ENTRYPOINT ["sh", "delivery/entrypoint.sh"]