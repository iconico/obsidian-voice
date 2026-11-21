#!/usr/bin/env bash
# Create Eventarc trigger: GCS object.finalized → Cloud Run POST /process
#
# Cloud Run is authenticated (--no-allow-unauthenticated). This script grants
# roles/run.invoker to the trigger service account.
#
# Prerequisites:
#   - gcloud auth as your-email@example.com
#   - Cloud Run service `my-ingest` deployed in us-east1
#   - Secret `github-deploy-key` in Secret Manager (deploy key for your-github-user/your-obsidian-vault)
#
# Usage:
#   ./scripts/setup_eventarc.sh

set -euo pipefail

PROJECT_ID="${GCP_PROJECT:-your-project-id}"
REGION="${DEPLOY_REGION:-us-east1}"
SERVICE_NAME="${SERVICE_NAME:-my-ingest}"
BUCKET="${INGEST_BUCKET:-my-ingest}"
TRIGGER_NAME="${TRIGGER_NAME:-my-ingest-samsung-finalized}"
SERVICE_ACCOUNT="${SERVICE_ACCOUNT:-my-ingest@your-project-id.iam.gserviceaccount.com}"

echo "Project:  ${PROJECT_ID}"
echo "Region:   ${REGION}"
echo "Service:  ${SERVICE_NAME}"
echo "Bucket:   ${BUCKET}"
echo "Trigger:  ${TRIGGER_NAME}"

gcloud config set project "${PROJECT_ID}"

SERVICE_URI="$(gcloud run services describe "${SERVICE_NAME}" \
  --region="${REGION}" \
  --format='value(status.url)')"

echo "Cloud Run URL: ${SERVICE_URI}"

if gcloud eventarc triggers describe "${TRIGGER_NAME}" --location="${REGION}" >/dev/null 2>&1; then
  echo "Trigger ${TRIGGER_NAME} already exists; skipping create."
else
  gcloud eventarc triggers create "${TRIGGER_NAME}" \
    --location="${REGION}" \
    --destination-run-service="${SERVICE_NAME}" \
    --destination-run-path="/process" \
    --destination-run-region="${REGION}" \
    --event-filters="type=google.cloud.storage.object.v1.finalized" \
    --event-filters="bucket=${BUCKET}" \
    --service-account="${SERVICE_ACCOUNT}"
  echo "Created trigger ${TRIGGER_NAME}"
fi

echo "Granting Cloud Run invoker to Eventarc service account (if needed)..."
gcloud run services add-iam-policy-binding "${SERVICE_NAME}" \
  --region="${REGION}" \
  --member="serviceAccount:${SERVICE_ACCOUNT}" \
  --role="roles/run.invoker"

echo "Done. Test with:"
echo "  gcloud storage cp fixtures/samsung/2026-08-04_Voice_143919.m4a gs://${BUCKET}/sources/samsung/raw/"
