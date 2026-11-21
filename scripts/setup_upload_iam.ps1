# Grant Cloud Run service account permission to sign GCS upload URLs (/upload-url).
# Run once after deploy. Requires: gcloud auth login --account=your-email@example.com

param(
    [string]$Project = "your-project-id",
    [string]$ServiceAccount = "my-ingest@your-project-id.iam.gserviceaccount.com"
)

$ErrorActionPreference = "Stop"

Write-Host "Granting $ServiceAccount roles/iam.serviceAccountTokenCreator on itself..."
gcloud iam service-accounts add-iam-policy-binding $ServiceAccount `
    --project=$Project `
    --member="serviceAccount:$ServiceAccount" `
    --role="roles/iam.serviceAccountTokenCreator"

Write-Host "Done. Test with:"
Write-Host "  curl -X POST `"https://YOUR-CLOUD-RUN-URL/upload-url?filename=test.m4a`" -H `"Authorization: Bearer YOUR_KEY`""
