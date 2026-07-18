FROM python:3.12-slim

WORKDIR /app

# Deps first for better layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY email_to_notion.py .
COPY webhook_server.py .
COPY scripts/ ./scripts/

# Persistent files (token, dedup list, retry state) live here -> mount a volume.
ENV DATA_DIR=/app/data
RUN mkdir -p /app/data

EXPOSE 8080

# Webhook receives Pub/Sub push; cron still execs email_to_notion.py for fallback.
CMD ["uvicorn", "webhook_server:app", "--host", "0.0.0.0", "--port", "8080"]
