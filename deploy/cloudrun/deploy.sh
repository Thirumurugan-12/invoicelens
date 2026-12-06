#!/usr/bin/env bash
# Deploy InvoiceLens to Cloud Run: API (with the local docker volume's datasets/runs baked in) + dashboard.
# Usage: PROJECT=my-project REGION=asia-south1 deploy/cloudrun/deploy.sh
set -euo pipefail
PROJECT=${PROJECT:-$(gcloud config get-value project)}
REGION=${REGION:-asia-south1}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT

# API build context
mkdir -p "$STAGE/api/backend" "$STAGE/api/data"
cp -R "$ROOT/backend/requirements.txt" "$ROOT/backend/invoicelens" "$STAGE/api/backend/"
if docker compose -f "$ROOT/docker-compose.yml" ps -q backend >/dev/null 2>&1 && [ -n "$(docker compose -f "$ROOT/docker-compose.yml" ps -q backend)" ]; then
  docker compose -f "$ROOT/docker-compose.yml" cp backend:/data/. "$STAGE/api/data/"
fi
for ds in ${EXCLUDE_DATASETS:-}; do rm -rf "$STAGE/api/data/datasets/$ds"; done
find "$STAGE/api" -name __pycache__ -prune -exec rm -rf {} +
cp "$ROOT/deploy/cloudrun/backend.Dockerfile" "$STAGE/api/Dockerfile"

gcloud run deploy invoicelens-api --project "$PROJECT" --region "$REGION" --source "$STAGE/api" \
  --allow-unauthenticated --memory 2Gi --cpu 2 --max-instances 1 --timeout 900 --quiet
API_URL=$(gcloud run services describe invoicelens-api --project "$PROJECT" --region "$REGION" --format 'value(status.url)')

# Dashboard build context
mkdir -p "$STAGE/web"
(cd "$ROOT/frontend" && tar --exclude node_modules --exclude dist -cf - .) | tar -xf - -C "$STAGE/web"
cp "$ROOT/deploy/cloudrun/nginx.conf.template" "$STAGE/web/"
cp "$ROOT/deploy/cloudrun/frontend.Dockerfile" "$STAGE/web/Dockerfile"
gcloud run deploy invoicelens --project "$PROJECT" --region "$REGION" --source "$STAGE/web" \
  --allow-unauthenticated --max-instances 2 --quiet \
  --set-env-vars "BACKEND_URL=$API_URL,BACKEND_HOST=${API_URL#https://}"
echo "Dashboard: $(gcloud run services describe invoicelens --project "$PROJECT" --region "$REGION" --format 'value(status.url)')"
echo "API:       $API_URL"
