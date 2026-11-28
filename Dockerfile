# Kavi service mode: Local RAG as an HTTP service (service.py).
# The desktop app is built with build.py instead; this image is for hosting.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    LOCAL_RAG_DATA_DIR=/app/data LOCAL_RAG_CONFIG_DIR=/app/data/config

WORKDIR /app
COPY requirements-service.txt ./
RUN pip install --no-cache-dir -r requirements-service.txt
COPY . .

# Roar (and most hosts) set PORT; the service answers on 0.0.0.0.
CMD ["sh", "-c", "uvicorn service:app --host 0.0.0.0 --port ${PORT:-8600}"]
