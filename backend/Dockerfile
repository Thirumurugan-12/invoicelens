# InvoiceLens backend - FastAPI + Pillow renderer + evaluation runner.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data

# Fonts for the invoice renderer (Latin + Devanagari for bilingual layouts, mono for thermal).
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-noto-core fonts-noto-mono fonts-dejavu-core curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY invoicelens ./invoicelens
COPY tests ./tests

# Runtime configuration (all optional; pass with -e / env_file, never bake keys into the image):
#   DATA_DIR                 dataset/run storage (default /data, mount a volume here)
#   CORS_ORIGINS             comma-separated origins (default http://localhost:5173)
#   INVOICELENS_NO_BOOTSTRAP set to 1 to skip building the demo dataset on first start
#   Live models (a model shows configured=true when its key is set):
#     MODEL_API_KEY (or MUSE_API_KEY), MUSE_BASE_URL (default https://api.meta.ai/v1),
#       MUSE_MODEL (default muse-spark-1.1), MUSE_REASONING_EFFORT (optional: minimal..xhigh)
#     ANTHROPIC_API_KEY, ANTHROPIC_MODEL (default claude-sonnet-5-5)
#     OPENAI_API_KEY, OPENAI_MODEL (default gpt-4o-mini), OPENAI_BASE_URL
#     GEMINI_API_KEY, GEMINI_MODEL (default gemini-2.5-flash)
#     MODEL_TIMEOUT_S (default 90)
#   GSTIN registry lookup (optional; without it /api/gstin/* checks format + checksum only):
#     GSTIN_VERIFY_URL         GSP / verification API URL template containing {gstin}
#     GSTIN_VERIFY_KEY         sent as "Authorization: Bearer <key>"
#     GSTIN_VERIFY_STATUS_PATH dot path to the status field in the JSON response (default "status")
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://localhost:8000/api/health || exit 1

CMD ["uvicorn", "invoicelens.api:app", "--host", "0.0.0.0", "--port", "8000"]
