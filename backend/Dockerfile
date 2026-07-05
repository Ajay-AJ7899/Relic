# Relic backend — FastAPI + Cognee + tree-sitter.
# Build context is the repo root:  docker build -f backend/Dockerfile -t relic-backend .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Minimal build deps (most wheels are prebuilt; git/curl handy for some deps).
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential git curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install deps first for layer caching.
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt

# App code (the `backend` package must be importable from /app).
COPY backend backend
COPY scripts scripts

# Pre-download the local embedding model so first request isn't slow.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')" || true

# Note: self-hosted Cognee stores its graph on local disk (ephemeral in a
# container). For persistence, mount a volume at its data dir OR set
# COGNEE_API_KEY so ingested graphs sync to Cognee Cloud (see DEPLOY.md).
EXPOSE 8000
# Platforms inject $PORT; default to 8000 locally.
CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
