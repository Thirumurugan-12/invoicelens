# Cloud Run image for the InvoiceLens API. Build context: a staging dir holding
# backend/ (requirements.txt, invoicelens/) and data/ (datasets + runs to serve).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data INVOICELENS_NO_BOOTSTRAP=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-noto-core fonts-noto-mono fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install -r requirements.txt
COPY backend/invoicelens ./invoicelens
COPY data /data
# No API keys are baked in; live models stay "not configured" unless set on the service.
CMD exec uvicorn invoicelens.api:app --host 0.0.0.0 --port ${PORT:-8080}
